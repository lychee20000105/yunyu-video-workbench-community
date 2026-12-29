"""Editable timeline contract shared by the renderer, exporters and API."""

from __future__ import annotations

import hashlib
import os
import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, StringConstraints, computed_field, model_validator

from .config import _private_lock
from .v21_schema import NumberConfirmation


SUBTITLE_THEMES = {
    "classic": {"label": "经典白黄", "01": "#FFFFFF", "02": "#FFE14D", "03": "#4DD4FF"},
    "blackgold": {"label": "黑金高级", "01": "#FFFFFF", "02": "#FFD27A", "03": "#FFB300"},
    "warm": {"label": "暖橙生活", "01": "#FFF7E8", "02": "#FF9F68", "03": "#FFD166"},
    "cyan": {"label": "清透青蓝", "01": "#EAFBFF", "02": "#55E6C1", "03": "#4DD4FF"},
    "pink": {"label": "柔粉人像", "01": "#FFF5FA", "02": "#FF8FB1", "03": "#FFC2D6"},
    "green": {"label": "自然森系", "01": "#F4FFF8", "02": "#A8E6A3", "03": "#62D2A2"},
    "red": {"label": "红白冲击", "01": "#FFFFFF", "02": "#FFE08A", "03": "#FF6B6B"},
    "mono": {"label": "黑白极简", "01": "#FFFFFF", "02": "#E0E0E0", "03": "#BDBDBD"},
}
SUBTITLE_SCALES = {"01": 1.0, "02": 1.08, "03": 1.12}
ID_PATTERN = r"^[A-Za-z0-9_-]{1,128}$"
Identifier = Annotated[str, StringConstraints(pattern=ID_PATTERN)]


class TimelineModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


class TransitionSpec(TimelineModel):
    kind: Literal["cut", "dissolve", "smoothleft", "smoothup", "fadeblack"] = "cut"
    duration: float = Field(default=0.28, ge=0, le=4)
    sfx: Literal["whoosh", "none"] = "none"

    @model_validator(mode="after")
    def normalize_cut(self) -> Self:
        if self.kind == "cut":
            self.duration = 0.0
            self.sfx = "none"
        return self


FPS = 30
Framing = Literal["smart_crop", "blur_pad"]
CameraMotion = Literal["none", "gentle_push", "kenburns_in", "kenburns_out", "punch_in"]


class ArollSourceRef(TimelineModel):
    source_id: Identifier | None = None
    file_id: Identifier | None = None
    filename: str = ""
    content_hash: str = ""
    single_speaker: bool = False
    stream_index: int = Field(default=0, ge=0, description="Selected audio stream number in container")
    width: int = 0
    height: int = 0
    gain_db: float = Field(default=0, ge=-6, le=6)
    gain_note: str = ""
    transcription_status: Literal["ready", "no_speech", "unavailable"] = "unavailable"
    failure_reason: str | None = None
    retryable: bool = False
    clip_id: Identifier
    audio_stream_index: int = Field(default=0, ge=0, description="Zero-based audio stream ordinal (0:a:N)")
    source_fps: float = Field(default=30, ge=0)
    is_vfr: bool = False
    start_pts_sec: float = 0
    av_offset_sec: float = 0
    color_transfer: str = ""
    is_hdr: bool = False
    duration: float = Field(gt=0)


class SourceInterval(TimelineModel):
    source_id: Identifier | None = None
    src_in: float = Field(ge=0)
    src_out: float = Field(gt=0)

    @model_validator(mode="after")
    def positive(self) -> Self:
        if self.src_out <= self.src_in:
            raise ValueError("源片区间须为正时长")
        return self


class WordToken(SourceInterval):
    _emphasis: bool = PrivateAttr(default=False)

    @computed_field
    @property
    def emphasis(self) -> bool:
        return self._emphasis

    word_id: Identifier
    asr_text: str = Field(max_length=1000)
    display_text: str = Field(max_length=1000)
    confidence: float = Field(default=1, ge=0, le=1)
    protected_flags: list[str] = Field(default_factory=list)


class KeepSpan(SourceInterval):
    span_id: Identifier
    fade_ms: int = Field(default=10, ge=0, le=100)


