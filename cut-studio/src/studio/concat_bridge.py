"""Editable handoff to the shipped Concat app and Final Cut XML 1.10."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
import hashlib
from fractions import Fraction
from functools import cache
import json
import math
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import tempfile
from threading import Thread
import time
from typing import Any, Literal
from xml.etree import ElementTree as XML

from PIL import Image, ImageOps

from .concat_install import InstallError, command, describe_concat, install_concat
from .consent import validate_consent
from .db import Database
from .dialogue import OfflineMedia, require_online
from .indexer import AssetLibrary, IMAGE_EXTENSIONS
from .motion_gfx import widget_png
from .processes import stop_process, tool_environment
from .renderer import FPS, HEIGHT, WIDTH, dialogue_file, timed_widgets, _subtitle_file
from .timeline import MotionWidget, TimelineSpec, bgm_path, project_directory, visual_segments


MCP_PROTOCOL = "2025-06-18"
RPC_TIMEOUT = 30
_PRECISION = 0.002

__all__ = ["ConcatBridge", "describe_concat", "install_concat"]


@dataclass(frozen=True)
class Media:
    path: Path
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: Fraction | None = None
    channels: int = 0
    sample_rate: int = 0


@dataclass(frozen=True)
class Placement:
    media: Media
    name: str
    start: float
    duration: float
    lane: int
    kind: Literal["visual", "widget", "speech", "music"]
    source_in: float = 0.0
    gain: float = 1.0
    framing: str = "fit"
    widget: MotionWidget | None = None


def _stream_number(value: str | float | None) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else 0.0
    except (TypeError, ValueError):
        return 0.0


def _media(path: Path) -> Media:
    path = path.resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"工程素材不是普通文件：{path.name}")
    if path.suffix.casefold() in IMAGE_EXTENSIONS:
        with Image.open(path) as image:
            width, height = ImageOps.exif_transpose(image).size
        return Media(path, width=width, height=height)
    probe = json.loads(command(
        "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-show_streams", "-show_format", "-of", "json", path,
    ))
    streams = probe.get("streams", [])
    video = next((stream for stream in streams if stream.get("codec_type") == "video"
                  and not stream.get("disposition", {}).get("attached_pic")), {})
    audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), {})
    width, height = int(video.get("width", 0)), int(video.get("height", 0))
    angle = next((entry["rotation"] for entry in video.get("side_data_list", []) if "rotation" in entry), 0)
    if abs(float(angle)) % 180 == 90:
        width, height = height, width
    fps = None
    for rate in (video.get("avg_frame_rate"), video.get("r_frame_rate")):
        if rate:
            try:
                ratio = Fraction(rate)
                if ratio > 0:
                    fps = ratio
                    break
            except (ValueError, ZeroDivisionError):
                continue
    stream_durations = [_stream_number(entry.get("duration")) for entry in (video, audio)]
    duration = _stream_number(probe.get("format", {}).get("duration")) or max(stream_durations)
    return Media(path, duration, width, height, fps, int(audio.get("channels", 0)), int(audio.get("sample_rate", 0)))


def _fit_scale(piece: Placement) -> float:
    w, h = piece.media.width, piece.media.height
    if piece.widget:
        fitted_width = min(WIDTH, HEIGHT * w / h)
        return min(piece.widget.scale * WIDTH, HEIGHT * 0.94 * w / h) / fitted_width
    if piece.framing == "fill" and w and h:
        return max(WIDTH / w, HEIGHT / h) / min(WIDTH / w, HEIGHT / h)
    return 1.0


class _ConcatSession:
    def __init__(self, process: subprocess.Popen, selector: selectors.BaseSelector):
        self.process = process
        self.selector = selector
        self.buffer = bytearray()
        self.request_id = 0

    def request(self, method: str, params: dict | None = None, *, notification: bool = False) -> Any:
        self.request_id += 1
        request = {"jsonrpc": "2.0", "method": method}
        if not notification:
            request["id"] = self.request_id
        if params is not None:
            request["params"] = params
        wire = (json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            self.process.stdin.write(wire)
            self.process.stdin.flush()
        except OSError as exc:
            raise RuntimeError(f"Concat 已关闭 JSON-RPC 写入端（{method}）") from exc
        if notification:
            return None
        deadline = time.monotonic() + RPC_TIMEOUT
        while time.monotonic() < deadline:
            if (separator := self.buffer.find(b"\n")) >= 0:
                message = json.loads(self.buffer[:separator])
                del self.buffer[:separator + 1]
                if message.get("id") != self.request_id:
                    continue
                if message.get("error"):
                    raise RuntimeError(f"Concat {method} 返回错误：{message['error']}")
                return message["result"]
            if self.selector.select(max(0, deadline - time.monotonic())):
                chunk = os.read(self.process.stdout.fileno(), 65536)
                if not chunk:
                    raise RuntimeError(f"Concat 在 {method} 返回前关闭了 JSON-RPC 输出")
                self.buffer.extend(chunk)
        raise TimeoutError(f"Concat {method} 响应超时")

    def call(self, tool: str, **arguments) -> dict[str, Any]:
        reply = self.request("tools/call", {"name": tool, "arguments": arguments})
        if reply.get("isError"):
            raise RuntimeError(f"Concat {tool} 失败：{reply.get('content', [])}")
        if "structuredContent" in reply:
            return reply["structuredContent"]
        return json.loads(reply["content"][0]["text"])


def _child_environment(directory: Path, db: Database | None = None) -> dict[str, str]:
    env = tool_environment()
    roots = [str(directory.resolve())]
    # All inputs are frozen into this single delivery. A child must not
    # inherit access to sibling projects, source mounts or the working store.
    env.pop("STUDIO_DATA_DIR", None)
    if any(os.pathsep in root or not Path(root).is_absolute() for root in roots):
        raise ValueError("Concat 素材根目录须为不含路径分隔符的绝对路径")
    env["CONCAT_MCP_ROOTS"] = os.pathsep.join(dict.fromkeys(roots))
    return env


@contextmanager
def _headless(executable: Path, directory: Path, db: Database) -> Iterator[_ConcatSession]:
    with tempfile.TemporaryFile(dir=directory) as errors, selectors.DefaultSelector() as selector:
        with subprocess.Popen(
            [str(executable), "--mcp", "headless"], env=_child_environment(directory, db),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
        ) as process:
            selector.register(process.stdout, selectors.EVENT_READ)
            session = _ConcatSession(process, selector)
            try:
                session.request("initialize", {
                    "protocolVersion": MCP_PROTOCOL, "capabilities": {},
                    "clientInfo": {"name": "yunyu-cut-studio", "version": "2.0.0"},
                })
                session.request("notifications/initialized", notification=True)
                yield session
            except (OSError, RuntimeError, ValueError) as exc:
                errors.seek(0, os.SEEK_END)
                errors.seek(max(0, errors.tell() - 3000))
                details = errors.read().decode("utf-8", "replace").strip()
                if details:
                    raise RuntimeError(f"{exc}\n{details}") from exc
                raise
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def _xml_time(value: float | Fraction) -> str:
    ratio = Fraction(str(value)).limit_denominator(1_000_000)
    return f"{ratio.numerator}s" if ratio.denominator == 1 else f"{ratio.numerator}/{ratio.denominator}s"


def _frame_time(value: float) -> Fraction:
    return Fraction(round(value * FPS), FPS)


def _xml_text(value: str) -> str:
    return re.sub(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "\ufffd", value)


def _xml_format(resources: XML.Element, identifier: str, width: int, height: int, fps: Fraction | None) -> None:
    attributes = {"id": identifier, "width": str(width), "height": str(height), "colorSpace": "1-1-1 (Rec. 709)"}
    if fps:
        attributes["frameDuration"] = _xml_time(1 / fps)
    XML.SubElement(resources, "format", attributes)


def _xml_asset(resources: XML.Element, media: Media, asset_id: str, format_id: str | None) -> None:
    attrs = {"id": asset_id, "name": _xml_text(media.path.name), "start": "0s"}
    if media.duration:
        attrs["duration"] = _xml_time(media.duration)
    if format_id:
        attrs.update({"hasVideo": "1", "videoSources": "1", "format": format_id})
    if media.channels:
        attrs.update({"hasAudio": "1", "audioSources": "1", "audioChannels": str(media.channels),
                      "audioRate": str(media.sample_rate)})
    asset = XML.SubElement(resources, "asset", attrs)
    XML.SubElement(asset, "media-rep", {"kind": "original-media", "src": media.path.as_uri()})


def _xml_connected(anchor: XML.Element, piece: Placement, asset: str, offset: Fraction) -> None:
    duration = piece.duration
    if piece.kind in {"widget", "visual"}:
        duration = _frame_time(piece.start + piece.duration) - _frame_time(piece.start)
        if duration <= 0:
            return
    props = {"ref": asset, "name": _xml_text(piece.name), "lane": str(piece.lane), "offset": _xml_time(offset),
             "start": _xml_time(piece.source_in), "duration": _xml_time(duration)}
    if piece.kind in {"speech", "music"}:
        props["role"] = "dialogue" if piece.kind == "speech" else "music"
        elem = XML.SubElement(anchor, "audio", props)
        if piece.gain != 1.0:
            db = 20 * math.log10(piece.gain) if piece.gain else -96.0
            XML.SubElement(elem, "adjust-volume", {"amount": f"{db:.3f}dB"})
    else:
        if piece.kind == "visual":
            props["srcEnable"] = "video"
        elem = XML.SubElement(anchor, "asset-clip", props)
        if piece.kind == "visual":
            XML.SubElement(elem, "adjust-conform", {"type": piece.framing})
        widget = piece.widget
        if widget:
            scale = _fit_scale(piece)
            x = (widget.x_percent - 50) * WIDTH / HEIGHT
            y = 50 - widget.y_percent
            XML.SubElement(elem, "adjust-transform", {
                "position": f"{x:.6f} {y:.6f}", "scale": f"{scale:.6f} {scale:.6f}",
            })


def _fcpxml(timeline: TimelineSpec, pieces: list[Placement]) -> XML.Element:
    root = XML.Element("fcpxml", {"version": "1.10"})
    resources = XML.SubElement(root, "resources")
    _xml_format(resources, "r1", WIDTH, HEIGHT, Fraction(FPS))
    formats = {(WIDTH, HEIGHT, Fraction(FPS)): "r1"}
    assets = {}
    for media in dict.fromkeys(piece.media for piece in pieces):
        format_id = None
        if media.width and media.height:
            key = media.width, media.height, media.fps
            format_id = formats.get(key)
            if not format_id:
                format_id = f"rFormat{len(formats) + 1}"
                _xml_format(resources, format_id, *key)
                formats[key] = format_id
        asset_id = f"rAsset{len(assets) + 1}"
        assets[media] = asset_id
        _xml_asset(resources, media, asset_id, format_id)

    event = XML.SubElement(root, "event", {"name": "云屿剪辑台"})
    project = XML.SubElement(event, "project", {"name": _xml_text(timeline.title)})
    length = (Fraction(timeline.total_frames, FPS) if timeline.is_talking_head else
              Fraction(max(1, math.ceil(timeline.duration * FPS - 1e-6)), FPS))
    sequence = XML.SubElement(project, "sequence", {
        "format": "r1", "duration": _xml_time(length), "tcStart": "0s", "tcFormat": "NDF",
        "audioLayout": "stereo", "audioRate": "48k",
    })
    spine = XML.SubElement(sequence, "spine")
    anchors: list[tuple[Fraction, Fraction, XML.Element]] = []
    cursor = Fraction(0)

    def gap(end: Fraction) -> None:
        element = XML.SubElement(spine, "gap", {"offset": _xml_time(cursor), "start": "0s", "duration": _xml_time(end - cursor)})
        anchors.append((cursor, Fraction(0), element))

    for piece in (piece for piece in pieces if piece.kind == "visual" and piece.lane == 0):
        start = _frame_time(piece.start)
        end = _frame_time(piece.start + piece.duration)
        if end <= start:
            continue
        if start > cursor:
            gap(start)
        source_in = Fraction(str(piece.source_in)).limit_denominator(1_000_000)
        if piece.media.fps:
            source_in = Fraction(round(source_in * piece.media.fps)) / piece.media.fps
        clip = XML.SubElement(spine, "asset-clip", {
            "ref": assets[piece.media], "name": _xml_text(piece.name), "offset": _xml_time(start), "start": _xml_time(source_in),
            "duration": _xml_time(end - start), "srcEnable": "video" if piece.gain == 0 else "all",
        })
        if timeline.is_talking_head:
            clip.set("lane", "0")
        XML.SubElement(clip, "adjust-conform", {"type": piece.framing})
        anchors.append((start, source_in, clip))
        cursor = end
    if cursor < length:
        gap(length)
    for piece in (piece for piece in pieces if piece.lane != 0):
        absolute = Fraction(str(piece.start)).limit_denominator(1_000_000)
        if piece.kind in {"widget", "visual"}:
            absolute = _frame_time(piece.start)
        anchor_start, anchor_source, element = next(
            (anchor for anchor in reversed(anchors) if anchor[0] <= absolute), anchors[0],
        )
        _xml_connected(element, piece, assets[piece.media], anchor_source + absolute - anchor_start)
    return root


class ConcatBridge:
    """Make separate editable exports so reopening Studio never overwrites a user's edits."""

    def __init__(self, db: Database, library: AssetLibrary, *, publication: bool = False):
        self.publication = publication
        self.db = db
        self.library = library

    @contextmanager
    def _export_directory(self, timeline: TimelineSpec, prefix: str) -> Iterator[Path]:
        with self.db.connect() as conn:
            validate_consent(conn, timeline, full_files=True, publication=self.publication)
        require_online(self.library, timeline)
        parent = project_directory(self.db.data_dir, timeline.project_id) / "handoff"
        if parent.is_symlink() or parent.resolve() != parent:
            raise ValueError("交接目录不能是链接")
        parent.mkdir(parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
        try:
            yield directory
            # Publish the manifest last. Only completed deliveries have this marker.
            pending = directory / ".manifest"
            manifest = directory / "manifest.json"
            require_online(self.library, timeline)
            sources = {entry["path"] for entry in json.loads(pending.read_text())["assets"] if entry["external"]}
            if any(not Path(source).is_file() for source in sources):
                raise OfflineMedia("交接原片已离线，请恢复挂载后重试")
            with self.db.connect(write=True) as conn:
                row = conn.execute("SELECT json_extract(timeline_json,'$.revision') FROM projects WHERE id=?",
                                   (timeline.project_id,)).fetchone()
                if row and (row[0] or 0) != timeline.revision:
                    from .db import Conflict
                    raise Conflict("导出期间工程已更新，请重新交接")
                validate_consent(conn, timeline, full_files=True, publication=self.publication)
                for source in sources:
                    conn.execute("INSERT INTO delivery_sources VALUES (?,?,?)",
                                 (str(manifest), source, f"{timeline.title}（交接 {directory.name}）"))
                pending.replace(manifest)
        except BaseException as error:
            shutil.rmtree(directory)
            if isinstance(error, (OSError, InstallError, subprocess.TimeoutExpired)):
                # A mount can disappear during probing or copying after the initial check.
                require_online(self.library, timeline)
            raise

    def _placements(self, timeline: TimelineSpec, directory: Path) -> list[Placement]:
        entries = []
        probe = cache(_media)

        if timeline.is_talking_head:
            for segment in timeline.render_segments:
                asset = probe(self.library.source_path(segment.clip_id, normalized=True))
                lane = 0 if segment.track == "aroll" else 1
                entries.append(Placement(
                    asset, f"{segment.track} · {asset.path.name}", segment.out_start_f / FPS,
                    segment.duration, lane, "visual", segment.src_in if asset.fps else 0.0,
                    gain=0.0, framing="fill" if segment.framing == "smart_crop" else "fit",
                ))
            voice = probe(dialogue_file(self.library, self.db.data_dir, timeline))
            entries.append(Placement(voice, "口播对白", 0, voice.duration, -1, "speech"))
        for segment in (() if timeline.is_talking_head else visual_segments(timeline)):
            cut = segment.cut
            if cut is None:
                continue
            asset = probe(self.library.source_path(cut.clip_id, normalized=True))
            if not asset.width or not asset.height:
                raise ValueError(f"视觉素材没有画面：{asset.path.name}")
            duration = segment.duration
            source_in = cut.source_in if asset.fps else 0.0
            if asset.fps:
                duration = min(duration, max(0.0, asset.duration - source_in))
            if duration <= 0:
                raise ValueError(f"镜头入点已超过素材时长：{asset.path.name}")
            entries.append(Placement(
                asset, asset.path.name, segment.start, duration, 0, "visual", source_in,
                gain=0.0, framing="fill" if cut.framing == "smart_crop" else "fit",
            ))

        widget_lanes: list[float] = []
        widgets = []
        for beat in timeline.beats:
            if beat.audio_duration and not timeline.is_talking_head:
                asset = probe(dialogue_file(self.library, self.db.data_dir, timeline, beat))
                if not asset.channels or not asset.duration:
                    raise ValueError(f"口播切片没有可编辑音轨：{asset.path.name}")
                entries.append(Placement(asset, beat.text, beat.start_sec, min(beat.audio_duration, asset.duration), -1, "speech"))
        for widget, span in timed_widgets(timeline):
            if span is not None:
                widgets.append((*span, widget))
        for start, duration, widget in sorted(widgets, key=lambda entry: entry[0]):
            lane = next((index for index, available in enumerate(widget_lanes) if available <= start + 1e-6), len(widget_lanes))
            if lane == len(widget_lanes):
                widget_lanes.append(start + duration)
            else:
                widget_lanes[lane] = start + duration
            path = widget_png(widget, self.library, directory / f"widget-{widget.widget_id}.png")
            asset = probe(path)
            entries.append(Placement(asset, widget.primary_text or widget.kind, start, duration, lane + (2 if timeline.is_talking_head else 1), "widget", widget=widget))

        if timeline.bgm_file and timeline.duration:
            asset = probe(bgm_path(self.db.data_dir, timeline.bgm_file))
            if not asset.channels or not asset.duration:
                raise ValueError(f"BGM 没有可编辑音轨：{asset.path.name}")
            for turn in range(math.ceil(timeline.duration / asset.duration)):
                start = turn * asset.duration
                duration = timeline.duration - start
                if duration > 1e-6:
                    entries.append(Placement(asset, asset.path.name, start, min(duration, asset.duration), -2, "music",
                                             gain=timeline.bgm_volume))
        assets = directory / "Resources"
        assets.mkdir()
        frozen = {}
        records = []
        result = []
        for piece in entries:
            original = piece.media.path
            if original not in frozen:
                target = original
                if original.parent != directory:
                    target = assets / f"{len(records):04d}{original.suffix}"
                    shutil.copyfile(original, target)
                info = target.stat()
                record = {"original": original.name, "path": str(target), "external": False,
                          "bytes": info.st_size, "mtime_ns": info.st_mtime_ns}
                with target.open("rb") as stream:
                    record["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
                if target != original:
                    with original.open("rb") as stream:
                        if record["sha256"] != hashlib.file_digest(stream, "sha256").hexdigest():
                            raise OfflineMedia("复制期间素材已变化，未生成交接")
                records.append(record)
                frozen[original] = replace(piece.media, path=target)
            result.append(replace(piece, media=frozen[original]))
        _subtitle_file(timeline, directory / "subtitles.ass")
        (directory / "widgets.json").write_text(json.dumps([
            dict(widget=widget.model_dump(), start_f=round(start*FPS), end_f=round((start+duration)*FPS))
            for start, duration, widget in widgets
        ], ensure_ascii=False, indent=2), encoding="utf-8")
        for name in ("subtitles.ass", "widgets.json"):
            path = directory / name
            records.append(dict(path=str(path), original=name, external=False, bytes=path.stat().st_size,
                                mtime_ns=path.stat().st_mtime_ns, sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        manifest = {"project_id": timeline.project_id, "revision": timeline.revision,
                    "assets": records, "tracks": [
                        {"path": str(p.media.path), "kind": p.kind, "start": p.start, "duration": p.duration,
                         "source_in": p.source_in, "lane": p.lane, "gain": p.gain} for p in result]}
        (directory / ".manifest").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
        return result

    @staticmethod
    def check_delivery(manifest: Path) -> list[dict]:
        problems = []
        for item in json.loads(manifest.read_text())["assets"]:
            path = Path(item["path"])
            try:
                stat = path.stat()
                changed = stat.st_size != item["bytes"] or stat.st_mtime_ns != item["mtime_ns"]
                if not item["external"]:
                    with path.open("rb") as stream:
                        changed = hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]
                if changed:
                    problems.append({**item, "status": "changed"})
            except OSError:
                problems.append({**item, "status": "offline"})
        return problems

    @staticmethod
    def _make_native_clip(session: _ConcatSession, path: str, stage_track: str, target: str, source_id: str, piece: Placement) -> str:
        result = session.call("clip_add", path=path, mediaId=source_id, trackId=stage_track, start=0.0)
        clip_id = result["createdId"]
        if piece.source_in:
            result = session.call("clip_trim", path=path, clipId=clip_id, edge="start", delta=piece.source_in)
        actual = next(clip for clip in result["timeline"]["clips"] if clip["id"] == clip_id)
        delta = piece.duration - actual["duration"]
        if abs(delta) > 1e-6:
            session.call("clip_trim", path=path, clipId=clip_id, edge="end", delta=delta)
        session.call("edit_apply", path=path, command={
            "op": "moveClips", "moves": [{"clipId": clip_id, "trackId": target, "start": piece.start}],
        })
        patch = {"name": piece.name}
        if piece.kind == "visual":
            patch["muted"] = piece.gain == 0
            if piece.framing == "fit":
                patch["background"] = {"kind": "blur", "amount": 0.4}
        elif piece.kind == "music":
            patch["volume"] = piece.gain
        session.call("clip_update", path=path, clipId=clip_id, patch=patch)
        if piece.widget:
            widget = piece.widget
            session.call("clip_transform", path=path, clipId=clip_id, scale=_fit_scale(piece),
                         offsetX=widget.x_percent / 100 - 0.5, offsetY=widget.y_percent / 100 - 0.5)
        elif piece.kind == "visual" and piece.framing == "fill":
            scale = _fit_scale(piece)
            if abs(scale - 1.0) > 1e-6:
                session.call("clip_transform", path=path, clipId=clip_id, scale=scale)
        return clip_id

    def prepare(self, timeline: TimelineSpec) -> dict[str, Any]:
        with self._export_directory(timeline, "concat-") as directory:
            status = describe_concat()
            if not status["installed"]:
                raise FileNotFoundError("请先安装 Concat.app")
            executable = Path(status["app_path"]) / "Contents/MacOS/concat"
            pieces = self._placements(timeline, directory)
            # The folder name is passed to Concat as a single project component.
            name = re.sub(r"[\\/\x00-\x1f]", "_", _xml_text(timeline.title)).strip(" .")[:48] or "云屿剪辑台"
            if name.casefold() in {"resources", "manifest.json", "launch.log", "widgets.json", "subtitles.ass"}:
                name += "-工程"
            stage = directory / ".building"
            stage.mkdir()
            project = directory / name
            path = str(stage / name)
            with _headless(executable, directory, self.db) as session:
                session.call("project_create", location=str(stage), name=name,
                             video={"width": WIDTH, "height": HEIGHT, "rateNum": FPS, "rateDen": 1})
                initial = session.call("timeline_read", path=path)
                track_ids = [track["id"] for track in initial["timeline"]["tracks"]]
                lanes = sorted({piece.lane for piece in pieces}, reverse=True)
                while len(track_ids) < len(lanes):
                    track_ids.insert(0, session.call("track_add", path=path)["createdId"])
                tracks = dict(zip(lanes, track_ids))
                stage_track = session.call("track_add", path=path)["createdId"]
                media_ids = {}
                clips = {}
                for piece in sorted(pieces, key=lambda clip: clip.start):
                    if piece.media.path not in media_ids:
                        imported = session.call("media_import", path=path, file=str(piece.media.path))
                        media_ids[piece.media.path] = imported["createdId"]
                    target = tracks[piece.lane]
                    clip_id = self._make_native_clip(session, path, stage_track, target, media_ids[piece.media.path], piece)
                    clips[clip_id] = (piece, target)
                session.call("edit_apply", path=path, command={"op": "removeTrack", "trackId": stage_track})
                session.call("project_save", path=path)
                session.call("project_close", path=path)
                Path(path).rename(project)
                stage.rmdir()
                path = str(project)
                session.call("project_open", path=path)
                actual = session.call("timeline_read", path=path)
                self._verify_edit(actual, clips)
                session.call("project_close", path=path)
            if not (project / "project.concat").is_file() or (project / "concat.lock").exists():
                raise RuntimeError("Concat 工程文件保存或关闭失败")
            return {"project_path": path, "app_path": status["app_path"], "concat_version": status["version"],
                    "clip_count": len(clips), "track_count": len(tracks), "duration": actual["timeline"]["duration"]}

    @staticmethod
    def _verify_edit(actual: dict, expected: dict[str, tuple[Placement, str]]) -> None:
        if (actual["project"]["width"], actual["project"]["height"], actual["project"]["fps"]) != (WIDTH, HEIGHT, FPS):
            raise RuntimeError("Concat 工程重新打开后输出尺寸或帧率不一致")
        observed = {clip["id"]: clip for clip in actual["timeline"]["clips"]}
        if set(observed) != set(expected):
            raise RuntimeError("Concat 工程重新打开后镜头数量不一致")
        for clip_id, (piece, track) in expected.items():
            clip = observed[clip_id]
            if piece.kind == "visual" and not clip.get("muted"):
                raise RuntimeError(f"Concat 画面原声未静音：{piece.name}")
            if piece.kind in ("music", "speech") and (clip.get("muted") or
                    abs(clip.get("volume", 1.0) - piece.gain) >= _PRECISION):
                raise RuntimeError(f"Concat 对白或配乐增益不一致：{piece.name}")
            checks = (("start", piece.start), ("duration", piece.duration), ("sourceStart", piece.source_in))
            if clip["track"] != track or any(abs(clip[key] - value) >= _PRECISION for key, value in checks):
                raise RuntimeError(f"Concat 镜头 {piece.name} 位置或时长不一致：{clip}")

    def open(self, timeline: TimelineSpec) -> dict[str, Any]:
        prepared = self.prepare(timeline)
        path = Path(prepared["project_path"])
        executable = Path(prepared["app_path"]) / "Contents/MacOS/concat"
        log = path.parent / "launch.log"
        with log.open("wb") as output:
            process = subprocess.Popen(
                [str(executable), "--project", str(path)], env=_child_environment(path.parent, self.db),
                stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True,
            )
        deadline = time.monotonic() + 15
        while process.poll() is None and time.monotonic() < deadline:
            if (path / "concat.lock").is_file():
                Thread(target=process.wait, daemon=True).start()
                return {**prepared, "opened": True, "pid": process.pid}
            time.sleep(0.05)
        stop_process(process)
        raise RuntimeError(f"Concat 未打开工程：{log.read_text(errors='replace')[-2000:]}")

    def export_fcpxml(self, timeline: TimelineSpec) -> Path:
        with self._export_directory(timeline, "fcpxml-") as directory:
            root = _fcpxml(timeline, self._placements(timeline, directory))
            XML.indent(root, space="  ")
            path = directory / "export.fcpxml"
            pending = directory / ".export"
            with pending.open("wb") as output:
                output.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n')
                XML.ElementTree(root).write(output, encoding="utf-8", xml_declaration=False)
                output.write(b"\n")
            pending.replace(path)
            return path
