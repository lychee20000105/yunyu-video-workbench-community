"""Select b-roll and arrange speech, transitions, and code-generated widgets."""

from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from collections.abc import Callable
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from uuid import uuid4

from .consent import validate_consent
from .db import Conflict
from .dialogue import MissingMedia, media_record, online_source, prepare_dialogue
from .taxonomy import domain_for, match_custom_domain, match_tags, read_custom_domains
from .timeline import (
    ArollSourceRef, KeepSpan, MotionWidget, TimelineBeat, TimelineSpec, TransitionSpec, VisualCut,
    compile_talking_head_plan,
    beat_file, bgm_path, project_beats_directory, project_directory, project_guard,
)

if TYPE_CHECKING:
    from .db import Database
    from .indexer import AssetLibrary
    from .voices import VoiceCenter


_CN_DIGITS = dict(zip("零一二三四五六七八九", range(10), strict=True))
_CN_DIGITS["两"] = 2
_CLOCK = re.compile(r"(凌晨|早上|上午|中午|下午|傍晚|晚上)?\s*([0-9零一二两三四五六七八九十]{1,3})[点时](半|一刻|三刻|[0-9零一二两三四五六七八九十]{1,3}分)?")
_DIGITAL_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)(?!\d)")
_NUMBER = re.compile(r"(?<!\d)(\d{1,6}|[一二两三四五六七八九十]{1,3})(单|组|场|次|份|小时|天)")
_PAYMENT = re.compile(r"定金|尾款|收款|到账|转账|连收多单|连收")
_REVIEWS = re.compile(r"好评|成片.{0,18}(喜欢|好看)|客户.{0,10}(喜欢|夸|满意)|谢谢摄影团队|夸赞|交付反馈")


def _count(text: str) -> int:
    if text.isdecimal():
        return int(text)
    if "十" in text:
        tens, ones = text.split("十", maxsplit=1)
        return _CN_DIGITS.get(tens, 1) * 10 + _CN_DIGITS.get(ones, 0)
    return _CN_DIGITS.get(text, -1)


def _clock_text(text: str) -> str | None:
    digital = _DIGITAL_CLOCK.search(text)
    if digital:
        return f"{int(digital[1]):02d}:{digital[2]}"
    spoken = _CLOCK.search(text)
    if not spoken:
        return None
    period, hours, minutes = spoken.groups()
    hour = _count(hours)
    if period in {"中午", "下午", "傍晚", "晚上"} and 0 <= hour < 12:
        hour += 12
    minute = {"半": 30, "一刻": 15, "三刻": 45, None: 0}.get(minutes)
    if minute is None:
        minute = _count(minutes.removesuffix("分"))
    return f"{hour:02d}:{minute:02d}" if 0 <= hour < 24 and 0 <= minute < 60 else None


def split_script(text: str) -> list[str]:
    chunks = re.split(r"(?:\s*[→\n]+\s*|(?<=[。！？!?；;])\s*)", text.strip())
    beats = []
    for chunk in chunks:
        chunk = chunk.strip()
        while len(chunk) > 200:
            boundary = max(chunk.rfind("，", 30, 200), chunk.rfind("、", 30, 200))
            stop = boundary + 1 if boundary >= 0 else 200
            beats.append(chunk[:stop].strip())
            chunk = chunk[stop:].strip()
        if chunk:
            beats.append(chunk)
    return beats


def _available_candidates(
    library: AssetLibrary, text: str, domain: str | None, *, prefer_domain: bool = False,
) -> list[dict]:
    searches = [(text, domain, 16), (None, domain, 40)]
    if domain:
        searches.insert(2 if prefer_domain else 1, (text, None, 16))
        searches.append((None, None, 40))
    for query, group, limit in searches:
        candidates = [
            item for item in library.query(query, domain_group=group, usable=True, limit=limit)
            if item["media_role"] not in {"overlay_sticker", "aroll_video"} and not item.get("contains_minor")
            and item.get("publish_consent") != "denied"
        ]
        if candidates:
            return candidates[:12]
    return []


def _library_domains(library: AssetLibrary) -> list[dict]:
    db = getattr(library, "db", None)
    if db is None:
        return []
    with db.connect() as conn:
        return read_custom_domains(conn)