class BrollCover(TimelineModel):
    source_id: Identifier | None = None
    cover_id: Identifier
    clip_id: Identifier
    broll_src_in: float = Field(default=0, ge=0)
    anchor_kind: Literal["semantic_words", "cut_boundary"] = "semantic_words"
    start_word_id: Identifier | None = None
    end_word_id: Identifier | None = None
    src_in: float | None = Field(default=None, ge=0)
    src_out: float | None = Field(default=None, gt=0)
    cut_boundary_id: Identifier | None = None
    offset_before_cut: float = Field(default=0.3, ge=0, le=4)
    duration: float | None = Field(default=None, gt=0)
    framing: Framing = "smart_crop"
    camera_motion: CameraMotion = "none"
    audio_policy: Literal["mute"] = "mute"
    _orphaned: bool = PrivateAttr(default=False)

    @computed_field
    @property
    def orphaned(self) -> bool:
        return self._orphaned

    @model_validator(mode="after")
    def check_anchor(self) -> Self:
        if self.anchor_kind == "cut_boundary":
            if not self.cut_boundary_id or self.duration is None or self.duration <= self.offset_before_cut:
                raise ValueError("删口覆盖须指定删口与跨越该切点的时长")
        elif self.start_word_id or self.end_word_id:
            if not (self.start_word_id and self.end_word_id):
                raise ValueError("词组锚点须成对提供")
        elif self.src_in is None or self.src_out is None or self.src_out <= self.src_in:
            raise ValueError("语义覆盖须有词组锚点或有效的源片区间")
        return self


class UserLock(TimelineModel):
    lock_id: Identifier
    target_kind: Literal["word", "keep_span", "cover", "cut_boundary", "widget"]
    target_id: Identifier


class CutBoundary(TimelineModel):
    left_source_id: Identifier | None = None
    right_source_id: Identifier | None = None
    out_sample: int | None = None
    cut_boundary_id: Identifier
    left_src_out: float
    right_src_in: float
    out_f: int


class MappedWord(WordToken):
    out_start_f: int
    out_end_f: int
    _out_start_sec: float = PrivateAttr()

    def cover_end_frame(self, duration: float) -> int:
        # Never add a rounded duration to an already rounded start frame.
        if self.source_id:
            return (round(self._out_start_sec * 48000) + round(duration * 48000) + 800) // 1600
        return _frame_at(self._out_start_sec + duration)


class RenderSegment(TimelineModel):
    source_id: Identifier | None = None
    track: Literal["aroll", "broll"]
    out_start_f: int
    out_end_f: int
    clip_id: Identifier
    src_in: float
    duration: float
    camera_motion: CameraMotion = "none"
    framing: Framing = "smart_crop"
    span_id: Identifier | None = None
    cover_id: Identifier | None = None


class TalkingHeadPlan(TimelineModel):
    render_segments: list[RenderSegment]
    mapped_words: list[MappedWord]
    cut_boundaries: list[CutBoundary]
    covers: list[BrollCover]
    duration: float

    @property
    def visible_segments(self) -> list[RenderSegment]:
        """Single-player preview only. Never use this flattened view for NLE or encoding."""
        base = [seg for seg in self.render_segments if seg.track == "aroll"]
        covers = [seg for seg in self.render_segments if seg.track == "broll"]
        result = list(covers)
        for seg in base:
            cursor = seg.out_start_f
            for cover in covers:
                if cover.out_end_f <= cursor:
                    continue
                if cover.out_start_f >= seg.out_end_f:
                    break
                if cursor < cover.out_start_f:
                    result.append(_slice_base(seg, cursor, cover.out_start_f))
                cursor = max(cursor, cover.out_end_f)
            if cursor < seg.out_end_f:
                result.append(_slice_base(seg, cursor, seg.out_end_f))
        return sorted(result, key=lambda seg: seg.out_start_f)


def _slice_base(segment: RenderSegment, start: int, end: int) -> RenderSegment:
    return segment.model_copy(update={
        "out_start_f": start, "out_end_f": end, "duration": (end - start) / FPS,
        "src_in": segment.src_in + (start - segment.out_start_f) / FPS,
    })


class VisualCut(TimelineModel):
    cut_id: Identifier
    clip_id: Identifier
    source_in: float = Field(ge=0)
    duration: float = Field(gt=0)
    framing: Framing = "smart_crop"
    camera_motion: CameraMotion = "none"
    transition_out: TransitionSpec = Field(default_factory=TransitionSpec)


class EmphasisRange(TimelineModel):
    model_config = ConfigDict(extra="forbid")
    start_word_id: Identifier
    end_word_id: Identifier


