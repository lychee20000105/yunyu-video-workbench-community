"""Build Jianying (CapCut China) draft folders without third-party libraries.

The JSON contract follows the public pyJianYingDraft draft format, which is
known to open in Jianying 5.9 and 10.8+.  We generate our own JSON so the
server does not need Jianying, pymediainfo or a Windows desktop session.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from .subtitles import SubtitlePlan
from .video import IMAGE_EXTS, video_duration


STYLE_THEMES: dict[str, dict] = {
    "classic": {"label": "经典白黄", "01": "#FFFFFF", "02": "#FFE14D", "03": "#4DD4FF"},
    "blackgold": {"label": "黑金高级", "01": "#FFFFFF", "02": "#FFD27A", "03": "#FFB300"},
    "warm": {"label": "暖橙生活", "01": "#FFF7E8", "02": "#FF9F68", "03": "#FFD166"},
    "cyan": {"label": "清透青蓝", "01": "#EAFBFF", "02": "#55E6C1", "03": "#4DD4FF"},
    "pink": {"label": "柔粉人像", "01": "#FFF5FA", "02": "#FF8FB1", "03": "#FFC2D6"},
    "green": {"label": "自然森系", "01": "#F4FFF8", "02": "#A8E6A3", "03": "#62D2A2"},
    "red": {"label": "红白冲击", "01": "#FFFFFF", "02": "#FFE08A", "03": "#FF6B6B"},
    "mono": {"label": "黑白极简", "01": "#FFFFFF", "02": "#E0E0E0", "03": "#BDBDBD"},
}
STYLE_COLORS = {key: STYLE_THEMES["classic"][key] for key in ("01", "02", "03")}
STYLE_SCALE = {"01": 1.0, "02": 1.08, "03": 1.12}
LAYOUT_PRESETS: dict[str, dict] = {
    "full": {"label": "字幕全屏", "subtitle_y": -0.72, "font_scale": 1.0, "title_slots": 2, "title_y": 0.78},
    "lower": {"label": "底部两行", "subtitle_y": -0.62, "font_scale": 0.94, "title_slots": 2, "title_y": 0.82},
    "news": {"label": "新闻标题", "subtitle_y": -0.68, "font_scale": 1.0, "title_slots": 1, "title_y": 0.86},
    "cover": {"label": "封面大字", "subtitle_y": 0.0, "font_scale": 1.15, "title_slots": 3, "title_y": 0.15},
    "pip": {"label": "人物小窗", "subtitle_y": -0.68, "font_scale": 1.0, "title_slots": 2, "title_y": 0.78},
}
STYLE_BORDER = {"01": 0.075, "02": 0.085, "03": 0.09}


def _uid() -> str:
    return uuid4().hex


def _us(seconds: float) -> int:
    return max(0, int(round(float(seconds or 0) * 1_000_000)))


def _hex_to_rgb(value: str) -> list[float]:
    text = str(value or "#FFFFFF").strip().lstrip("#")
    if len(text) != 6:
        text = "FFFFFF"
    try:
        return [int(text[index:index + 2], 16) / 255.0 for index in (0, 2, 4)]
    except ValueError:
        return [1.0, 1.0, 1.0]


def _clip(y: float = -0.72, scale: float = 1.0, x: float = 0.0, alpha: float = 1.0) -> dict:
    return {
        "alpha": max(0.0, min(1.0, float(alpha))),
        "flip": {"horizontal": False, "vertical": False},
        "rotation": 0.0,
        "scale": {"x": scale, "y": scale},
        "transform": {"x": float(x), "y": float(y)},
    }


def _base_segment(material_id: str, start: float, duration: float, render_index: int = 0) -> dict:
    return {
        "enable_adjust": True,
        "enable_color_correct_adjust": False,
        "enable_color_curves": True,
        "enable_color_match_adjust": False,
        "enable_color_wheels": True,
        "enable_lut": True,
        "enable_smart_color_adjust": False,
        "last_nonzero_volume": 1.0,
        "reverse": False,
        "track_attribute": 0,
        "track_render_index": 0,
        "visible": True,
        "id": _uid(),
        "material_id": material_id,
        "target_timerange": {"start": _us(start), "duration": _us(duration)},
        "common_keyframes": [],
        "keyframe_refs": [],
        "render_index": render_index,
    }


def _speed_material() -> dict:
    return {"curve_speed": None, "id": _uid(), "mode": 0, "speed": 1.0, "type": "speed"}


def _video_material(path: Path, duration: float, width: int, height: int, local_path: str, material_type: str = "video") -> dict:
    return {
        "audio_fade": None,
        "category_id": "",
        "category_name": "local",
        "check_flag": 63487,
        "crop": {
            "upper_left_x": 0.0,
            "upper_left_y": 0.0,
            "upper_right_x": 1.0,
            "upper_right_y": 0.0,
            "lower_left_x": 0.0,
            "lower_left_y": 1.0,
            "lower_right_x": 1.0,
            "lower_right_y": 1.0,
        },
        "crop_ratio": "free",
        "crop_scale": 1.0,
        "duration": _us(max(duration, 0.2)),
        "height": int(height or 1920),
        "id": _uid(),
        "local_material_id": "",
        "material_id": "",
        "material_name": path.name,
        "media_path": "",
        "path": local_path,
        "type": material_type,
        "width": int(width or 1080),
    }


def _audio_material(path: Path, duration: float, local_path: str) -> dict:
    return {
        "app_id": 0,
        "category_id": "",
        "category_name": "local",
        "check_flag": 3,
        "copyright_limit_type": "none",
        "duration": _us(max(duration, 0.2)),
        "effect_id": "",
        "formula_id": "",
        "id": _uid(),
        "local_material_id": "",
        "music_id": "",
        "name": path.name,
        "path": local_path,
        "source_platform": 0,
        "type": "extract_music",
        "wave_points": [],
    }


def _text_material(text: str, style_id: str, font_size_px: int, theme: str = "classic") -> dict:
    style = style_id if style_id in STYLE_COLORS else "01"
    palette = STYLE_THEMES.get(str(theme or "classic"), STYLE_THEMES["classic"])
    size = max(4.0, min(30.0, float(font_size_px or 68) / 6.0 * STYLE_SCALE[style]))
    color = _hex_to_rgb(str(palette.get(style) or STYLE_COLORS[style]))
    content = {
        "styles": [
            {
                "fill": {
                    "alpha": 1.0,
                    "content": {
                        "render_type": "solid",
                        "solid": {"alpha": 1.0, "color": color},
                    },
                },
                "range": [0, len(text)],
                "size": round(size, 3),
                "bold": True,
                "italic": False,
                "underline": False,
                "strokes": [
                    {
                        "content": {
                            "solid": {"alpha": 1.0, "color": [0.0, 0.0, 0.0]}
                        },
                        "width": STYLE_BORDER[style],
                    }
                ],
            }
        ],
        "text": text,
    }
    return {
        "id": _uid(),
        "content": json.dumps(content, ensure_ascii=False, separators=(",", ":")),
        "typesetting": 0,
        "alignment": 1,
        "letter_spacing": 0.0,
        "line_spacing": 0.02,
        "line_feed": 1,
        "line_max_width": 0.86,
        "force_apply_line_max_width": False,
        "check_flag": 7 | 8,
        "type": "subtitle",
        "global_alpha": 1.0,
        "translate_original_text": text,
    }


def _video_segment(
    material_id: str,
    start: float,
    duration: float,
    source_start: float = 0.0,
    *,
    clip: dict | None = None,
    volume: float = 1.0,
) -> tuple[dict, dict]:
    speed = _speed_material()
    segment = _base_segment(material_id, start, duration)
    segment.update(
        {
            "source_timerange": {"start": _us(source_start), "duration": _us(duration)},
            "speed": 1.0,
            "volume": float(volume),
            "extra_material_refs": [speed["id"]],
            "is_tone_modify": False,
            "clip": clip or _clip(),
            "uniform_scale": {"on": True, "value": 1.0},
            "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000},
        }
    )
    return segment, speed


def _audio_segment(material_id: str, start: float, duration: float, volume: float = 1.0, fade: float = 0.15) -> tuple[dict, dict, dict | None]:
    speed = _speed_material()
    fade_material = None
    refs = [speed["id"]]
    if fade > 0 and duration > fade * 3:
        fade_material = {
            "id": _uid(),
            "fade_in_duration": _us(fade),
            "fade_out_duration": _us(fade),
            "fade_type": 0,
            "type": "audio_fade",
        }
        refs.append(fade_material["id"])
    segment = _base_segment(material_id, start, duration)
    segment.update(
        {
            "source_timerange": {"start": 0, "duration": _us(duration)},
            "speed": 1.0,
            "volume": float(volume),
            "extra_material_refs": refs,
            "is_tone_modify": False,
            "clip": None,
            "hdr_settings": None,
        }
    )
    return segment, speed, fade_material


def _text_segment(material_id: str, start: float, duration: float, y: float = -0.72) -> tuple[dict, dict]:
    speed = _speed_material()
    segment = _base_segment(material_id, start, duration)
    segment.update(
        {
            "source_timerange": None,
            "speed": 1.0,
            "volume": 1.0,
            "extra_material_refs": [speed["id"]],
            "is_tone_modify": False,
            "clip": _clip(y=y),
            "uniform_scale": {"on": True, "value": 1.0},
        }
    )
    return segment, speed


def _track(kind: str, segments: list[dict], name: str = "") -> dict:
    return {
        "attribute": 0,
        "flag": 0,
        "id": _uid(),
        "is_default_name": not bool(name),
        "name": name,
        "segments": segments,
        "type": kind,
    }


def _empty_materials() -> dict:
    keys = [
        "ai_translates", "audio_balances", "audio_effects", "audio_fades",
        "audio_track_indexes", "audios", "beats", "canvases", "chromas",
        "color_curves", "digital_humans", "drafts", "effects", "flowers",
        "green_screens", "handwrites", "hsl", "images", "log_color_wheels",
        "loudnesses", "manual_deformations", "masks", "material_animations",
        "material_colors", "multi_language_refs", "placeholders", "plugin_effects",
        "primary_color_wheels", "realtime_denoises", "shapes", "smart_crops",
        "smart_relights", "sound_channel_mappings", "speeds", "stickers",
        "tail_leaders", "text_templates", "texts", "time_marks", "transitions",
        "video_effects", "video_trackings", "videos", "vocal_beautifys",
        "vocal_separations",
    ]
    return {key: [] for key in keys}


def _safe_material_name(source: Path, index: int) -> str:
    stem = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "_", source.stem).strip("_")[:48] or f"clip_{index}"
    return f"{index:02d}_{stem}{source.suffix.lower() or '.mp4'}"


def _plan_video_segments(video_paths: list[Path], total: float, max_clip: float = 5.5) -> list[tuple[Path, float, float, float]]:
    """Return (path, timeline_start, duration, source_start)."""
    usable = [path for path in video_paths if path and Path(path).is_file()]
    if not usable:
        return []
    durations = []
    is_image = [path.suffix.lower() in IMAGE_EXTS for path in usable]
    for index, path in enumerate(usable):
        value = 0.0
        if not is_image[index]:
            try:
                value = float(video_duration(Path(path)) or 0.0)
            except Exception:
                value = 0.0
        durations.append(10_800.0 if is_image[index] else max(value, 0.8))
    cursor = 0.0
    index = 0
    rows: list[tuple[Path, float, float, float]] = []
    guard = 0
    while cursor < total - 0.05 and guard < 500:
        guard += 1
        path = usable[index % len(usable)]
        if path.suffix.lower() in IMAGE_EXTS:
            # A still image is a single photo material spanning the whole draft.
            rows.append((path, 0.0, total, 0.0))
            break
        source_len = durations[index % len(durations)]
        source_start = 0.0
        if index >= len(usable):
            # Reusing a clip: rotate the source start so the same file does not
            # always show the identical first seconds.
            source_start = min(max(0.0, (cursor % max(source_len - 1.0, 1.0))), max(source_len - 0.5, 0.0))
        span = min(max_clip, max(total - cursor, 0.35), max(source_len - source_start, 0.35))
        rows.append((path, cursor, span, source_start))
        cursor += span
        index += 1
    return rows


def build_draft(
    *,
    name: str,
    subtitles: list[dict] | SubtitlePlan,
    audio_path: Path | str | None,
    audio_duration: float,
    video_paths: list[Path | str] | None,
    output_dir: Path,
    width: int = 1080,
    height: int = 1920,
    font_size: int = 68,
    subtitle_y: float = -0.72,
    sound_effects: list[dict] | None = None,
    extra_audio_paths: list[Path | str] | None = None,
    video_clips: list[dict] | None = None,
    theme: str = "classic",
    title_lines: list[str] | None = None,
    title_font_size: int = 84,
    layout: str = "full",
    pip_clips: list[dict] | None = None,
    watermark_text: str = "",
    background_music_path: Path | str | None = None,
    background_music_volume: float = 0.22,
    title_slots: int | None = None,
    packaging_clips: list[dict] | None = None,
) -> dict:
    """Create a complete draft folder and return its manifest."""
    name = str(name or "云屿短视频草稿").strip(" .\t\r\n")[:60] or "云屿短视频草稿"
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    material_dir = output_dir / "materials"
    material_dir.mkdir(parents=True, exist_ok=True)

    if isinstance(subtitles, SubtitlePlan):
        items = [line.to_dict() for line in subtitles.lines]
    else:
        items = [dict(item) for item in (subtitles or [])]
    items = [item for item in items if str(item.get("text") or "").strip()]
    layout_cfg = LAYOUT_PRESETS.get(str(layout or "full"), LAYOUT_PRESETS["full"])
    subtitle_y = float(layout_cfg.get("subtitle_y", subtitle_y))
    font_size = int(round(float(font_size or 68) * float(layout_cfg.get("font_scale", 1.0))))
    if title_slots is not None:
        layout_cfg = {**layout_cfg, "title_slots": int(title_slots)}
    total = float(audio_duration or 0.0)
    if items:
        total = max(total, max(float(item.get("end") or 0.0) for item in items))
    total = max(total, 0.8)

    materials = _empty_materials()
    video_track_segments: list[dict] = []
    video_paths = [Path(path) for path in (video_paths or [])]
    plan_rows: list[tuple[Path, float, float, float]] = []
    if video_clips:
        for item in video_clips:
            clip_path = Path(str(item.get("path") or ""))
            if not clip_path.is_file():
                continue
            plan_rows.append(
                (
                    clip_path,
                    max(0.0, float(item.get("start") or 0.0)),
                    max(0.25, float(item.get("duration") or 0.25)),
                    max(0.0, float(item.get("source_start") or 0.0)),
                )
            )
    if not plan_rows:
        plan_rows = _plan_video_segments(video_paths, total)
    planned_clips: list[dict] = []
    video_cache: dict[str, dict] = {}
    for index, (path, start, span, source_start) in enumerate(plan_rows):
        planned_clips.append(
            {
                "path": str(path.resolve()),
                "start": round(float(start), 3),
                "duration": round(float(span), 3),
                "source_start": round(float(source_start), 3),
            }
        )
        cache_key = str(path.resolve())
        material = video_cache.get(cache_key)
        if material is None:
            target_name = _safe_material_name(path, len(video_cache) + 1)
            target = material_dir / target_name
            if not target.exists():
                shutil.copy2(path, target)
            try:
                full_duration = float(video_duration(path) or 0.0)
            except Exception:
                full_duration = 0.0
            is_photo = path.suffix.lower() in IMAGE_EXTS
            material = _video_material(
                target,
                max(full_duration, float(source_start) + float(span), 0.8),
                width,
                height,
                f"materials/{target_name}",
                "photo" if is_photo else "video",
            )
            materials["videos"].append(material)
            video_cache[cache_key] = material
        segment, speed = _video_segment(material["id"], start, span, source_start)
        materials["speeds"].append(speed)
        video_track_segments.append(segment)

    audio_track_segments: list[dict] = []
    source_audio = Path(audio_path) if audio_path else None
    if source_audio and source_audio.is_file():
        target_name = _safe_material_name(source_audio, 1)
        target = material_dir / target_name
        if not target.exists():
            shutil.copy2(source_audio, target)
        duration = min(total, max(float(audio_duration or total), 0.2))
        material = _audio_material(target, duration, f"materials/{target_name}")
        materials["audios"].append(material)
        segment, speed, fade = _audio_segment(material["id"], 0.0, duration)
        materials["speeds"].append(speed)
        if fade:
            materials["audio_fades"].append(fade)
        audio_track_segments.append(segment)

    for extra in extra_audio_paths or []:
        path = Path(extra)
        if not path.is_file():
            continue
        target_name = _safe_material_name(path, len(materials["audios"]) + 1)
        target = material_dir / target_name
        if not target.exists():
            shutil.copy2(path, target)
        material = _audio_material(target, total, f"materials/{target_name}")
        materials["audios"].append(material)
        segment, speed, fade = _audio_segment(material["id"], 0.0, total, volume=0.35)
        materials["speeds"].append(speed)
        if fade:
            materials["audio_fades"].append(fade)
        audio_track_segments.append(segment)

    for effect in sound_effects or []:
        path = Path(str(effect.get("path") or ""))
        if not path.is_file():
            continue
        at = max(0.0, min(float(effect.get("time") or 0.0), total - 0.2))
        span = min(float(effect.get("duration") or 1.2), max(total - at, 0.2))
        target_name = _safe_material_name(path, len(materials["audios"]) + 1)
        target = material_dir / target_name
        if not target.exists():
            shutil.copy2(path, target)
        material = _audio_material(target, span, f"materials/{target_name}")
        materials["audios"].append(material)
        segment, speed, fade = _audio_segment(
            material["id"], at, span, volume=float(effect.get("volume") or 0.7), fade=0.08
        )
        materials["speeds"].append(speed)
        if fade:
            materials["audio_fades"].append(fade)
        audio_track_segments.append(segment)

    background_path = Path(background_music_path) if background_music_path else None
    if background_path and background_path.is_file():
        target_name = _safe_material_name(background_path, len(materials["audios"]) + 1)
        target = material_dir / target_name
        if not target.exists():
            shutil.copy2(background_path, target)
        material = _audio_material(target, total, f"materials/{target_name}")
        materials["audios"].append(material)
        segment, speed, fade = _audio_segment(material["id"], 0.0, total, volume=float(background_music_volume or 0.22), fade=0.4)
        materials["speeds"].append(speed)
        if fade:
            materials["audio_fades"].append(fade)
        audio_track_segments.append(segment)

    text_track_segments: list[dict] = []
    for item in items:
        text = str(item.get("text") or "").strip()
        start = max(0.0, float(item.get("start") or 0.0))
        end = min(total, max(start + 0.3, float(item.get("end") or start + 1.0)))
        if end <= start:
            continue
        material = _text_material(text, str(item.get("style") or "01"), int(font_size or 68), theme)
        materials["texts"].append(material)
        segment, speed = _text_segment(material["id"], start, end - start, y=subtitle_y)
        materials["speeds"].append(speed)
        text_track_segments.append(segment)

    title_segments: list[dict] = []
    slot_limit = max(1, min(3, int(layout_cfg.get("title_slots", 2) or 2)))
    title_rows = [str(item).strip() for item in (title_lines or []) if str(item).strip()][:slot_limit]
    for index, title_text in enumerate(title_rows):
        material = _text_material(title_text, "02", int(title_font_size or 84), theme)
        materials["texts"].append(material)
        span = max(1.2, total / max(len(title_rows), 1))
        start = index * span
        segment, speed = _text_segment(material["id"], start, min(span, total - start), y=float(layout_cfg.get("title_y", 0.78)))
        materials["speeds"].append(speed)
        title_segments.append(segment)

    pip_track_segments: list[dict] = []
    for item in pip_clips or []:
        path = Path(str(item.get("path") or ""))
        if not path.is_file():
            continue
        at = max(0.0, float(item.get("start") or 0.0))
        span = min(float(item.get("duration") or 2.0), max(total - at, 0.3))
        if span <= 0.2:
            continue
        target_name = _safe_material_name(path, len(materials["videos"]) + 1)
        target = material_dir / target_name
        if not target.exists():
            shutil.copy2(path, target)
        material = _video_material(target, max(span, 0.5), width, height, f"materials/{target_name}", "photo" if path.suffix.lower() in IMAGE_EXTS else "video")
        materials["videos"].append(material)
        pip_x = float(item.get("x")) if item.get("x") is not None else 0.34
        pip_y = float(item.get("y")) if item.get("y") is not None else -0.34
        clip = _clip(y=pip_y, x=pip_x, scale=float(item.get("scale") or 0.34), alpha=float(item.get("alpha") if item.get("alpha") is not None else 1.0))
        segment, speed = _video_segment(material["id"], at, span, float(item.get("source_start") or 0.0), clip=clip, volume=float(item.get("volume") or 0.0))
        materials["speeds"].append(speed)
        pip_track_segments.append(segment)

    watermark_segments: list[dict] = []
    if str(watermark_text or "").strip():
        material = _text_material(str(watermark_text).strip()[:24], "01", 40, theme)
        materials["texts"].append(material)
        segment, speed = _text_segment(material["id"], 0.0, total, y=0.92)
        materials["speeds"].append(speed)
        watermark_segments.append(segment)

    packing_track_segments: list[dict] = []
    for item in packaging_clips or []:
        path = Path(str(item.get("path") or ""))
        if not path.is_file():
            continue
        at = max(0.0, float(item.get("start") or 0.0))
        span = min(float(item.get("duration") or 2.0), max(total - at, 0.3))
        if span <= 0.2:
            continue
        target_name = _safe_material_name(path, len(materials["videos"]) + 1)
        target = material_dir / target_name
        if not target.exists():
            shutil.copy2(path, target)
        material = _video_material(target, max(span, 0.5), width, height, f"materials/{target_name}", "photo" if path.suffix.lower() in IMAGE_EXTS else "video")
        materials["videos"].append(material)
        clip = _clip(
            y=float(item.get("y") if item.get("y") is not None else 0.0),
            x=float(item.get("x") if item.get("x") is not None else 0.0),
            scale=float(item.get("scale") or 1.0),
            alpha=float(item.get("alpha") if item.get("alpha") is not None else 1.0),
        )
        segment, speed = _video_segment(material["id"], at, span, float(item.get("source_start") or 0.0), clip=clip, volume=0.0)
        materials["speeds"].append(speed)
        packing_track_segments.append(segment)

    tracks: list[dict] = []
    if video_track_segments:
        tracks.append(_track("video", video_track_segments, "主画面"))
    if pip_track_segments:
        tracks.append(_track("video", pip_track_segments, "人物小窗"))
    if packing_track_segments:
        tracks.append(_track("video", packing_track_segments, "包装层"))
    if watermark_segments:
        tracks.append(_track("text", watermark_segments, "水印"))
    if audio_track_segments:
        tracks.append(_track("audio", audio_track_segments, "人声与音效"))
    if text_track_segments:
        tracks.append(_track("text", text_track_segments, "字幕"))
    if title_segments:
        tracks.append(_track("text", title_segments, "标题"))

    content = {
        "canvas_config": {"height": int(height), "ratio": "original", "width": int(width)},
        "color_space": 0,
        "config": {
            "adjust_max_index": 1,
            "attachment_info": [],
            "combination_max_index": 1,
            "export_range": None,
            "extract_audio_last_index": 1,
            "lyrics_recognition_id": "",
            "lyrics_sync": True,
            "lyrics_taskinfo": [],
            "maintrack_adsorb": True,
            "material_save_mode": 0,
            "multi_language_current": "none",
            "multi_language_list": [],
            "multi_language_main": "none",
            "multi_language_mode": "none",
            "original_sound_last_index": 1,
            "record_audio_last_index": 1,
            "sticker_max_index": 1,
            "subtitle_keywords_config": None,
            "subtitle_recognition_id": "",
            "subtitle_sync": True,
            "subtitle_taskinfo": [],
            "system_font_list": [],
            "video_mute": False,
            "zoom_info_params": None,
        },
        "cover": None,
        "create_time": int(time.time()),
        "duration": _us(total),
        "extra_info": None,
        "fps": 30.0,
        "free_render_index_mode_on": False,
        "group_container": None,
        "id": str(uuid4()).upper(),
        "keyframe_graph_list": [],
        "keyframes": {
            "adjusts": [], "audios": [], "effects": [], "filters": [],
            "handwrites": [], "stickers": [], "texts": [], "videos": [],
        },
        "last_modified_platform": {
            "app_id": 3704,
            "app_source": "lv",
            "app_version": "5.9.0",
            "os": "windows",
        },
        "materials": materials,
        "mutable_config": None,
        "name": "",
        "new_version": "110.0.0",
        "platform": {
            "app_id": 3704,
            "app_source": "lv",
            "app_version": "5.9.0",
            "os": "windows",
        },
        "relationships": [],
        "render_index_track_mode_on": False,
        "retouch_cover": None,
        "source": "default",
        "static_cover_image_path": "",
        "time_marks": None,
        "tracks": tracks,
        "update_time": int(time.time()),
        "version": 360000,
    }
    for track_index, track in enumerate(tracks):
        for segment in track["segments"]:
            segment["render_index"] = track_index

    draft_id = str(uuid4()).upper()
    (output_dir / "draft_content.json").write_text(
        json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    meta = {
        "cloud_package_completed_time": "",
        "draft_cloud_capcut_purchase_info": "",
        "draft_cloud_last_action_download": False,
        "draft_cloud_materials": [],
        "draft_cloud_purchase_info": "",
        "draft_cloud_template_id": "",
        "draft_cloud_tutorial_info": "",
        "draft_cloud_videocut_purchase_info": "",
        "draft_cover": "",
        "draft_deeplink_url": "",
        "draft_enterprise_info": {
            "draft_enterprise_extra": "",
            "draft_enterprise_id": "",
            "draft_enterprise_name": "",
            "enterprise_material": [],
        },
        "draft_fold_path": "",
        "draft_id": draft_id,
        "draft_is_ai_packaging_used": False,
        "draft_is_ai_shorts": False,
        "draft_is_ai_translate": False,
        "draft_is_article_video_draft": False,
        "draft_is_from_deeplink": "false",
        "draft_is_invisible": False,
        "draft_materials": [{"type": value, "value": []} for value in (0, 1, 2, 3, 6, 7, 8)],
        "draft_materials_copied_info": [],
        "draft_name": name,
        "draft_new_version": "",
        "draft_removable_storage_device": "",
        "draft_root_path": "",
        "draft_segment_extra_info": [],
        "draft_type": "",
        "tm_draft_cloud_completed": "",
        "tm_draft_cloud_modified": 0,
        "tm_draft_removed": 0,
        "tm_duration": _us(total),
    }
    (output_dir / "draft_meta_info.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output_dir / "draft_settings").write_text(
        "[General]\r\n"
        f"draft_create_time={int(time.time())}\r\n"
        f"draft_modified_time={int(time.time())}\r\n"
        "draft_timeline_material=1\r\n",
        encoding="utf-8",
    )
    manifest = {
        "name": name,
        "draft_id": draft_id,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duration": round(total, 3),
        "width": int(width),
        "height": int(height),
        "theme": str(theme or "classic"),
        "layout": str(layout or "full"),
        "subtitle_count": len(items),
        "video_segment_count": len(video_track_segments),
        "audio_count": len(audio_track_segments),
        "materials": sorted(path.name for path in material_dir.iterdir() if path.is_file()),
    }
    (output_dir / "draft_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output_dir / "draft_plan.json").write_text(
        json.dumps(
            {
                "name": name,
                "theme": str(theme or "classic"),
                "layout": str(layout or "full"),
                "font_size": int(font_size or 68),
                "width": int(width),
                "height": int(height),
                "duration": round(total, 3),
                "subtitles": items,
                "audio_path": str(source_audio) if source_audio and source_audio.is_file() else "",
                "video_paths": [str(path) for path in video_paths],
                "video_clips": planned_clips or video_clips or [],
                "sound_effects": sound_effects or [],
                "title_lines": title_lines or [],
                "pip_clips": pip_clips or [],
                "packaging_clips": packaging_clips or [],
                "watermark_text": str(watermark_text or ""),
                "background_music_path": str(background_music_path) if background_music_path else "",
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (output_dir / "install_draft.ps1").write_text(
        _install_script(), encoding="utf-8-sig"
    )
    return manifest


def _install_script() -> str:
    return r'''param(
    [string]$DraftRoot = "$env:LOCALAPPDATA\JianyingPro\User Data\Projects\com.lveditor.draft"
)
$ErrorActionPreference = "Stop"
$source = Split-Path -Parent $MyInvocation.MyCommand.Path
$contentPath = Join-Path $source "draft_content.json"
$manifestPath = Join-Path $source "draft_manifest.json"
if (-not (Test-Path $contentPath) -or -not (Test-Path $manifestPath)) {
    throw "请在解压后的草稿文件夹内运行本脚本。"
}
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$draftName = [string]$manifest.name
if (-not $draftName) { $draftName = "云屿草稿" }
$draftName = ($draftName.Trim().Trim(".")).Trim()
if (-not $draftName -or $draftName -eq "." -or $draftName -eq "..") { $draftName = "云屿草稿" }
$draftName = [System.IO.Path]::GetFileName($draftName)
$draftName = ($draftName.Trim().Trim(".")).Trim()
if (-not $draftName -or $draftName -eq "." -or $draftName -eq "..") { $draftName = "云屿草稿" }
$draftName = [System.IO.Path]::GetFileName($draftName)
$data = Get-Content -LiteralPath $contentPath -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($group in @("videos", "audios")) {
    foreach ($material in @($data.materials.$group)) {
        if ($null -eq $material) { continue }
        $relative = [string]$material.path
        if ($relative -and $relative.StartsWith("materials/")) {
            $material.path = (Join-Path $source ($relative -replace "/", "\"))
        }
    }
}
$data | ConvertTo-Json -Depth 100 | Set-Content -LiteralPath $contentPath -Encoding UTF8
if (-not (Test-Path $DraftRoot)) {
    New-Item -ItemType Directory -Path $DraftRoot -Force | Out-Null
}
$target = Join-Path $DraftRoot $draftName
if (Test-Path $target) {
    $stamp = Get-Date -Format "yyyyMMddHHmmss"
    $target = Join-Path $DraftRoot "$draftName-$stamp"
}
Copy-Item -LiteralPath $source -Destination $target -Recurse
$metaPath = Join-Path $target "draft_meta_info.json"
$meta = Get-Content -LiteralPath $metaPath -Raw -Encoding UTF8 | ConvertFrom-Json
$meta.draft_fold_path = $target
$meta.draft_root_path = $DraftRoot
$meta | ConvertTo-Json -Depth 100 | Set-Content -LiteralPath $metaPath -Encoding UTF8
Write-Host "草稿已安装：$target"
Write-Host "请打开剪映，在草稿列表刷新后即可看到「$draftName」。"
'''


def zip_draft(draft_dir: Path, zip_path: Path | None = None, *, exclude: set[str] | None = None) -> Path:
    draft_dir = Path(draft_dir)
    zip_path = Path(zip_path) if zip_path else draft_dir.with_suffix(".zip")
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    skipped = {str(item) for item in (exclude or set())}
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(draft_dir.rglob("*")):
            relative = path.relative_to(draft_dir).as_posix()
            if path.is_file() and relative not in skipped:
                archive.write(path, relative)
    return zip_path