def _proof_clips(library: AssetLibrary, query: str, clue: re.Pattern[str]) -> list[str]:
    rows = library.query(query, media_role="overlay_sticker", usable=True, limit=20)
    matches = []
    for item in rows:
        text = " ".join((item.get("caption") or "", item.get("ocr_text") or "", *item.get("tags", [])))
        if clue.search(text):
            matches.append(item["id"])
    return matches


def _widgets(library: AssetLibrary, beat: TimelineBeat, index: int) -> list[MotionWidget]:
    widgets = []
    marker = _clock_text(beat.text)
    if marker:
        place = re.search(r"(?:抵达|到达|来到)([\w\u4e00-\u9fff]{2,10}?)(?=开始|学习|进修|[，。！？\s]|$)", beat.text)
        widgets.append(MotionWidget(
            widget_id=f"{beat.beat_id}-time", kind="time_location_badge", animation="type_pill",
            primary_text=marker, secondary_text=place[1] if place else ("出发" if "出发" in beat.text else ""),
            duration=2.3, x_percent=50, y_percent=26, scale=0.68, sfx="ding",
        ))
    beat.widget_candidates = []
    if _REVIEWS.search(beat.text):
        reviews = _proof_clips(library, "客户好评 成片反馈 夸赞", _REVIEWS)
        if reviews:
            beat.widget_candidates.append(MotionWidget(
                widget_id=f"{beat.beat_id}-review", kind="sticker_image", animation="fan_stack",
                clip_id=reviews[0], clip_ids=reviews[1:3], start_offset=0.26,
                scale=0.71, y_percent=47, sfx="pop",
            ))
    if _PAYMENT.search(beat.text):
        receipts = _proof_clips(library, "定金收款 转账 到账", _PAYMENT)
        if receipts:
            beat.widget_candidates.append(MotionWidget(
                widget_id=f"{beat.beat_id}-payment", kind="sticker_image", animation="pop_card",
                clip_id=receipts[0], start_offset=0.28 if not widgets else 0.52,
                y_percent=43, scale=0.60, sfx="pop",
            ))
    quantity = _NUMBER.search(beat.text)
    amount = _count(quantity[1]) if quantity else -1
    caption = beat.text.strip("。！!")[:160]
    if quantity and amount >= 0 and not widgets:
        widgets.append(MotionWidget(
            widget_id=f"{beat.beat_id}-number", kind="key_stat_callout", animation="slide_up",
            primary_text=f"{amount}{quantity[2]}",
            secondary_text=caption, duration=2.0, y_percent=38, sfx="ding",
        ))
    if index == 0 and not widgets:
        widgets.append(MotionWidget(
            widget_id=f"{beat.beat_id}-chapter", kind="chapter_headline", animation="slide_up",
            primary_text=caption, duration=2.0, y_percent=35, scale=0.78, sfx="none",
        ))
    return widgets


def _arrange_beat(
    library: AssetLibrary, beat: TimelineBeat, index: int, used: set[str], *, custom_domains: list[dict] | None = None,
) -> str | None:
    tags = match_tags(beat.text)
    domains = Counter(domain for tag in tags if (domain := domain_for(tag)))
    domain = domains.most_common(1)[0][0] if domains else None
    custom = match_custom_domain(beat.text, _library_domains(library) if custom_domains is None else custom_domains)
    prefer_domain = custom is not None and domain in {None, "multi_shoot"}
    if custom is not None:
        tags = list(dict.fromkeys((custom["label"], *tags)))
        if prefer_domain:
            domain = custom["id"]
    candidates = _available_candidates(library, beat.text, domain, prefer_domain=prefer_domain)
    beat.intent_tags = tags
    beat.candidates = [{
        "clip_id": item["id"], "caption": item.get("caption", ""), "media_role": item["media_role"],
        "source_in": item.get("in_sec", 0), "source_out": item.get("out_sec", 0), "score": item.get("score", 0),
    } for item in candidates]
    if candidates and beat.duration > 0:
        item = next((item for item in candidates if item["id"] not in used), candidates[0])
        used.add(item["id"])
        motion = "gentle_push"
        if item["media_role"] == "kenburns_photo":
            motion = "kenburns_in" if index % 2 == 0 else "kenburns_out"
        beat.cuts = [VisualCut(
            cut_id=f"{beat.beat_id}-main", clip_id=item["id"], source_in=item.get("in_sec", 0),
            duration=beat.duration, camera_motion=motion,
        )]
    generated = _widgets(library, beat, index)
    if not beat.widgets:
        beat.widgets = generated
    if beat.widgets:
        beat.subtitle_style = "02" if index % 2 == 0 else "03"
    return domain