class CaptionPage(TimelineModel):
    word_ids: list[Identifier]
    text: str
    out_start_f: int
    out_end_f: int
    scale: float


class WidgetWindow(TimelineModel):
    widget_id: Identifier
    out_start_f: int
    out_end_f: int


class MotionWidget(TimelineModel):
    source_id: Identifier | None = None
    src_in: float | None = Field(default=None, ge=0)
    start_word_id: Identifier | None = None
    widget_id: Identifier
    kind: Literal["sticker_image", "time_location_badge", "key_stat_callout", "chapter_headline"]
    clip_id: Identifier | None = None
    clip_ids: list[Identifier] = Field(default_factory=list, max_length=5)
    primary_text: str = Field(default="", max_length=160)
    secondary_text: str = Field(default="", max_length=160)
    animation: Literal["pop_card", "fan_stack", "slide_up", "type_pill"] = "pop_card"
    start_offset: float = Field(default=0.12, ge=0)
    duration: float | None = Field(default=None, gt=0)
    scale: float = Field(default=0.56, gt=0, le=1.5)
    x_percent: float = Field(default=50.0, ge=0, le=100)
    y_percent: float = Field(default=40.0, ge=0, le=100)
    tilt_deg: float = Field(default=0.0, ge=-45, le=45)
    sfx: Literal["pop", "ding", "whoosh", "shutter", "none"] = "pop"


class TimelineBeat(TimelineModel):
    words: list[WordToken] = Field(default_factory=list)
    beat_id: Identifier
    text: str = Field(max_length=3000)
    subtitle_style: Literal["01", "02", "03"] = "01"
    audio_url: str = ""
    audio_version: Identifier | None = None
    audio_duration: float = Field(ge=0)
    waveform_peaks: list[Annotated[float, Field(ge=0, le=1)]] = Field(default_factory=list, max_length=64)
    pause_after: float = Field(default=0.16, ge=0, le=30)
    intent_tags: list[str] = Field(default_factory=list)
    aroll_clip: VisualCut | None = None
    cuts: list[VisualCut] = Field(default_factory=list)
    widgets: list[MotionWidget] = Field(default_factory=list)
    widget_candidates: list[MotionWidget] = Field(default_factory=list)
    candidates: list[dict] = Field(default_factory=list)
    start_sec: float = 0.0

    @computed_field
    @property
    def duration(self) -> float:
        return round(self.audio_duration + self.pause_after, 6)


