"""Frame-accurate Studio rendering and read-only asset proxies."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from PIL import Image, ImageOps

from .config import atomic_writer, managed_directory, save_upload
from .consent import validate_consent
from .db import Database
from .dialogue import OfflineMedia, cache_guard, dialogue_file, media_record, online_source, require_online
from .indexer import AssetLibrary, _media_command, _no_op, _video_metadata
from .media_clock import VT_CLOCK, inspect_audio, inspect_clock, verify_audio, verify_clock
from .motion_gfx import effect_wav, widget_png
from .processes import media_binary, stop_process, tool_environment
from .timeline import (
    SUBTITLE_SCALES,
    SUBTITLE_THEMES,
    MotionWidget,
    TimelineBeat,
    TimelineSpec,
    VisualCut,
    bgm_path,
    project_directory,
    visual_segments,
)


FPS = 30
WIDTH = 1080
HEIGHT = 1920
WORK_ROOT = Path("/tmp")
_VIDEO_FORMAT = "format=yuv444p,setsar=1,settb=1/30,setpts=N"


def _seconds(value: float) -> str:
    return f"{value:.9f}"


def _frame(seconds: float) -> int:
    return round(seconds * FPS)


def _publish(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with atomic_writer(destination, prefix=".render-") as temporary, source.open("rb") as finished:
        shutil.copyfileobj(finished, temporary)


def _probe(path: str | Path, cwd: Path) -> dict[str, Any]:
    return json.loads(_media_command(
        "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-show_streams",
        "-show_format", "-of", "json", path, cwd=cwd,
    ))


def widget_span(beat: TimelineBeat, widget: MotionWidget) -> tuple[float, float] | None:
    """Return absolute onset and duration, clipped to the containing beat."""
    remaining = beat.duration - widget.start_offset
    if remaining <= 0:
        return None
    duration = remaining if widget.duration is None else min(remaining, widget.duration)
    start = beat.start_sec + widget.start_offset
    start_f, end_f = _frame(start), _frame(start + duration)
    if start_f >= end_f:
        return None
    return start_f / FPS, (end_f - start_f) / FPS


def _ass_time(seconds: float) -> str:
    hours, remainder = divmod(round(seconds * 100), 360_000)
    minutes, remainder = divmod(remainder, 6000)
    sec, fraction = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{sec:02d}.{fraction:02d}"


def _ass_escape(text: str) -> str:
    safe = text.replace("\\", "＼").replace("{", "｛").replace("}", "｝")
    return re.sub(r"\r\n?|\n", r"\\N", safe)


def _phrases(tokens: list[tuple[str, float, float]]) -> list[tuple[str, float, float]]:
    """Attach punctuation to speech and group short ASR tokens into readable phrases."""
    groups = []
    buffer = ""
    start = end = 0.0
    for text, left, right in tokens:
        if not text:
            continue
        spoken = re.sub(r"\W+", "", buffer)
        if (len(spoken) >= 2 and re.search(r"\w", text)
                and (len(spoken) >= 4 or re.search(r"[，。！、？,!?]$", buffer) or left - end >= 0.25)):
            groups.append((buffer, start, end))
            buffer = ""
        if not buffer:
            start = left
        buffer += text
        end = max(end, right)
    if buffer:
        if groups and len(re.sub(r"\W+", "", buffer)) < 2:
            previous, start, _ = groups.pop()
            buffer = previous + buffer
        groups.append((buffer, start, end))
    return groups


def _caption_pages(timeline: TimelineSpec):
    if timeline.is_talking_head:
        page = []
        length = 0
        for word in timeline.mapped_words:
            text = word.display_text
            if not text:
                continue
            left, right = word.out_start_f / FPS, word.out_end_f / FPS
            if page and re.search(r"\w", text) and (length + len(text) > 16 or left - page[-1][2] > 0.55
                                                     or re.search(r"[。！？!?]$", page[-1][0])):
                yield "01", page[0][1], page[-1][2], "", page
                length, page = 0, []
            page.append((text, left, right))
            length += len(text)
        if page:
            yield "01", page[0][1], page[-1][2], "", page
        return
    for beat in timeline.beats:
        if beat.audio_duration <= 0:
            continue
        start, end = beat.start_sec, beat.start_sec + beat.audio_duration
        words = [(w.display_text, start+w.src_in, min(end, start+w.src_out))
                 for w in beat.words if w.src_in < beat.audio_duration]
        yield beat.subtitle_style, start, end, beat.text, words


def _caption_events(timeline: TimelineSpec, palette: dict):
    if timeline.aroll_sources:
        rgb = palette["02"][1:]
        bgr = rgb[4:6] + rgb[2:4] + rgb[0:2]
        by_id = {word.word_id: word for word in timeline.mapped_words}
        for page in timeline.caption_pages:
            text = []
            zoom = round(100*page.scale)
            for key in page.word_ids:
                word = by_id[key]
                token = _ass_escape(word.display_text)
                if word.emphasis:
                    token = rf"{{\c&H{bgr}&\fscx{zoom}\fscy{zoom}}}" + token + r"{\rTier01}"
                text.append(token)
            yield "01", page.out_start_f / FPS, page.out_end_f / FPS, "".join(text)
        return
    for tier, start, end, sentence, tokens in _caption_pages(timeline):
        groups = _phrases(tokens)
        if not groups:
            if sentence.strip():
                yield tier, start, end, _ass_escape(sentence)
            continue
        rgb = palette["03" if tier == "02" else "02"][1:]
        bgr = rgb[4:6] + rgb[2:4] + rgb[0:2]
        highlight = rf"{{\c&H{bgr}&\fscx106\fscy106}}"
        reset = rf"{{\rTier{tier}}}"
        plain = [_ass_escape(text) for text, _, _ in groups]
        cursor = start
        for i, (_, left, right) in enumerate(groups):
            left, right = max(cursor, left), min(end, right)
            if left >= right:
                continue
            if cursor < left:
                yield tier, cursor, left, "".join(plain)
            # Nonoverlapping ASS events replace the line in place, never stack two subtitles.
            active = plain.copy()
            active[i] = highlight + active[i] + reset
            yield tier, left, right, "".join(active)
            cursor = right
        if cursor < end:
            yield tier, cursor, end, "".join(plain)


def _subtitle_file(timeline: TimelineSpec, path: Path) -> None:
    styles = [
        "[Script Info]", "ScriptType: v4.00+", "WrapStyle: 0", "ScaledBorderAndShadow: yes",
        f"PlayResX: {WIDTH}", f"PlayResY: {HEIGHT}", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
    ]
    palette = SUBTITLE_THEMES[timeline.subtitle_theme]
    styles.append(f"; Subtitle anchor at {timeline.subtitle_y_percent}% of the video height")
    for tier, scale in SUBTITLE_SCALES.items():
        rgb = palette[tier][1:]
        bgr = rgb[4:6] + rgb[2:4] + rgb[0:2]
        size = round(timeline.subtitle_font_size * scale)
        bold = 0 if tier == "01" else -1
        outline = {"01": 3, "02": 4, "03": 5}[tier]
        styles.append(
            f"Style: Tier{tier},Hiragino Sans GB,{size},&H00{bgr},&H00FFFFFF,&H00141414,"
            f"&H64000000,{bold},0,0,0,100,100,0,0,1,{outline},2,5,70,70,0,1"
        )
    lines = [
        *styles, "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    y = round(timeline.subtitle_y_percent * HEIGHT / 100)
    for tier, left, right, text in _caption_events(timeline, palette):
        # libass uses millisecond timestamps. The nearest centisecond could
        # start one frame late. Floor both edges for the sample-clock timeline.
        if timeline.aroll_sources:
            left, right = (_frame(t)*100//FPS/100 for t in (left, right))
        start, end = _ass_time(left), _ass_time(right)
        if start != end:
            lines.append(f"Dialogue: 0,{start},{end},Tier{tier},,0,0,0,,"
                         f"{{\\pos({WIDTH // 2},{y})}}{text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@dataclass
class _Segment:
    cut: VisualCut | None
    start: int
    frames: int
    clip: dict[str, Any] | None
    source: Path | None
    fade_frames: int = 0
    fallback: str | None = None
    track: str = "visual"

    @property
    def captured(self) -> int:
        return self.frames + self.fade_frames


class _Graph:
    def __init__(self, directory: Path):
        self.directory = directory
        self.inputs: list[str] = []
        self.filters: list[str] = []
        self.count = 0

    def input(self, path: Path, *options: str) -> int:
        if path.parent != self.directory:
            extension = path.suffix.casefold()
            if not re.fullmatch(r"\.[a-z0-9]+", extension, flags=re.ASCII):
                extension = ".bin"
            alias = self.directory / f"input{self.count}{extension}"
            alias.symlink_to(path)
            path = alias
        self.inputs.extend(("-protocol_whitelist", "file,pipe", *options, "-i", path.name))
        self.count += 1
        return self.count - 1

    def filter(self, expression: str) -> None:
        self.filters.append(expression)

    def write(self) -> str:
        name = "filters.txt"
        (self.directory / name).write_text(";\n".join(self.filters) + "\n", encoding="ascii")
        return name


def _camera_motion(mode: str, frames: int, still: bool) -> str:
    if mode == "none":
        return ""
    phase = f"min(1,on/{max(1, frames - 1)})"
    zoom = {
        "gentle_push": f"1+0.075*{phase}",
        "kenburns_in": f"1+0.17*{phase}",
        "kenburns_out": f"1.17-0.17*{phase}",
        "punch_in": f"1+0.22*min(1,on/{max(1, min(7, frames - 1))})",
    }[mode]
    x = "iw/2-iw/zoom/2"
    if mode.startswith("kenburns"):
        x = f"(iw-iw/zoom)*(0.48+0.12*{phase})"
    return (
        f"zoompan=z='{zoom}':x='{x}':y='ih/2-ih/zoom/2':"
        f"d={frames if still else 1}:s={WIDTH}x{HEIGHT}:fps={FPS},"
    )


def _sdr_filter(metadata: dict, directory: Path) -> str:
    """HDR BT.2020 to SDR BT.709 using a small local LUT, including FFmpeg without zscale."""
    if not metadata.get("is_hdr"):
        return ""
    pq = metadata["color_transfer"] == "smpte2084"
    path = directory / ("pq.cube" if pq else "hlg.cube")
    if not path.exists():
        import numpy as np

        # .cube stores red as the fastest axis. Decode PQ/HLG before gamut conversion.
        b, g, r = np.mgrid[0:1:33j, 0:1:33j, 0:1:33j]
        code = np.stack((r, g, b), axis=-1).reshape(-1, 3)
        if pq:
            p = code ** (32 / 2523)
            rgb = 10000 * (np.maximum(p - 3424 / 4096, 0) / (2413/128 - 2392/128 * p)) ** (16384/2610)
        else:
            scene = np.where(code <= 0.5, code ** 2 / 3,
                             (np.exp((code - 0.55991073) / 0.17883277) + 0.28466892) / 12)
            rgb = 1000 * scene * (scene @ [0.2627, 0.678, 0.0593])[:, None] ** 0.2
        linear = rgb @ np.array([[1.6605, -0.5876, -0.0729], [-0.1246, 1.1329, -0.0083],
                                 [-0.0182, -0.1006, 1.1188]]).T
        # A luminance shoulder preserves neutral highlights and avoids hard clipping at 100 nits.
        y = rgb @ [0.2627, 0.678, 0.0593]
        sdr = np.clip(linear / (100 + y[:, None]), 0, 1)
        encoded = np.where(sdr < 0.018, 4.5 * sdr, 1.099 * sdr ** 0.45 - 0.099)
        np.savetxt(path, encoded, fmt="%.7f", header="LUT_3D_SIZE 33", comments="")
    return (f"scale=in_color_matrix=bt2020:out_range=pc,format=rgb48le,lut3d=file={path.name},"
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv444p,"
            "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709,")


def _frame_gate(start: int, end: int) -> str:
    # FFmpeg 4.4 evaluates overlay's n against both inputs. A shifted overlay
    # can reset that counter. PTS is already on the common 1/FPS time base.
    return f"between(round(t*{FPS}),{start},{end - 1})"


def _talking_video(graph: _Graph, segments: list[_Segment], checkpoint: Callable[[], None]) -> str:
    """Join complete source spans, then overlay each upper-track shot exactly once."""
    base = [item for item in segments if item.track == "aroll"]
    upper = [item for item in segments if item.track == "broll"]
    labels = []
    for i, piece in enumerate(base):
        checkpoint()
        labels.append(_normalize_video(graph, piece, i))
    video = labels[0]
    if len(base) > 1:
        inputs = "".join(f"[{label}]" for label in labels)
        graph.filter(f"{inputs}concat=n={len(labels)}:v=1:a=0,{_VIDEO_FORMAT}[aroll]")
        video = "aroll"
    for i, piece in enumerate(upper, len(base)):
        checkpoint()
        label = _normalize_video(graph, piece, i)
        start, end = piece.start, piece.start + piece.frames
        graph.filter(f"[{label}]settb=1/30,setpts=N+{start}[layer{i}]")
        graph.filter(f"[{video}][layer{i}]overlay=0:0:format=yuv444:eof_action=pass:repeatlast=0:"
                     f"enable='{_frame_gate(start, end)}',settb=1/30,setpts=N[covered{i}]")
        video = f"covered{i}"
    return video


def _normalize_video(graph: _Graph, segment: _Segment, index: int) -> str:
    label = f"shot{index}"
    capture = segment.captured
    if segment.cut is None:
        graph.filter(
            f"color=c=0x171B22:s={WIDTH}x{HEIGHT}:r={FPS},"
            f"trim=end_frame={capture},{_VIDEO_FORMAT}[{label}]"
        )
        return label
    clip, cut, source = segment.clip, segment.cut, segment.source
    assert clip is not None and source is not None
    still = clip["media_type"] == "image"
    if still:
        normalized = graph.directory / f"still{index}.png"
        with Image.open(source) as original:
            photo = ImageOps.exif_transpose(original).convert("RGB")
            photo.thumbnail((4096, 4096), Image.Resampling.LANCZOS)
            photo.save(normalized)
        input_index = graph.input(normalized)
    else:
        input_index = graph.input(
            source, "-ss", _seconds(cut.source_in + clip.get("video_delay", 0)),
            "-t", _seconds(capture / FPS + 1 / FPS), "-threads", "2", "-an"
        )
    source_label = f"{input_index}:v:0" if still else f"{input_index}:{clip['stream_index']}"
    if not still:
        normalization = _sdr_filter(clip, graph.directory)
        if normalization:
            graph.filter(f"[{source_label}]{normalization}setsar=1[sdr{index}]")
            source_label = f"sdr{index}"
    if segment.track == "aroll":
        # Crop at source resolution. Keep an upper-body anchor across the two sizes.
        zoom = 1.10 if cut.camera_motion == "punch_in" else 1.00
        subject_x = min(1.0, max(0, float(clip.get("subject_x", 0.5))))
        graph.filter(
            f"[{source_label}]crop=w='trunc(min(iw,ih*9/16)/{zoom}/2)*2':"
            f"h='trunc(min(ih,iw*16/9)/{zoom}/2)*2':"
            f"x='clip(iw*{subject_x:.6f}-ow/2,0,iw-ow)':y='(ih-oh)*0.28',"
            f"scale={WIDTH}:{HEIGHT},fps={FPS}:start_time=0,tpad=stop_mode=clone:stop={capture},"
            f"trim=end_frame={capture},{_VIDEO_FORMAT}[{label}]"
        )
        return label
    if cut.framing == "blur_pad":
        graph.filter(f"[{source_label}]split=2[back{index}][front{index}]")
        graph.filter(
            f"[back{index}]scale={WIDTH // 4}:{HEIGHT // 4}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH // 4}:{HEIGHT // 4},gblur=sigma=10,"
            f"scale={WIDTH}:{HEIGHT},setsar=1[blur{index}]"
        )
        graph.filter(
            f"[front{index}]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
            f"setsar=1[fit{index}]"
        )
        graph.filter(
            f"[blur{index}][fit{index}]overlay=x=(W-w)/2:y=(H-h)/2[framed{index}]"
        )
        framing = f"[framed{index}]"
    else:
        subject_x = min(1.0, max(0.0, float(clip.get("subject_x", 0.5))))
        framing = (
            f"[{source_label}]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH}:{HEIGHT}:x='max(0,min(iw-ow,iw*{subject_x:.6f}-ow/2))':y=(ih-oh)/2,"
        )
    motion = _camera_motion(cut.camera_motion, capture, still)
    if still and not motion:
        motion = f"loop=loop=-1:size=1:start=0,setpts=N/({FPS}*TB),fps={FPS},"
    if not still:
        motion = f"fps={FPS}:start_time=0," + motion
    padding = f"tpad=stop_mode=clone:stop={capture}," if not still else ""
    graph.filter(
        f"{framing}{motion}{padding}trim=end_frame={capture},{_VIDEO_FORMAT}[{label}]"
    )
    return label


def _join_video(graph: _Graph, segments: list[_Segment], checkpoint: Callable[[], None]) -> str:
    labels = []
    for index, segment in enumerate(segments):
        checkpoint()
        labels.append(_normalize_video(graph, segment, index))
    current = labels[0]
    for index, (left, right) in enumerate(zip(segments, segments[1:], strict=False)):
        following = labels[index + 1]
        if left.fade_frames:
            assert left.cut is not None
            duration = _seconds(left.fade_frames / FPS)
            offset = _seconds(right.start / FPS)
            transition = left.cut.transition_out.kind
            operation = f"xfade=transition={transition}:duration={duration}:offset={offset}"
        else:
            operation = "concat=n=2:v=1:a=0"
        next_label = f"join{index}"
        graph.filter(f"[{current}][{following}]{operation},{_VIDEO_FORMAT}[{next_label}]")
        current = next_label
    return current


def _animation(widget: MotionWidget, fraction: float) -> tuple[float, float]:
    if widget.animation in {"pop_card", "fan_stack"}:
        weight = fraction - 1
        spring = 1 + 2.70158 * weight**3 + 1.70158 * weight**2
        amount = 0.35 if widget.animation == "pop_card" else 0.28
        return 1 - amount * (1 - spring), 0 if widget.animation == "pop_card" else (1 - fraction) ** 3 * 24
    ease = 1 - (1 - fraction) ** 3
    if widget.animation == "type_pill":
        return 0.86 + 0.14 * ease, 12 * (1 - ease)
    return 1.0, 64 * (1 - ease)


def _widget_size(widget: MotionWidget, image: Image.Image) -> tuple[int, int]:
    scale = min(WIDTH * widget.scale / image.width, HEIGHT * 0.94 / image.height)
    return max(1, round(image.width * scale)), max(1, round(image.height * scale))


def _canvas_size(width: int, height: int) -> tuple[int, int]:
    return round(width * 1.12) + 2, round(height * 1.12) + 130


def _widget_frame(image: Image.Image, zoom: float, rise: float, alpha: float) -> Image.Image:
    size = (max(1, round(image.width * zoom)), max(1, round(image.height * zoom)))
    resized = image.resize(size, Image.Resampling.LANCZOS)
    if alpha < 1:
        resized.putalpha(resized.getchannel("A").point(lambda value: round(value * alpha)))
    canvas = Image.new("RGBA", _canvas_size(*image.size))
    canvas.alpha_composite(resized, ((canvas.width - resized.width) // 2,
                                     (canvas.height - resized.height) // 2 + round(rise)))
    return canvas


def _widget_frames(widget: MotionWidget, tile: Path, target: Path, frames: int = 30) -> tuple[int, int]:
    with Image.open(tile) as raw:
        image = raw.convert("RGBA").resize(_widget_size(widget, raw), Image.Resampling.LANCZOS)
    leave = min(6, frames // 3)
    enter = max(1, min(10, frames - leave - 1))
    for frame in range(frames):
        path = target / f"frame{frame:02d}.png"
        if enter < frame < frames - leave:
            # The hold is one PNG inode no matter how long the card stays up.
            os.link(target / f"frame{enter:02d}.png", path)
            continue
        zoom, rise = _animation(widget, min(1, frame / enter))
        alpha = 1.0
        if widget.animation in {"slide_up", "type_pill"}:
            alpha = min(1.0, (frame + 1) / min(5, enter + 1))
        if frame >= frames - leave:
            t = (frame - frames + leave + 1) / (leave + 1)
            eased = t * t * (3 - 2 * t)
            zoom *= 1 - 0.055 * eased
            alpha *= 1 - eased
        _widget_frame(image, zoom, rise, alpha).save(path, compress_level=1)
    return _canvas_size(*image.size)


def _mix(graph: _Graph, inputs: list[str], label: str) -> str:
    if len(inputs) == 1:
        return inputs[0]
    links = "".join(f"[{item}]" for item in inputs)
    graph.filter(f"{links}amix=inputs={len(inputs)}:normalize=0:dropout_transition=0[{label}]")
    return label


def timed_widgets(timeline: TimelineSpec):
    if timeline.aroll_sources:
        by_id = {w.widget_id: w for w in timeline.widgets}
        for win in timeline.widget_windows:
            yield by_id[win.widget_id], (win.out_start_f / FPS, (win.out_end_f-win.out_start_f) / FPS)
    for beat in timeline.beats:
        for widget in beat.widgets:
            yield widget, widget_span(beat, widget)


class Renderer:
    """Render full timeline movies and regenerate versioned source proxies."""

    def __init__(self, db: Database, library: AssetLibrary, *, publication: bool = False):
        self.publication = publication
        self.db = db
        self.library = library

    def check_destination(self, project_id: str, output: Path | None) -> Path:
        if output is None:
            return self._destination(project_directory(self.db.data_dir, project_id) / "output.mp4", project_id=project_id)
        return self._destination(Path(output))

    def _destination(self, path: Path, *, project_id: str | None = None) -> Path:
        # Custom targets must be new files directly inside the managed exports folder.
        # Only the implicit, per-project output may be replaced.
        path = path.expanduser().absolute()
        if path.is_symlink() or path.suffix.lower() != ".mp4":
            raise ValueError("请选择普通 MP4 文件")
        destination = path.parent.resolve() / path.name
        if project_id is None:
            directory = managed_directory(self.db.data_dir, "exports", create=True)
            if destination.parent != directory or path.exists() or path.parent.is_symlink():
                raise ValueError(f"另存须使用 {directory} 中未占用的文件名")
        else:
            expected = project_directory(self.db.data_dir, project_id) / "output.mp4"
            if destination != expected or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
                raise ValueError("本工程成片路径异常")
        with self.db.connect() as conn:
            conflicts = conn.execute("""
                SELECT r.path || '/' || f.path FROM files f JOIN roots r ON f.root_id=r.id
                WHERE f.path LIKE '%.mp4' AND lower(r.path || '/' || f.path)=lower(?)
                UNION ALL SELECT output_path FROM projects WHERE id IS NOT ? AND lower(output_path)=lower(?)
                UNION ALL SELECT path FROM project_exports WHERE project_id IS NOT ? AND lower(path)=lower(?)
            """, (str(destination), project_id, str(destination), project_id, str(destination))).fetchone()
            if conflicts:
                raise ValueError("目标已登记为原片或其他工程的成片")
        return destination

    def _segments(self, timeline: TimelineSpec, checkpoint: Callable[[], None]) -> list[_Segment]:
        segments = []
        media: dict[Path, dict[str, Any]] = {}
        sources = {}

        def load(clip_id: str) -> tuple[dict, Path]:
            if clip_id not in sources:
                clip = media_record(self.library, clip_id)
                source = online_source(self.library, clip, normalized=clip["media_type"] == "image")
                if clip["media_type"] == "video":
                    if source not in media:
                        media[source] = _video_metadata(source)
                    clip = {**clip, **media[source]}
                sources[clip_id] = clip, source
            return sources[clip_id]

        if timeline.is_talking_head:
            for item in timeline.render_segments:
                checkpoint()
                clip, source = load(item.clip_id)
                cut = VisualCut(cut_id=item.cover_id or item.span_id, clip_id=item.clip_id, source_in=item.src_in,
                                duration=item.duration, framing=item.framing, camera_motion=item.camera_motion)
                segments.append(_Segment(cut, item.out_start_f, item.out_end_f - item.out_start_f,
                                         clip, source, track=item.track))
            return segments
        for visual in visual_segments(timeline):
            checkpoint()
            start = _frame(visual.start)
            frames = _frame(visual.start + visual.duration) - start
            if frames <= 0:
                continue
            clip = None
            source = None
            if visual.cut:
                clip, source = load(visual.cut.clip_id)
                if clip["media_type"] == "video" and visual.cut.source_in >= clip["duration"]:
                    raise ValueError(f"镜头入点已达到素材结尾：{visual.cut.clip_id}")
            segments.append(_Segment(visual.cut, start, frames, clip, source))
        for previous, current in zip(segments, segments[1:], strict=False):
            if current.start != previous.start + previous.frames:
                raise ValueError("时间线的镜头区间不连续")
            if not previous.cut or previous.cut.transition_out.kind == "cut":
                continue
            proposed = _frame(previous.cut.transition_out.duration)
            if not current.cut:
                previous.fallback = "missing_next_cut"
            elif proposed <= 0 or proposed >= current.frames:
                previous.fallback = "transition_duration"
            elif previous.clip and previous.clip["media_type"] == "video" and (
                previous.cut.source_in + (previous.frames + proposed) / FPS > previous.clip["duration"] + 1e-6
            ):
                previous.fallback = "source_tail_short"
            else:
                previous.fade_frames = proposed
        return segments

    def widget_preview(self, timeline: TimelineSpec, widget_id: str) -> Path:
        with self.db.connect() as conn:
            validate_consent(conn, timeline)
        for widget, _ in timed_widgets(timeline):
            if widget.widget_id != widget_id:
                continue
            directory = project_directory(self.db.data_dir, timeline.project_id) / "widgets"
            if directory.is_symlink() or not directory.resolve().is_relative_to(self.db.data_dir):
                raise ValueError("图卡目录不在工作台数据目录内")
            paint = widget.model_dump_json(exclude={"start_offset", "start_word_id", "source_id", "src_in",
                                                     "duration", "x_percent", "y_percent", "sfx"})
            signature = hashlib.sha256(("tile-v2" + paint).encode()).hexdigest()
            path = directory / (f"{signature}.png" if timeline.aroll_sources else f"{widget_id}.png")
            directory.mkdir(parents=True, exist_ok=True)
            if timeline.aroll_sources and path.is_file() and not path.is_symlink():
                return path
            with TemporaryDirectory(prefix="studio-widget-", dir=WORK_ROOT) as temporary:
                raw = Path(temporary) / "tile.png"
                widget_png(widget, self.library, raw)
                with Image.open(raw) as tile:
                    scaled = tile.convert("RGBA").resize(_widget_size(widget, tile), Image.Resampling.LANCZOS)
                _widget_frame(scaled, 1.0, 0.0, 1.0).save(raw)
                _publish(raw, path)
            return path
        raise FileNotFoundError(f"图卡不存在：{widget_id}")

    def _widgets(
        self, graph: _Graph, timeline: TimelineSpec, video: str, effects: list[tuple[str, float]],
        checkpoint: Callable[[], None],
    ) -> str:
        index = 0
        for widget, span in timed_widgets(timeline):
            if span is None:
                continue
            checkpoint()
            start, duration = span
            tile = graph.directory / f"tile{index}.png"
            widget_png(widget, self.library, tile)
            directory = graph.directory / f"widget{index}"
            directory.mkdir()
            start_f, end_f = _frame(start), _frame(start + duration)
            width, height = _widget_frames(widget, tile, directory, end_f - start_f)
            # image2 needs a relative sequence template instead of a file symlink.
            graph.inputs.extend(("-framerate", str(FPS), "-i", f"{directory.name}/frame%02d.png"))
            input_index = graph.count
            graph.count += 1
            graph.filter(f"[{input_index}:v]format=yuva444p,settb=1/30,setpts=N+{start_f}[tile{index}]")
            x = round(WIDTH * widget.x_percent / 100 - width / 2)
            y = round(HEIGHT * widget.y_percent / 100 - height / 2)
            output = f"widget{index}"
            graph.filter(
                f"[{video}][tile{index}]overlay=x={x}:y={y}:format=yuv444:"
                f"eof_action=pass:repeatlast=0:enable='{_frame_gate(start_f, end_f)}'[{output}]"
            )
            video = output
            if widget.sfx != "none":
                effects.append((widget.sfx, start))
            index += 1
        return video

    def _voice_input(self, graph: _Graph, timeline: TimelineSpec, beat: TimelineBeat) -> int:
        source = dialogue_file(self.library, self.db.data_dir, timeline, beat).resolve(strict=True)
        if not source.is_relative_to(self.db.data_dir) or not source.is_file():
            raise FileNotFoundError(f"无法读取配音：{beat.beat_id}")
        return graph.input(source)

    def _audio(
        self, graph: _Graph, timeline: TimelineSpec, effects: list[tuple[str, float]],
        checkpoint: Callable[[], None],
    ) -> str:
        labels = []
        if timeline.is_talking_head:
            dialogue = dialogue_file(self.library, self.db.data_dir, timeline)
            index = graph.input(dialogue)
            graph.filter(f"[{index}:a:0]aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS[pcm]")
            if not timeline.bgm_file and not effects:
                return "pcm"
            labels.append("pcm")
        for index, beat in enumerate([] if timeline.is_talking_head else timeline.beats):
            if beat.duration <= 0:
                continue
            checkpoint()
            beat_length = _seconds(beat.duration)
            if beat.audio_duration > 0:
                audio = self._voice_input(graph, timeline, beat)
                prefix = (
                    f"[{audio}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                    f"atrim=duration={_seconds(beat.audio_duration)},apad=whole_dur={beat_length},"
                )
            else:
                prefix = "anullsrc=r=48000:cl=stereo,"
            label = f"beat{index}"
            graph.filter(f"{prefix}atrim=duration={beat_length},asetpts=PTS-STARTPTS[{label}]")
            labels.append(label)
        if len(labels) > 1:
            linked = "".join(f"[{label}]" for label in labels)
            graph.filter(f"{linked}concat=n={len(labels)}:v=0:a=1[voice]")
            voice = "voice"
        else:
            voice = labels[0]
        graph.filter(
            f"[{voice}]loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,"
            "aformat=sample_fmts=fltp:channel_layouts=stereo[normalized]"
        )
        mixed = ["normalized"]
        target = _seconds(timeline.duration)
        if timeline.bgm_file:
            music = bgm_path(self.db.data_dir, timeline.bgm_file)
            input_index = graph.input(music, "-stream_loop", "-1")
            graph.filter(
                f"[{input_index}:a:0]aresample=48000,aformat=channel_layouts=stereo,"
                f"atrim=duration={target},asetpts=PTS-STARTPTS,volume={timeline.bgm_volume:.6f}[music]"
            )
            if timeline.bgm_ducking:
                graph.filter("[normalized]asplit=2[narration][side]")
                graph.filter("[music][side]sidechaincompress=threshold=0.025:ratio=6:attack=15:release=240[ducked]")
                mixed = ["narration", "ducked"]
            else:
                mixed.append("music")
        samples: dict[str, int] = {}
        for index, (effect, _) in enumerate(effects):
            path = graph.directory / f"effect{index}.wav"
            if effect not in samples:
                effect_wav(effect, path)
                samples[effect] = graph.input(path)
        uses = {effect: [index for index, value in enumerate(effects) if value[0] == effect] for effect in samples}
        for effect, indexes in uses.items():
            links = "".join(f"[effectin{index}]" for index in indexes)
            source = f"[{samples[effect]}:a:0]aresample=48000,aformat=channel_layouts=stereo"
            split = f",asplit={len(indexes)}" if len(indexes) > 1 else ""
            graph.filter(f"{source}{split}{links}")
        for index, (_, when) in enumerate(effects):
            samples_delay = round(when * 48000)
            graph.filter(
                f"[effectin{index}]adelay={samples_delay}S:all=1,volume=0.22[effect{index}]"
            )
            mixed.append(f"effect{index}")
        audio = _mix(graph, mixed, "mix")
        graph.filter(
            f"[{audio}]alimiter=limit=0.97:level=false:attack=1,apad=whole_dur={target},"
            f"atrim=duration={target},asetpts=PTS-STARTPTS[aout]"
        )
        return "aout"

    @staticmethod
    def _run(
        command: list[str], directory: Path, duration: float,
        progress: Callable[[dict[str, Any]], None], checkpoint: Callable[[], None],
    ) -> None:
        with (directory / "ffmpeg.log").open("w+b") as diagnostics:
            with subprocess.Popen(
                [media_binary(command[0]), *command[1:]], cwd=directory, env=tool_environment(), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=diagnostics, text=True, encoding="utf-8",
            ) as process:
                assert process.stdout is not None
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    try:
                        while process.poll() is None:
                            checkpoint()
                            if selector.select(timeout=0.2):
                                line = process.stdout.readline()
                                if line.startswith("out_time_us=") and line[12:].strip().lstrip("-").isdigit():
                                    elapsed = int(line[12:]) / 1_000_000
                                    progress({"stage": "encode", "progress": min(0.99, max(0.0, elapsed / duration))})
                        if process.returncode:
                            position = diagnostics.seek(0, os.SEEK_END)
                            diagnostics.seek(max(0, position - 10000))
                            error = diagnostics.read().decode("utf-8", errors="replace").strip()
                            raise RuntimeError(f"FFmpeg 退出码 {process.returncode}：{error}")
                    finally:
                        stop_process(process)

    def publish(self, timeline: TimelineSpec, staged: Path) -> Path:
        project = project_directory(self.db.data_dir, timeline.project_id)
        target = self._destination(project / "output.mp4", project_id=timeline.project_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        staged.replace(target)
        return target

    def render(
        self,
        timeline: TimelineSpec,
        output: Path | None = None,
        *,
        staging: Path | None = None,
        progress: Callable[[dict[str, Any]], None] = _no_op,
        checkpoint: Callable[[], None] = _no_op,
    ) -> dict[str, Any]:
        """Encode a timeline using VideoToolbox, verify both streams, then publish atomically."""
        checkpoint()
        with self.db.connect() as conn:
            validate_consent(conn, timeline, publication=self.publication)
        require_online(self.library, timeline)
        if timeline.total_frames < 1:
            raise ValueError("时间线至少要包含一帧")
        owner = timeline.project_id if output is None else None
        destination = self.check_destination(timeline.project_id, output)
        segments = self._segments(timeline, checkpoint)
        total_frames = timeline.total_frames
        transitions = []
        effects = []
        for segment in segments:
            if segment.fade_frames or segment.fallback:
                assert segment.cut is not None
                transition = segment.cut.transition_out
                offset = (segment.start + segment.frames) / FPS
                tail = segment.fade_frames / FPS
                transitions.append({
                    "cut_id": segment.cut.cut_id, "start": offset,
                    "kind": transition.kind if segment.fade_frames else "cut",
                    "requested": transition.kind, "duration": tail,
                    "source_capture_duration": segment.captured / FPS, "fallback": segment.fallback,
                })
                if segment.fade_frames and transition.sfx != "none":
                    effects.append((transition.sfx, offset))
        progress({"stage": "prepare", "progress": 0.0})
        with TemporaryDirectory(prefix="studio-render-", dir=WORK_ROOT) as temporary:
            directory = Path(temporary)
            graph = _Graph(directory)
            video = (_talking_video if timeline.is_talking_head else _join_video)(graph, segments, checkpoint)
            video = self._widgets(graph, timeline, video, effects, checkpoint)
            _subtitle_file(timeline, directory / "subtitles.ass")
            graph.filter(
                f"[{video}]tpad=stop_mode=clone:stop={total_frames},trim=end_frame={total_frames},"
                "settb=1/30,setpts=N,ass=subtitles.ass,format=yuv420p[vout]"
            )
            audio = self._audio(graph, timeline, effects, checkpoint)
            if timeline.mix_preset == "broadcast":
                graph.filter(f"[{audio}]loudnorm=I=-16:TP=-2.5:LRA=11,aresample=48000,"
                             f"apad,atrim=end_sample={round(timeline.duration*48000)},asetpts=PTS-STARTPTS[finalmix]")
                audio = "finalmix"
            script = graph.write()
            command = [
                "ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "warning",
                "-filter_complex_threads", "2", "-progress", "pipe:1", *graph.inputs,
                "-filter_complex_script", script, "-map", "[vout]", "-map", f"[{audio}]",
                "-c:v", "h264_videotoolbox", "-allow_sw", "0", "-b:v", "8M", "-realtime", "0",
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                # VT B-frame reordering on FFmpeg 4.4 can produce duplicate DTS and a short tail.
                "-bf", "0", "-r", str(FPS), "-g", "60", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                *VT_CLOCK, "-movflags", "+faststart", "output.mp4",
            ]
            self._run(command, directory, timeline.duration, progress, checkpoint)
            checkpoint()
            source = directory / "output.mp4"
            clock, sound, streams = {}, {}, []
            try:
                streams = _probe(source.name, directory)["streams"]
                video_info = next(stream for stream in streams if stream["codec_type"] == "video")
                audio_info = next(stream for stream in streams if stream["codec_type"] == "audio")
                video_duration = float(video_info["duration"])
                audio_duration = float(audio_info["duration"])
                encoded_frames = int(video_info["nb_frames"])
                delta = abs(video_duration - audio_duration)
                clock = inspect_clock(source, total_frames)
                verify_clock(clock)
                sound = inspect_audio(source, round(timeline.duration*48000))
                verify_audio(sound)
                if (abs(float(audio_info.get("start_time", 0))) > 1 / FPS or delta > 1 / FPS
                        or abs(audio_duration - timeline.duration) > 1 / FPS
                        or abs(video_duration - timeline.duration) > 1 / FPS):
                    raise RuntimeError("成片音轨或视频时长与时间线相差超过一帧")
                if (video_info["width"], video_info["height"]) != (WIDTH, HEIGHT):
                    raise RuntimeError("成片分辨率校验失败")
                if encoded_frames != total_frames:
                    raise RuntimeError(f"成片帧数校验失败：得到 {encoded_frames}，预期 {total_frames}")
            except (ValueError, IndexError, KeyError, TypeError, StopIteration, ZeroDivisionError, RuntimeError,
                    subprocess.TimeoutExpired) as error:
                from uuid import uuid4
                log = managed_directory(self.db.data_dir, "diagnostics", create=True) / f"{uuid4().hex}.json"
                report = dict(clock=clock, audio=sound, streams=streams, error=str(error))
                with atomic_writer(log) as record:
                    record.write(json.dumps(report).encode())
                raise RuntimeError(f"{error}，诊断 {log.name}") from error
            checkpoint()
            with self.db.connect() as conn:
                validate_consent(conn, timeline, publication=self.publication)
            require_online(self.library, timeline)
            self._destination(destination, project_id=owner)
            if staging is not None:
                with source.open("rb") as stream:
                    save_upload(stream, staging)
            elif owner is None:
                with source.open("rb") as stream:
                    save_upload(stream, destination)
            else:
                _publish(source, destination)
        progress({"stage": "finished", "progress": 1.0})
        return {
            "path": str(destination), "encoder": "h264_videotoolbox",
            "video_duration": video_duration, "audio_duration": audio_duration,
            "duration_delta": delta, "width": WIDTH, "height": HEIGHT,
            "frames": encoded_frames, "fps": FPS, "video_clock": clock, "audio_clock": sound,
            "xfade_count": sum(bool(segment.fade_frames) for segment in segments),
            "fallback_cuts": sum(bool(segment.fallback) for segment in segments),
            "transitions": transitions,
            "downgrade_report": [
                {"clip_id": key, "operation": action, "color_transfer": clip.get("color_transfer", "")}
                for key, clip in {seg.cut.clip_id: seg.clip for seg in segments if seg.cut}.items()
                for flag, action in (("is_hdr", "HDR_TO_SDR_BT709"), ("is_vfr", "VFR_TO_CFR_30"))
                if clip.get(flag)
            ],
        }

    def proxy(self, clip_id: str, window: int | None = None) -> Path:
        clip = media_record(self.library, clip_id)
        still = clip["media_type"] == "image"
        version = f"{clip['size']:x}-{clip['mtime_ns']:x}"
        if clip.get("content_hash"):
            version += "-" + clip["content_hash"]
            try:
                online_source(self.library, clip)
            except OfflineMedia:
                pass
        if window is not None and not still:
            version += f"-window-{window}"
        cache = managed_directory(self.db.data_dir, "proxies", create=True)
        destination = cache / f"{clip_id}-{version}{'.jpg' if still else '.mp4'}"
        if destination.parent != cache:
            raise ValueError("代理缓存目录不在工作台数据目录内")
        with cache_guard(destination) as hit:
            if not hit:
                self._make_proxy(clip, destination, window)
        return destination

    def _make_proxy(self, clip: dict, destination: Path, window: int | None) -> None:
        still = clip["media_type"] == "image"
        source = online_source(self.library, clip, normalized=still)
        with TemporaryDirectory(prefix="studio-proxy-", dir=WORK_ROOT) as temporary:
            directory = Path(temporary)
            if still:
                local = directory / "preview.jpg"
                with Image.open(source) as original:
                    image = ImageOps.exif_transpose(original).convert("RGB")
                    bounds = (960, 540) if image.width >= image.height else (540, 960)
                    image.thumbnail(bounds, Image.Resampling.LANCZOS)
                    image.save(local, quality=86, optimize=True)
            else:
                video = _video_metadata(source)
                width, height = (960, 540) if video["width"] >= video["height"] else (540, 960)
                start = float(clip["in_sec"]) if window is None else window * 6
                end = min(float(clip["out_sec"]) if window is None else start + 6, video["duration"])
                if end <= start:
                    raise ValueError("素材已改变，镜头窗口超出视频时长")
                local = directory / "preview.mp4"
                graph = _Graph(directory)
                graph.input(
                    source, "-ss", _seconds(start + video["video_delay"]), "-t", _seconds(end - start), "-threads", "2",
                )
                _media_command(
                    "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", *graph.inputs,
                    "-map", f"0:{video['stream_index']}", "-an", "-vf",
                    _sdr_filter(video, directory) + f"fps=30,scale='min(iw,{width})':'min(ih,{height})':force_original_aspect_ratio=decrease:"
                    "force_divisible_by=2,setsar=1,format=yuv420p",
                    "-c:v", "h264_videotoolbox", "-allow_sw", "0", "-b:v", "1300k",
                    "-bf", "0", "-r", str(FPS), "-realtime", "1", "-movflags", "+faststart", local.name, cwd=directory,
                )
            _publish(local, destination)