def arrange(
    library: AssetLibrary, timeline: TimelineSpec, *, checkpoint: Callable[[], None] = lambda: None,
) -> TimelineSpec:
    """Resolve the requested narrative to compatible library clips and widget overlays."""
    used: set[str] = set()
    previous: tuple[TimelineBeat, str | None] | None = None
    custom_domains = _library_domains(library)
    for index, beat in enumerate(timeline.beats):
        checkpoint()
        domain = _arrange_beat(library, beat, index, used, custom_domains=custom_domains)
        if previous and previous[0].cuts and beat.cuts and previous[1] != domain:
            outgoing = previous[0].cuts[-1]
            seconds = min(0.28, previous[0].duration / 4, beat.duration / 4)
            if seconds >= 0.10:
                outgoing.transition_out = TransitionSpec(
                    kind=("dissolve", "smoothleft", "smoothup", "fadeblack")[index % 4],
                    duration=seconds, sfx="whoosh",
                )
        previous = beat, domain
    return timeline


class InvalidEdit(ValueError):
    """Invalid editing intent or source."""


def _locked_values(spec: TimelineSpec) -> dict:
    values = {}
    if not spec.is_talking_head:
        return values
    plan = compile_talking_head_plan(spec)
    visible = {word.word_id for word in plan.mapped_words}
    for word in spec.words:
        values["word", word.word_id] = (word.display_text, word.word_id in visible, word.emphasis, word.source_id)
    for span in spec.keep_spans:
        values["keep_span", span.span_id] = span
    lengths = {s.cover_id: s.out_end_f - s.out_start_f for s in plan.render_segments if s.track == "broll"}
    for cover in plan.covers:
        # Shifting an entire locked cover along with its anchor is fine. Trimming it is not.
        values["cover", cover.cover_id] = (cover, lengths.get(cover.cover_id))
    for widget in spec.widgets:
        values["widget", widget.widget_id] = widget
    for cut in plan.cut_boundaries:
        values["cut_boundary", cut.cut_boundary_id] = (cut.left_src_out, cut.right_src_in)
    return values


def check_locks(before: TimelineSpec, after: TimelineSpec) -> None:
    if not before.user_locks:
        return
    old = _locked_values(before)
    new = _locked_values(after)
    for lock in before.user_locks:
        target = (lock.target_kind, lock.target_id)
        if new.get(target) != old.get(target):
            raise Conflict("编辑会更改已锁定的口播项，请先单独解锁")
        if lock.target_kind == "word":
            word = next(item for item in before.words if item.word_id == lock.target_id)
            def retained(spec):
                return [(max(s.src_in, word.src_in), min(s.src_out, word.src_out)) for s in spec.keep_spans
                        if s.source_id == word.source_id and s.src_out > word.src_in and s.src_in < word.src_out]
            if retained(before) != retained(after):
                raise Conflict("不能裁切已锁定的词")