class TimelineSpec(TimelineModel):
    timeline_version: Literal[1, 2] = 1
    aroll_sources: list[ArollSourceRef] = Field(default_factory=list, max_length=128)
    auto_trim_silences: bool = False
    allow_workspace_broll: bool = False
    mix_preset: Literal["original", "broadcast"] = "original"
    emphasis_ranges: list[EmphasisRange] = Field(default_factory=list)
    widgets: list[MotionWidget] = Field(default_factory=list, max_length=500)
    number_confirmations: list[NumberConfirmation] = Field(default_factory=list)
    _plan: TalkingHeadPlan | None = PrivateAttr(default=None)
    _pages: list[CaptionPage] = PrivateAttr(default_factory=list)
    _windows: list[WidgetWindow] = PrivateAttr(default_factory=list)
    revision: int = Field(default=0, ge=0)
    project_id: Identifier
    base_mode: Literal["voice_beats", "talking_head_aroll"] = "voice_beats"
    title: str = Field(min_length=1, max_length=256)
    event_id: str | None = Field(default=None, min_length=1, max_length=128)
    voice_profile_id: str = ""
    beats: list[TimelineBeat] = Field(default_factory=list)
    aroll_source: ArollSourceRef | None = None
    transcription_status: Literal["ready", "no_speech", "unavailable"] | None = None
    reference_script: str | None = Field(default=None, max_length=40000)
    words: list[WordToken] = Field(default_factory=list)
    keep_spans: list[KeepSpan] = Field(default_factory=list)
    covers: list[BrollCover] = Field(default_factory=list)
    user_locks: list[UserLock] = Field(default_factory=list)
    bgm_file: str | None = None
    bgm_volume: float = Field(default=0.24, ge=0, le=2)
    bgm_ducking: bool = True
    subtitle_theme: Literal["classic", "blackgold", "warm", "cyan", "pink", "green", "red", "mono"] = "classic"
    subtitle_font_size: int = Field(default=68, ge=18, le=160)
    subtitle_y_percent: int = Field(default=78, ge=5, le=96)

    @model_validator(mode="after")
    def update_placements(self) -> Self:
        if self.aroll_sources:
            if self.aroll_source or self.beats or self.timeline_version != 2 or self.base_mode != "talking_head_aroll":
                raise ValueError("多源口播须使用新版独立时间线")
        elif self.timeline_version == 2 or (not self.aroll_source and not self.beats):
            raise ValueError("至少保留一条分镜或原片")
        if self.is_talking_head:
            from .sample_timeline import decorate
            if self.aroll_source:
                if not self.aroll_source.source_id:
                    self.aroll_source = self.aroll_source.model_copy(update={
                        "source_id": "legacy_" + hashlib.sha256(self.aroll_source.clip_id.encode()).hexdigest()[:24]})
                if self.widgets or self.emphasis_ranges or self.number_confirmations:
                    raise ValueError("新包装须使用新版口播时间线")
            self._plan = None
            self._plan = compile_talking_head_plan(self)
            self.covers = self._plan.covers
            self._pages, self._windows = decorate(self, self._plan)
        elif self.widgets or self.emphasis_ranges or self.number_confirmations:
            raise ValueError("配音工程只可使用分镜图卡")
        elif self.keep_spans or self.covers or self.words or self.user_locks:
            raise ValueError("词级编辑需要口播原片")
        seen_beats = set()
        seen_widgets = set()
        offset = 0.0
        for beat in self.beats:
            if beat.beat_id in seen_beats:
                raise ValueError("同一工程内的句子 ID 必须唯一")
            seen_beats.add(beat.beat_id)
            for widget in beat.widgets:
                if widget.widget_id in seen_widgets:
                    raise ValueError("同一工程内的图卡 ID 必须唯一")
                seen_widgets.add(widget.widget_id)
            if self.base_mode == "voice_beats":
                beat.audio_version = beat.audio_version or beat.beat_id
                beat.audio_url = f"/api/projects/{self.project_id}/beats/{beat.beat_id}.wav"
                beat.audio_url += f"?version={beat.audio_version}"
            else:
                beat.pause_after = 0
            beat.start_sec = offset
            offset = round(offset + beat.duration, 6)
        return self

    @property
    def sources(self) -> list[ArollSourceRef]:
        return self.aroll_sources or ([self.aroll_source] if self.aroll_source else [])

    @property
    def is_talking_head(self) -> bool:
        return bool(self.aroll_source or self.aroll_sources)

    @property
    def total_frames(self) -> int:
        return (round(self.duration * 48000) + 800) // 1600 if self.aroll_sources else round(self.duration * FPS)

    @computed_field
    @property
    def caption_pages(self) -> list[CaptionPage]:
        return self._pages

    @computed_field
    @property
    def widget_windows(self) -> list[WidgetWindow]:
        return self._windows

    @computed_field
    @property
    def dialogue_key(self) -> str | None:
        if not self.is_talking_head:
            return None
        refs = [(s.source_id, s.clip_id, s.content_hash, s.audio_stream_index, round(s.av_offset_sec * 48000), float(s.gain_db))
                for s in self.sources]
        spans = [(s.source_id, round(s.src_in * 48000), round(s.src_out * 48000), s.fade_ms)
                 for s in self.keep_spans]
        return hashlib.sha256(repr(("pcm-v2", refs, spans)).encode()).hexdigest()

    @computed_field
    @property
    def duration(self) -> float:
        if self.aroll_sources:
            return compile_talking_head_plan(self).duration
        if self.aroll_source:
            return round(sum(s.src_out - s.src_in for s in self.keep_spans), 9)
        return round(sum(beat.duration for beat in self.beats), 6)

    @computed_field
    @property
    def dialogue_url(self) -> str | None:
        if self.aroll_sources:
            return f"/api/projects/{self.project_id}/dialogue.wav?dialogue_key={self.dialogue_key}"
        if self.aroll_source:
            return f"/api/projects/{self.project_id}/dialogue.wav?revision={self.revision}"
        return None

    @computed_field
    @property
    def render_segments(self) -> list[RenderSegment]:
        return compile_talking_head_plan(self).render_segments if self.is_talking_head else []

    @computed_field
    @property
    def mapped_words(self) -> list[MappedWord]:
        return compile_talking_head_plan(self).mapped_words if self.is_talking_head else []

    @computed_field
    @property
    def cut_boundaries(self) -> list[CutBoundary]:
        return compile_talking_head_plan(self).cut_boundaries if self.is_talking_head else []

    def persisted_json(self) -> str:
        return self.model_dump_json(exclude_computed_fields=True)


def _frame_at(time: float) -> int:
    return round(round(time, 9) * FPS)


def compile_talking_head_plan(timeline: TimelineSpec) -> TalkingHeadPlan:
    """Pure source-to-output mapping. Intervals are half-open in both clocks."""
    if timeline._plan is not None:
        return timeline._plan
    if timeline.aroll_sources:
        from .sample_timeline import compile_sources
        return compile_sources(timeline)
    source, spans = timeline.aroll_source, timeline.keep_spans
    if not source or not spans or timeline.base_mode != "talking_head_aroll":
        raise ValueError("口播工程须指定原片和至少一个保留区间")
    for items, key in ((spans, "span_id"), (timeline.words, "word_id"),
                       (timeline.covers, "cover_id"), (timeline.user_locks, "lock_id")):
        if len({getattr(item, key) for item in items}) != len(items):
            raise ValueError(f"{key} 不可重复")
    base, boundaries, starts = [], {}, []
    cursor = 0.0
    for i, span in enumerate(spans):
        previous = spans[i - 1] if i else None
        if span.src_out > source.duration + 1e-7 or (previous and previous.src_out > span.src_in):
            raise ValueError("保留区间必须按源片时间递增、互不重叠且不越界")
        start_f = _frame_at(cursor)
        if previous and previous.src_out < span.src_in:
            # Stable across edits before the boundary, independent of span renaming.
            key = f"cut_{round(previous.src_out * 48000)}_{round(span.src_in * 48000)}"
            boundaries[key] = CutBoundary(cut_boundary_id=key, left_src_out=previous.src_out,
                                           right_src_in=span.src_in, out_f=start_f)
        starts.append(cursor)
        cursor = round(cursor + (span.src_out - span.src_in), 9)
        end_f = _frame_at(cursor)
        if end_f <= start_f:
            raise ValueError("保留区间不足一帧")
        base.append(RenderSegment(track="aroll", span_id=span.span_id, clip_id=source.clip_id,
                                  out_start_f=start_f, out_end_f=end_f, src_in=span.src_in,
                                  duration=(end_f - start_f) / FPS, camera_motion="punch_in" if i % 2 else "none"))

    ends = [span.src_out for span in spans]

    def project(start: float, end: float) -> tuple[float, float] | None:
        # M(i,t) = sum(lengths before i) + (t - source in of i).
        i = bisect_right(ends, start)
        if i == len(spans) or spans[i].src_in >= end:
            return None
        j = bisect_left(ins, end) - 1
        return (starts[i] + max(0, start - spans[i].src_in),
                starts[j] + (min(end, spans[j].src_out) - spans[j].src_in))

    ins = [span.src_in for span in spans]
    tokens, mapped = {}, []
    last = -1
    for word in timeline.words:
        if word.src_in < last or word.src_out > source.duration + 1e-7:
            raise ValueError("词级时间须按源片排序且不越界")
        tokens[word.word_id] = word
        last = word.src_in
        times = project(word.src_in, word.src_out)
        if times:
            a, b = map(_frame_at, times)
            projected = MappedWord(**word.model_dump(), out_start_f=a, out_end_f=b)
            projected._out_start_sec = times[0]
            mapped.append(projected)

    def placement(cover: BrollCover) -> tuple[int, int] | None:
        if cover.anchor_kind == "cut_boundary":
            boundary = boundaries.get(cover.cut_boundary_id)
            if not boundary:
                return None
            start = boundary.out_f / FPS - cover.offset_before_cut
            end = start + cover.duration
        else:
            left, right = cover.src_in, cover.src_out
            if cover.start_word_id:
                first, final = tokens.get(cover.start_word_id), tokens.get(cover.end_word_id)
                if not first or not final:
                    return None
                left, right = first.src_in, final.src_out
            if left >= right or right > source.duration + 1e-7:
                raise ValueError("语义覆盖区间无效")
            times = project(left, right)
            if not times:
                return None
            start, end = times
            if cover.duration is not None:
                end = start + cover.duration
        a, b = _frame_at(start), _frame_at(end)
        return (a, b) if 0 <= a < b <= base[-1].out_end_f else None

    upper, resolved = [], []
    for original in timeline.covers:
        cover = original.model_copy()
        window = placement(cover)
        cover._orphaned = window is None
        resolved.append(cover)
        if window:
            a, b = window
            upper.append(RenderSegment(track="broll", cover_id=cover.cover_id, clip_id=cover.clip_id,
                                       out_start_f=a, out_end_f=b, src_in=cover.broll_src_in,
                                       duration=(b - a) / FPS, camera_motion=cover.camera_motion, framing=cover.framing))
    upper.sort(key=lambda seg: seg.out_start_f)
    if any(a.out_end_f > b.out_start_f for a, b in zip(upper, upper[1:])):
        raise ValueError("同一覆盖轨上的镜头不能重叠")
    targets = {"word": set(tokens), "cover": {c.cover_id for c in resolved},
               "keep_span": {s.span_id for s in spans}, "cut_boundary": set(boundaries), "widget": set()}
    if any(lock.target_id not in targets[lock.target_kind] for lock in timeline.user_locks):
        raise ValueError("锁定目标不存在")
    return TalkingHeadPlan(render_segments=base + upper, mapped_words=mapped,
                           cut_boundaries=list(boundaries.values()), covers=resolved, duration=cursor)