class ProjectDirector:
    def __init__(self, db: Database, library: AssetLibrary, voices: VoiceCenter):
        self.db = db
        self.library = library
        self.voices = voices

    def list(self, archived: bool = False) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute("""SELECT id,title,updated_at,output_path,output_revision,
                COALESCE(json_extract(timeline_json,'$.revision'),0) AS revision
                FROM projects WHERE archived=? ORDER BY updated_at DESC""", (archived,)).fetchall()
        return [{key: row[key] for key in ("id","title","updated_at","revision")} |
                {"rendered": bool(not archived and self.output_file(row))} for row in rows]

    def output_file(self, row) -> Path | None:
        if not row["output_path"] or row["output_revision"] != row["revision"]:
            return None
        path = Path(row["output_path"])
        try:
            if (path.suffix.lower() == ".mp4" and path.resolve(strict=True) == path
                    and path.is_relative_to(self.db.data_dir) and path.is_file()):
                return path
        except (OSError, RuntimeError):
            pass
        return None

    def output(self, project_id: str, revision: int | None = None) -> Path | None:
        with self.db.connect() as conn:
            row = conn.execute("""SELECT output_path,output_revision,
                COALESCE(json_extract(timeline_json,'$.revision'),0) AS revision FROM projects
                WHERE id=? AND NOT archived""", (project_id,)).fetchone()
        if not row:
            raise KeyError(project_id)
        return self.output_file(row) if revision is None or revision == row["revision"] else None

    def _remember(self, conn, timeline: TimelineSpec) -> None:
        if timeline.base_mode != "voice_beats":
            return
        conn.executemany("INSERT OR IGNORE INTO beat_audio VALUES (?,?,?,?,?)", [
            (timeline.project_id, b.beat_id, b.audio_version, b.audio_duration, json.dumps(b.waveform_peaks))
            for b in timeline.beats
        ])

    def audio_fields(self, project_id: str, beat_id: str, version: str) -> dict:
        with self.db.connect() as conn:
            row = conn.execute("SELECT duration, peaks FROM beat_audio WHERE project_id=? AND beat_id=? AND version=?",
                               (project_id, beat_id, version)).fetchone()
        if not row or not beat_file(self.db.data_dir, project_id, version).is_file():
            raise KeyError(version)
        return {"audio_duration": row[0], "waveform_peaks": json.loads(row[1])}

    def get(self, project_id: str, revision: int | None = None) -> TimelineSpec:
        with self.db.connect() as conn:
            row = conn.execute("SELECT timeline_json FROM projects WHERE id = ? AND NOT archived", (project_id,)).fetchone()
        if row is None:
            raise KeyError(project_id)
        timeline = TimelineSpec.model_validate_json(row["timeline_json"])
        if revision is not None and timeline.revision != revision:
            raise Conflict(f"工程已更新至第 {timeline.revision} 版，请重新打开后核对改动")
        return timeline

    def _speech_fields(self, profile_id: str, text: str, destination: Path) -> dict:
        audio = self.voices.synthesize(profile_id, text, destination)
        return {"text": text, "audio_duration": audio["duration"], "waveform_peaks": audio["waveform_peaks"]}

    def create(
        self, title: str, text: str, voice_profile_id: str, *, bgm_file: str | None = None, event_id: str | None = None,
        progress: Callable[[dict], None] = lambda _: None, checkpoint: Callable[[], None] = lambda: None,
    ) -> TimelineSpec:
        self.voices.get_profile(voice_profile_id)
        lines = split_script(text)
        if not title.strip() or not lines or len(title) > 256 or len(lines) > 200:
            raise ValueError("工程标题必填且最多 256 字，脚本须包含 1 至 200 句")
        if bgm_file:
            bgm_path(self.db.data_dir, bgm_file)
        project_id = uuid4().hex
        folder = project_directory(self.db.data_dir, project_id)
        (folder / "beats").mkdir(parents=True, exist_ok=False)
        beats = []
        try:
            for index, line in enumerate(lines, 1):
                checkpoint()
                beat_id = f"beat_{index}"
                destination = beat_file(self.db.data_dir, project_id, beat_id)
                beats.append(TimelineBeat(beat_id=beat_id, **self._speech_fields(voice_profile_id, line, destination)))
                progress({"phase": "voice", "completed": index, "total": len(lines)})
            checkpoint()
            timeline = arrange(
                self.library,
                TimelineSpec(
                    project_id=project_id, title=title.strip(), voice_profile_id=voice_profile_id, event_id=event_id,
                    beats=beats, bgm_file=bgm_file,
                ),
                checkpoint=checkpoint,
            )
            checkpoint()
            self._insert(timeline)
        except BaseException:
            shutil.rmtree(folder)
            raise
        return timeline

    def create_talking_head(
        self, title: str, aroll_clip_id: str, audio_stream_index: int = 0,
        reference_script: str | None = None, event_id: str | None = None,
    ) -> TimelineSpec:
        from .indexer import _video_metadata

        clip = media_record(self.library, aroll_clip_id)
        if clip["media_type"] != "video" or not title.strip():
            raise InvalidEdit("须选择口播视频并填写工程标题")
        source = online_source(self.library, clip)
        metadata = _video_metadata(source)
        audio = metadata["audio_streams"]
        if audio_stream_index >= len(audio) or not audio[audio_stream_index].get("channels"):
            raise InvalidEdit("原片没有指定的可用音轨，无法创建口播工程")
        duration = metadata["duration"]
        spec = TimelineSpec(
            project_id=uuid4().hex, title=title.strip(), base_mode="talking_head_aroll",
            event_id=event_id or clip["event_id"], reference_script=reference_script,
            aroll_source=ArollSourceRef(
                clip_id=aroll_clip_id, audio_stream_index=audio_stream_index,
                source_fps=metadata["fps"], duration=duration, is_vfr=metadata["is_vfr"],
                av_offset_sec=audio[audio_stream_index]["av_offset_sec"], start_pts_sec=metadata["start_pts_sec"],
                is_hdr=metadata["is_hdr"], color_transfer=metadata["color_transfer"],
            ),
            keep_spans=[KeepSpan(span_id="original", src_in=0, src_out=duration)],
        )
        with self.db.connect() as conn:
            validate_consent(conn, spec)
        from . import models
        _, asr = prepare_dialogue(self.library, spec.aroll_source)
        try:
            words = models.transcribe_words(asr, reference_script, duration=duration, data_dir=self.db.data_dir)
        except (ImportError, RuntimeError, OSError, ValueError):
            spec.transcription_status = "unavailable"
        else:
            spec.words = [word.model_copy(update={"src_out": min(duration, word.src_out)})
                          for word in words if word.src_in < duration]
            spec.transcription_status = "ready" if spec.words else "no_speech"
        spec = TimelineSpec.model_validate(spec.model_dump(exclude_computed_fields=True))
        self._insert(spec)
        return spec

    @staticmethod
    def _voice_only(spec: TimelineSpec):
        if spec.base_mode != "voice_beats":
            raise ValueError("口播工程仅使用原片对白，不能增删配音分镜或重新配音")

    @staticmethod
    def _validate_covers(conn, spec: TimelineSpec) -> None:
        if not spec.covers:
            return
        # Keep this check in the same transaction as consent and revision. No NAS access.
        clips = {row["id"]: row for row in conn.execute("""
            SELECT c.id,f.media_type,f.duration FROM clips c JOIN files f ON c.file_id=f.id
            WHERE c.id IN (SELECT value FROM json_each(?))
        """, (json.dumps([item.clip_id for item in spec.covers]),))}
        for segment in spec.render_segments:
            if segment.track != "broll":
                continue
            clip = clips.get(segment.clip_id)
            if not clip:
                raise MissingMedia("覆盖素材未登记或已移除")
            if clip["media_type"] == "video" and segment.src_in + segment.duration > clip["duration"] + 1e-6:
                raise InvalidEdit("覆盖镜头超出 B-roll 源片长度")

    def replace(self, timeline: TimelineSpec) -> TimelineSpec:
        if timeline.bgm_file:
            bgm_path(self.db.data_dir, timeline.bgm_file)
        with project_guard(self.db.data_dir, timeline.project_id), self.db.connect(write=True) as conn:
            self._save(conn, timeline)
        return timeline

    def save_edit(self, timeline: TimelineSpec, *, before: TimelineSpec | None = None) -> None:
        # Deleted lines are detached from the timeline. Existing audio stays immutable.
        with self.db.connect(write=True) as conn:
            self._save(conn, timeline)
            if before and before.number_confirmations != timeline.number_confirmations:
                conn.execute("INSERT INTO edit_history(id,project_id,old,new) VALUES(?,?,?,?)",
                             ("manual_"+uuid4().hex,timeline.project_id,before.persisted_json(),timeline.persisted_json()))

    def delete_beat(self, project_id: str, beat_id: str, revision: int) -> TimelineSpec:
        with project_guard(self.db.data_dir, project_id):
            current = self.get(project_id, revision)
            self._voice_only(current)
            remaining = [beat for beat in current.beats if beat.beat_id != beat_id]
            if len(remaining) == len(current.beats):
                raise KeyError(beat_id)
            if not remaining:
                raise ValueError("至少保留一条分镜")
            updated = TimelineSpec.model_validate({**current.model_dump(), "beats": remaining})
            self.save_edit(updated)
            return updated

    def _save_audio_edit(self, timeline: TimelineSpec, stage: Path, target: Path) -> None:
        """Publish one beat's WAV and timeline together while holding the project guard."""
        with ExitStack() as rollback:
            with self.db.connect(write=True) as conn:
                self._save(conn, timeline)
                target.hardlink_to(stage)
                rollback.callback(target.unlink, missing_ok=True)
            rollback.pop_all()

    def add_beat(self, project_id: str, text: str, after_beat_id: str | None, revision: int,
                 widgets: list[MotionWidget] | None = None) -> TimelineSpec:
        text = text.strip()
        if not text or len(text) > 3000:
            raise ValueError("单句文案须包含 1 至 3000 字")
        with project_guard(self.db.data_dir, project_id):
            before = self.get(project_id, revision)
            self._voice_only(before)
            index = len(before.beats)
            if after_beat_id is not None:
                positions = {beat.beat_id: index for index, beat in enumerate(before.beats)}
                index = positions[after_beat_id] + 1
            beat_id = f"beat_{uuid4().hex}"
            target = beat_file(self.db.data_dir, project_id, beat_id)
            directory = project_beats_directory(self.db.data_dir, project_id)
            directory.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=".add-beat-", dir=directory) as scratch:
                stage = Path(scratch) / target.name
                fields = self._speech_fields(before.voice_profile_id, text, stage)
                beat = TimelineBeat(beat_id=beat_id, widgets=widgets or [], **fields)
                used = {cut.clip_id for item in before.beats for cut in item.cuts}
                _arrange_beat(self.library, beat, index, used)
                record = before.model_dump()
                record["beats"].insert(index, beat.model_dump())
                timeline = TimelineSpec.model_validate(record)
                self._save_audio_edit(timeline, stage, target)
            return timeline

    def duplicate(self, project_id: str) -> TimelineSpec:
        with project_guard(self.db.data_dir, project_id):
            record = self.get(project_id).model_dump()
            suffix = " 副本"
            record.update(revision=0, project_id=uuid4().hex, title=record["title"][:256 - len(suffix)] + suffix)
            timeline = TimelineSpec.model_validate(record)
            if timeline.base_mode == "talking_head_aroll":
                self._insert(timeline)
                return timeline
            source = project_beats_directory(self.db.data_dir, project_id)
            folder = project_directory(self.db.data_dir, timeline.project_id)
            target = folder / "beats"
            folder.mkdir(exist_ok=False)
            try:
                target.mkdir()
                for beat in timeline.beats:
                    path = source / f"{beat.audio_version}.wav"
                    if path.is_symlink() or not path.is_file():
                        raise FileNotFoundError(f"分句音频已离线：{beat.text}")
                    shutil.copyfile(path, target / path.name)
                self._insert(timeline)
            except BaseException:
                shutil.rmtree(folder)
                raise
            return timeline

    def archive(self, project_id: str, revision: int, archived: bool = True) -> None:
        with project_guard(self.db.data_dir, project_id), self.db.connect(write=True) as conn:
            row = conn.execute("SELECT timeline_json FROM projects WHERE id=? AND archived=?",
                               (project_id, not archived)).fetchone()
            if not row:
                raise KeyError(project_id)
            timeline = TimelineSpec.model_validate_json(row[0])
            if timeline.revision != revision:
                raise Conflict("工程已变更，请重新核对")
            if not archived:
                validate_consent(conn, timeline)
            timeline.revision += 1
            conn.execute("""UPDATE projects SET archived=?,timeline_json=?,updated_at=?,render_token=NULL,
                            output_revision=CASE WHEN output_revision=? THEN ? ELSE NULL END WHERE id=?""",
                         (archived, timeline.persisted_json(), self._now(), revision, revision + 1, project_id))

    def inventory(self, project_id: str) -> dict:
        with project_guard(self.db.data_dir, project_id):
            timeline = self.get(project_id)
            folder = project_directory(self.db.data_dir, project_id)
            paths = [str(f) for f in folder.iterdir() if f.name not in ("widgets", "beats")] if folder.is_dir() else []
            with self.db.connect() as conn:
                paths.extend(row[0] for row in conn.execute(
                    "SELECT path FROM project_exports WHERE project_id=?", (project_id,)))
                output = conn.execute("SELECT output_path FROM projects WHERE id=?", (project_id,)).fetchone()[0]
            handoff = folder / "handoff"
            if not handoff.is_symlink() and handoff.is_dir():
                paths.extend(str(child) for child in handoff.iterdir())
            if output:
                paths.append(output)
            return {"revision": timeline.revision, "folder": str(folder), "artifacts": sorted(set(paths))}

    def respeak(self, project_id: str, beat_id: str, text: str, revision: int) -> TimelineSpec:
        if not text.strip() or len(text) > 3000:
            raise ValueError("单句文案须包含 1 至 3000 字")
        with project_guard(self.db.data_dir, project_id):
            before = self.get(project_id, revision)
            self._voice_only(before)
            if not any(beat.beat_id == beat_id for beat in before.beats):
                raise KeyError(beat_id)
            version = f"voice_{uuid4().hex}"
            target = beat_file(self.db.data_dir, project_id, version)
            project_beats_directory(self.db.data_dir, project_id)
            with TemporaryDirectory(prefix=".respeak-", dir=target.parent) as directory:
                stage = Path(directory) / "voice.wav"
                fields = self._speech_fields(before.voice_profile_id, text.strip(), stage)
                record = before.model_dump()
                item = next(beat for beat in record["beats"] if beat["beat_id"] == beat_id)
                item.update(fields, audio_version=version, words=[])
                after = TimelineSpec.model_validate(record)
                self._save_audio_edit(after, stage, target)
            return after

    def _insert(self, timeline: TimelineSpec) -> None:
        with self.db.connect(write=True) as conn:
            validate_consent(conn, timeline)
            self._validate_covers(conn, timeline)
            if timeline.base_mode == "voice_beats" and not conn.execute("SELECT 1 FROM voice_profiles WHERE id=?", (timeline.voice_profile_id,)).fetchone():
                raise Conflict("工程音色已被移除")
            conn.execute(
                "INSERT INTO projects(id,title,updated_at,timeline_json) VALUES(?,?,?,?)",
                (timeline.project_id, timeline.title, self._now(), timeline.persisted_json()),
            )

            self._remember(conn, timeline)

    def _save(self, conn, timeline: TimelineSpec, *, reprobed=False) -> None:
        validate_consent(conn, timeline)
        # Older timelines have no version catalog. Capture their original audio on first edit.
        row = conn.execute("SELECT timeline_json FROM projects WHERE id=?", (timeline.project_id,)).fetchone()
        if row:
            previous = TimelineSpec.model_validate_json(row[0])
            if previous.base_mode != timeline.base_mode or previous.aroll_source != timeline.aroll_source:
                raise InvalidEdit("工程模式和口播原片不能通过编辑切换")
            if not reprobed and {s.source_id: s for s in previous.aroll_sources} != {
                    s.source_id: s for s in timeline.aroll_sources}:
                raise InvalidEdit("口播源变更需单独探测")
            old_locks = {(x.lock_id, x.target_kind, x.target_id) for x in previous.user_locks}
            new_locks = {(x.lock_id, x.target_kind, x.target_id) for x in timeline.user_locks}
            if previous.aroll_sources and not old_locks <= new_locks:
                if previous.model_dump(exclude_computed_fields=True, exclude={"user_locks"}) != timeline.model_dump(
                        exclude_computed_fields=True, exclude={"user_locks"}):
                    raise Conflict("解锁需单独提交")
            check_locks(previous, timeline)
            self._remember(conn, previous)
        self._validate_covers(conn, timeline)
        self._remember(conn, timeline)
        if timeline.base_mode == "voice_beats" and not conn.execute("""SELECT 1 FROM projects WHERE id=? AND
                 (json_extract(timeline_json,'$.voice_profile_id')=? OR EXISTS
                  (SELECT 1 FROM voice_profiles WHERE id=? AND NOT archived))""",
                 (timeline.project_id, timeline.voice_profile_id, timeline.voice_profile_id)).fetchone():
            raise Conflict("工程音色已变更，请重新选择")
        revision = timeline.revision
        timeline.revision += 1
        result = conn.execute(
            """UPDATE projects SET title=?,timeline_json=?,updated_at=?,render_token=NULL,output_revision=NULL
               WHERE id=? AND NOT archived AND COALESCE(json_extract(timeline_json,'$.revision'),0)=?""",
            (timeline.title, timeline.persisted_json(), self._now(), timeline.project_id, revision),
        )
        if not result.rowcount:
            raise Conflict("工程版本冲突，未覆盖已有编辑")

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()