@dataclass(frozen=True)
class VisualSegment:
    start: float
    duration: float
    cut: VisualCut | None
    beat: TimelineBeat


def visual_segments(timeline: TimelineSpec) -> Iterator[VisualSegment]:
    for beat in timeline.beats:
        if beat.duration <= 0:
            continue
        cuts = beat.cuts or ([beat.aroll_clip] if beat.aroll_clip else [])
        if not cuts:
            yield VisualSegment(beat.start_sec, beat.duration, None, beat)
            continue
        net = sum(cut.duration for cut in cuts)
        offset = 0.0
        for index, cut in enumerate(cuts):
            endpoint = beat.duration if index == len(cuts) - 1 else offset + beat.duration * cut.duration / net
            duration = round(endpoint - offset, 6)
            if duration > 0:
                yield VisualSegment(
                    round(beat.start_sec + offset, 6), duration,
                    cut.model_copy(update={"duration": duration}), beat,
                )
            offset = endpoint


def project_directory(data_dir: Path, project_id: str) -> Path:
    if not re.fullmatch(ID_PATTERN, project_id):
        raise ValueError("工程 ID 无效")
    return Path(data_dir) / "projects" / project_id


def beat_file(data_dir: Path, project_id: str, beat_id: str) -> Path:
    if not re.fullmatch(ID_PATTERN, beat_id):
        raise ValueError("句子 ID 无效")
    return project_directory(data_dir, project_id) / "beats" / f"{beat_id}.wav"


def _check_project_directory(path: Path) -> None:
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise ValueError("工程存储路径必须为工作台内的普通目录")


def project_beats_directory(data_dir: Path, project_id: str) -> Path:
    directory = project_directory(data_dir, project_id) / "beats"
    _check_project_directory(directory)
    return directory


@contextmanager
def project_guard(data_dir: Path, project_id: str) -> Iterator[None]:
    project = project_directory(data_dir, project_id)
    directory = project.parent / ".locks"
    _check_project_directory(project.parent)
    _check_project_directory(directory)
    _check_project_directory(project)
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / f"{project_id}.lock"
    while True:
        if lock.is_symlink():
            raise ValueError("工程锁必须为工作台内的普通文件")
        with _private_lock(lock) as descriptor:
            # A waiter can acquire an old inode after the project was deleted.
            try:
                if not os.path.samestat(os.fstat(descriptor), lock.lstat()):
                    continue
            except FileNotFoundError:
                continue
            _check_project_directory(project)
            try:
                yield
            finally:
                if not project.exists() and not project.is_symlink():
                    lock.unlink(missing_ok=True)
            return


def bgm_path(data_dir: Path, name: str) -> Path:
    if Path(name).name != name or name.startswith("."):
        raise ValueError("BGM 须指向工作台 BGM 库中的文件")
    directory = Path(data_dir).resolve() / "bgm"
    path = (directory / name).resolve(strict=True)
    if path.parent != directory or not path.is_file():
        raise ValueError("BGM 须指向工作台 BGM 库中的文件")
    return path
