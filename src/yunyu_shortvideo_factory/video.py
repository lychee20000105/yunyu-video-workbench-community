import json
import math
import os
import random
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import imageio_ffmpeg

from .paths import FINISHED_VIDEO_DIR, MUSIC_LIBRARY_DIR, OUTPUT_DIR, TMP_DIR, VIDEO_LIBRARY_DIR
from .path_safety import resolve_path_within, safe_file


VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
MEDIA_PROBE_TIMEOUT_SECONDS = 20

SEMANTIC_RULES: list[tuple[tuple[str, ...], tuple[str, ...], int]] = [
    (("工作室", "300平", "三百平", "店里", "门店", "空间", "开了", "开出", "县城开"), ("门店", "工作室", "内景", "外景", "环境", "空间", "摄影棚"), 24),
    (("团队", "员工", "伙伴", "我们几个人", "大家一起", "老板和员工", "员工出镜"), ("团队", "员工", "老板员工", "出镜"), 22),
    (("我是", "小云", "主理人", "我自己"), ("摄影师", "拍摄", "门店", "工作室", "出镜"), 16),
    (("学习", "进修", "提升技术", "外出学", "培训"), ("学习", "进修", "培训"), 18),
    (("客户", "沟通", "互动", "接待", "到店", "好评"), ("客户", "沟通", "互动", "到店", "好评"), 18),
    (("拍摄", "跟拍", "摄影师", "镜头", "花絮", "现场"), ("拍摄", "摄影师", "花絮", "过程", "现场"), 16),
    (("修图", "调色", "后期", "精修"), ("修图", "调色", "后期"), 16),
    (("照片", "成片", "作品", "写真", "肖像"), ("成片", "写真", "作品", "照片"), 14),
    (("县城", "小城", "小地方", "家乡", "街道"), ("县城", "街道", "本地"), 8),
]

@dataclass
class ScriptSegment:
    text: str
    start: float
    end: float
    category: str
    clip_type: str = "body"
    fallback_categories: list[str] = field(default_factory=list)


def ffmpeg_exe() -> str:
    return shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()


def scan_categories(video_library_dir: Path | None = None) -> dict[str, list[str]]:
    root = Path(video_library_dir) if video_library_dir else VIDEO_LIBRARY_DIR
    root.mkdir(parents=True, exist_ok=True)
    trusted_root = root.resolve(strict=False)
    result: dict[str, set[str]] = {}
    for folder in sorted(path for path in root.rglob("*") if path.is_dir()):
        if resolve_path_within(folder, trusted_root) is None:
            continue
        if any(looks_like_mojibake(part) for part in folder.relative_to(root).parts):
            continue
        if is_internal_test_category(folder):
            continue
        videos = []
        for candidate in folder.rglob("*"):
            if candidate.suffix.lower() not in VIDEO_EXTS:
                continue
            resolved = safe_file(candidate, trusted_root, VIDEO_EXTS)
            if resolved:
                videos.append(str(resolved))
        if not videos:
            continue
        result.setdefault(folder.name, set()).update(videos)
    return {category: sorted(paths) for category, paths in sorted(result.items())}


def scan_image_categories(video_library_dir: Path | None = None) -> dict[str, list[str]]:
    """Scan image folders used by news videos and cover drafts."""
    root = Path(video_library_dir) if video_library_dir else VIDEO_LIBRARY_DIR
    root.mkdir(parents=True, exist_ok=True)
    trusted_root = root.resolve(strict=False)
    result: dict[str, set[str]] = {}
    for folder in sorted(path for path in root.rglob("*") if path.is_dir()):
        if resolve_path_within(folder, trusted_root) is None:
            continue
        if any(looks_like_mojibake(part) for part in folder.relative_to(root).parts):
            continue
        if is_internal_test_category(folder):
            continue
        images = []
        for candidate in folder.rglob("*"):
            if candidate.suffix.lower() not in IMAGE_EXTS:
                continue
            resolved = safe_file(candidate, trusted_root, IMAGE_EXTS)
            if resolved:
                images.append(str(resolved))
        if not images:
            continue
        result.setdefault(folder.name, set()).update(images)
    return {category: sorted(paths) for category, paths in sorted(result.items())}


def scan_music_library(music_library_dir: Path | None = None) -> dict:
    root = Path(music_library_dir) if music_library_dir else MUSIC_LIBRARY_DIR
    root.mkdir(parents=True, exist_ok=True)
    trusted_root = root.resolve(strict=False)
    files = []
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in AUDIO_EXTS:
            continue
        resolved = safe_file(path, trusted_root, AUDIO_EXTS)
        if resolved:
            files.append({"name": resolved.name, "path": str(resolved)})
    return {"root": str(root), "files": files}


def looks_like_mojibake(text: str) -> bool:
    markers = ("Ã", "Â", "å", "æ", "ç", "è", "é", "ä", "¿", "½")
    return sum(text.count(marker) for marker in markers) >= 4


def is_internal_test_category(path: Path) -> bool:
    internal_names = {"customer_interaction", "store", "shooting", "learning", "street"}
    if path.name not in internal_names:
        return False
    videos = [p for p in path.rglob("*") if p.suffix.lower() in VIDEO_EXTS]
    return bool(videos) and all(p.name == "test.mp4" for p in videos)


def audio_duration(audio_path: Path) -> float:
    result = _probe_media_duration(audio_path)
    if result is None:
        return 30.0
    text = result.stderr + result.stdout
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not match:
        return 30.0
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def video_duration(video_path: Path) -> float:
    result = _probe_media_duration(video_path)
    if result is None:
        return 0.0
    text = result.stderr + result.stdout
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not match:
        return 0.0
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _probe_media_duration(path: Path) -> subprocess.CompletedProcess[str] | None:
    """Read media headers with a bounded, non-interactive FFmpeg process."""
    try:
        return subprocess.run(
            [ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=MEDIA_PROBE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def split_script(script: str, total_duration: float, available_categories: list[str] | None = None) -> list[ScriptSegment]:
    parts = [p.strip() for p in re.split(r"[。！？!?；;，,、\n]+", script) if p.strip()]
    if not parts:
        parts = [script.strip() or "云屿摄影"]
    weights = [max(len(p), 4) for p in parts]
    weight_total = sum(weights)
    cursor = 0.0
    segments: list[ScriptSegment] = []
    for index, part in enumerate(parts):
        if index == len(parts) - 1:
            end = total_duration
        else:
            end = cursor + total_duration * weights[index] / weight_total
        category = pick_category(part, available_categories if available_categories is not None else list(scan_categories().keys()))
        segments.append(ScriptSegment(text=part, start=cursor, end=end, category=category))
        cursor = end
    return segments


def pick_category(text: str, available: list[str]) -> str:
    if not available:
        return ""
    scores: dict[str, int] = {category: score_category(text, category) for category in available}
    best = max(scores.items(), key=lambda item: item[1])
    if best[1] == 0:
        return random.choice(available)
    return best[0]


def score_category(text: str, category: str) -> int:
    score = 0
    if any(term in category for term in ("老板员工", "员工", "团队")) and not any(
        term in text for term in ("团队", "员工", "伙伴", "我们", "大家", "老板和员工", "员工出镜")
    ):
        score -= 18
    for triggers, category_terms, weight in SEMANTIC_RULES:
        if any(term in text for term in triggers) and any(term in category for term in category_terms):
            score += weight
    if category in text:
        score += 8
    for token in category_tokens(category):
        if token and token in text:
            score += 3
    score += sum(1 for char in category if char in text)
    return score


def category_tokens(category: str) -> list[str]:
    normalized = re.sub(r"[_\-\\/]+", " ", category)
    tokens = [token for token in re.split(r"\s+", normalized) if len(token) >= 2]
    if tokens:
        return tokens
    # For Chinese folder names without separators, short substrings give a useful
    # local fallback without relying on hard-coded business categories.
    return [normalized[index:index + 2] for index in range(max(len(normalized) - 1, 0))]


def render_video(
    script: str,
    audio_path: Path,
    title: str = "云屿摄影",
    brand: str = "云屿摄影",
    hook_duration: float = 4.0,
    hook_clip_duration: float = 0.5,
    body_clip_min_duration: float = 1.8,
    body_clip_max_duration: float = 3.2,
    timeline_segments: list[ScriptSegment] | None = None,
    timeline_source: str = "estimated",
    timeline_message: str = "",
    category_source: str = "keyword",
    category_message: str = "",
    output_summary: str = "短视频",
    summary_source: str = "fallback",
    voice_volume: float = 1.0,
    music_path: Path | None = None,
    music_volume: float = 0.45,
    auto_audio_mix: bool = True,
    outro_padding: float = 0.35,
    watermark_text: str = "云屿摄影",
    watermark_position: str = "top_right",
    subtitle_font_size: int = 68,
    subtitle_margin_v: int = 260,
    material_categories: dict[str, list[str]] | None = None,
    metadata_extra: dict | None = None,
    output_dir: Path | None = None,
    finished_video_dir: Path | None = None,
) -> dict:
    output_root = Path(output_dir) if output_dir else OUTPUT_DIR
    finished_root = Path(finished_video_dir) if finished_video_dir else FINISHED_VIDEO_DIR
    output_root.mkdir(parents=True, exist_ok=True)
    finished_root.mkdir(parents=True, exist_ok=True)
    categories = material_categories if material_categories is not None else scan_categories()
    all_videos = [Path(p) for videos in categories.values() for p in videos]
    if not all_videos:
        raise RuntimeError(f"素材库为空，请先上传视频到 {VIDEO_LIBRARY_DIR}")

    voice_duration = max(audio_duration(audio_path), 3.0)
    outro_padding = max(0.0, min(float(outro_padding), 2.0))
    duration = voice_duration
    render_duration = duration + outro_padding
    if timeline_segments:
        script_segments = clamp_timeline(timeline_segments, duration)
    else:
        script_segments = split_script(script, duration, list(categories.keys()))
        timeline_source = "estimated"
    subtitle_segments = normalize_subtitle_segments(script_segments, render_duration)
    segments = build_clip_plan(
        script_segments,
        render_duration,
        hook_duration=hook_duration,
        hook_clip_duration=hook_clip_duration,
        body_clip_min_duration=body_clip_min_duration,
        body_clip_max_duration=body_clip_max_duration,
        available_categories=list(categories.keys()),
    )
    job_id = uuid.uuid4().hex[:10]
    work_dir = TMP_DIR / job_id
    work_dir.mkdir(parents=True, exist_ok=True)

    normalized: list[Path] = []
    used_sources: set[Path] = set()
    selected_sources: list[str] = []
    for index, segment in enumerate(segments):
        target_duration = max(segment.end - segment.start, 0.35)
        source = choose_source(segment.category, segment.fallback_categories, categories, all_videos, used_sources)
        used_sources.add(source.resolve())
        selected_sources.append(str(source))
        source_duration = video_duration(source)
        start_at = 0.0
        if source_duration > target_duration + 0.5:
            start_at = random.uniform(0, max(source_duration - target_duration - 0.2, 0))
        out_path = work_dir / f"seg_{index:03d}.mp4"
        normalize_clip(source, out_path, start_at, target_duration)
        normalized.append(out_path)

    concat_path = work_dir / "concat.txt"
    concat_path.write_text(
        "".join(f"file '{p.as_posix()}'\n" for p in normalized),
        encoding="utf-8",
    )
    silent_video = work_dir / "silent.mp4"
    run_ffmpeg([
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_path),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        str(silent_video),
    ])

    ass_path = work_dir / "overlay.ass"
    ass_path.write_text(
        make_ass(
            subtitle_segments,
            render_duration,
            watermark_text=watermark_text,
            watermark_position=watermark_position,
            subtitle_font_size=subtitle_font_size,
            subtitle_margin_v=subtitle_margin_v,
        ),
        encoding="utf-8-sig",
    )
    if music_path and not music_path.exists():
        raise RuntimeError(f"背景音乐文件不存在：{music_path}")
    actual_music_path = music_path if music_path and music_volume > 0 else None
    final_audio = prepare_final_audio(
        audio_path,
        work_dir,
        render_duration,
        voice_volume=voice_volume,
        music_path=actual_music_path,
        music_volume=music_volume,
        auto_audio_mix=auto_audio_mix,
    )
    output_name = build_output_filename(output_summary, job_id)
    output_path = finished_root / output_name
    run_ffmpeg([
        "-i",
        str(silent_video),
        "-i",
        str(final_audio),
        "-vf",
        "ass=overlay.ass",
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-t",
        f"{render_duration:.2f}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "22",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-pix_fmt",
        "yuv420p",
        str(output_path),
    ], cwd=work_dir)

    meta = {
        "output": str(output_path),
        "audio": str(audio_path),
        "duration": render_duration,
        "voice_duration": voice_duration,
        "segments": [segment.__dict__ for segment in segments],
        "script_segments": [segment.__dict__ for segment in script_segments],
        "subtitle_segments": [segment.__dict__ for segment in subtitle_segments],
        "source_videos": selected_sources,
        "available_categories": sorted(categories.keys()),
        "material_file_count": len(all_videos),
        "material_category_counts": {category: len(paths) for category, paths in sorted(categories.items())},
        "timeline_source": timeline_source,
        "timeline_message": timeline_message,
        "category_source": category_source,
        "category_message": category_message,
        "summary": output_summary,
        "summary_source": summary_source,
        "music": str(actual_music_path) if actual_music_path else "",
        "music_mix_status": "mixed" if actual_music_path else "disabled",
        "background_music": {
            "enabled": bool(actual_music_path),
            "path": str(actual_music_path) if actual_music_path else "",
            "file": actual_music_path.name if actual_music_path else "",
            "volume": music_volume,
            "auto_audio_mix": auto_audio_mix,
            "mix_status": "mixed" if actual_music_path else "disabled",
            "reason": "mixed into final audio" if actual_music_path else "background music disabled, unavailable, or volume is 0",
        },
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "render_options": {
            "hook_duration": hook_duration,
            "hook_clip_duration": hook_clip_duration,
            "body_clip_min_duration": body_clip_min_duration,
            "body_clip_max_duration": body_clip_max_duration,
            "voice_volume": voice_volume,
            "music_enabled": bool(actual_music_path),
            "music_file": actual_music_path.name if actual_music_path else "",
            "music_volume": music_volume,
            "auto_audio_mix": auto_audio_mix,
            "outro_padding": outro_padding,
            "watermark_text": watermark_text,
            "watermark_position": watermark_position,
            "subtitle_font_size": subtitle_font_size,
            "subtitle_margin_v": subtitle_margin_v,
        },
    }
    if metadata_extra:
        meta.update(metadata_extra)
    _atomic_write_json(output_root / f"{Path(output_name).stem}.json", meta)
    return meta


def _atomic_write_json(path: Path, value: dict) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def build_output_filename(summary: str, job_id: str) -> str:
    safe_summary = sanitize_summary(summary)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{timestamp}_{safe_summary}_{job_id[:6]}.mp4"


def sanitize_summary(summary: str) -> str:
    text = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", summary or "")
    if not text:
        return "短视频"
    chinese = "".join(re.findall(r"[\u4e00-\u9fff]", text))
    if len(chinese) >= 2:
        return chinese[:6]
    return text[:6]


def normalize_subtitle_segments(script_segments: list[ScriptSegment], duration: float) -> list[ScriptSegment]:
    subtitles = clamp_timeline(script_segments, duration)
    if subtitles:
        subtitles[0].start = 0.0
        subtitles[-1].end = duration
    return subtitles


def clamp_timeline(segments: list[ScriptSegment], total_duration: float) -> list[ScriptSegment]:
    valid: list[ScriptSegment] = []
    for segment in sorted(segments, key=lambda item: item.start):
        start = max(0.0, min(segment.start, total_duration))
        end = max(start + 0.2, min(segment.end, total_duration))
        if end <= total_duration + 0.01:
            valid.append(ScriptSegment(segment.text, start, end, segment.category, segment.clip_type, list(segment.fallback_categories)))
    if valid and valid[-1].end < total_duration:
        valid[-1].end = total_duration
    return valid


def build_clip_plan(
    script_segments: list[ScriptSegment],
    total_duration: float,
    hook_duration: float,
    hook_clip_duration: float,
    body_clip_min_duration: float,
    body_clip_max_duration: float,
    available_categories: list[str],
) -> list[ScriptSegment]:
    if not script_segments:
        return []
    hook_duration = max(0.0, min(hook_duration, total_duration))
    hook_end = opening_region_end(script_segments, total_duration, hook_duration)
    hook_clip_duration = max(0.35, min(hook_clip_duration, 2.0))
    body_clip_min_duration = max(1.0, body_clip_min_duration)
    body_clip_max_duration = max(body_clip_min_duration, body_clip_max_duration)

    plan: list[ScriptSegment] = []
    cursor = 0.0
    hook_plan = build_hook_phrase_plan(script_segments, hook_end, hook_clip_duration, available_categories)
    if hook_plan:
        plan.extend(hook_plan)
        cursor = hook_plan[-1].end
    else:
        hook_text = " ".join(segment.text for segment in script_segments if segment.start < hook_end) or script_segments[0].text
        hook_categories = ranked_categories(hook_text, available_categories) or available_categories
        hook_index = 0
        while cursor < hook_end - 0.01:
            end = min(hook_end, cursor + hook_clip_duration)
            category = hook_categories[hook_index % len(hook_categories)] if hook_categories else ""
            fallback_categories = [name for name in hook_categories if name != category][:2]
            source_text = text_at_time(script_segments, cursor)
            plan.append(ScriptSegment(source_text, cursor, end, category, "hook", fallback_categories))
            cursor = end
            hook_index += 1

    while cursor < total_duration - 0.01:
        source_text = text_at_time(script_segments, cursor)
        category_options = category_options_at_time(script_segments, cursor)
        base_category = category_options[0] if category_options else ""
        fallback_categories = category_options[1:3]
        clip_duration = random.uniform(body_clip_min_duration, body_clip_max_duration)
        end = min(total_duration, cursor + clip_duration)
        plan.append(ScriptSegment(source_text, cursor, end, base_category, "body", fallback_categories))
        cursor = end
    return plan


def opening_region_end(script_segments: list[ScriptSegment], total_duration: float, max_opening_duration: float) -> float:
    """Use spoken timeline to decide the opening region; max_opening_duration is only a cap."""
    if max_opening_duration <= 0 or not script_segments:
        return 0.0
    cap = min(max_opening_duration, max(total_duration * 0.35, 0.8), total_duration)
    first_end = max(script_segments[0].end, min(cap, 0.8))
    opening_end = min(first_end, cap)
    for segment in script_segments[1:]:
        if segment.start >= cap:
            break
        if segment.end <= cap and segment.end - opening_end <= 1.2:
            opening_end = segment.end
    return max(0.0, min(opening_end, total_duration))


def build_hook_phrase_plan(
    script_segments: list[ScriptSegment],
    hook_duration: float,
    hook_clip_duration: float,
    available_categories: list[str],
) -> list[ScriptSegment]:
    if hook_duration <= 0:
        return []
    phrases: list[tuple[str, float, float, list[str]]] = []
    for segment in script_segments:
        if segment.end <= 0 or segment.start >= hook_duration:
            continue
        overlap_start = max(0.0, segment.start)
        overlap_end = min(hook_duration, segment.end)
        if overlap_end <= overlap_start:
            continue
        pieces = split_hook_text(segment.text)
        if not pieces:
            continue
        base_categories = category_options_at_time([segment], segment.start)
        weights = [max(1, phrase_weight(piece)) for piece in pieces]
        total_weight = sum(weights)
        cursor = overlap_start
        span = overlap_end - overlap_start
        for index, piece in enumerate(pieces):
            end = overlap_end if index == len(pieces) - 1 else cursor + span * weights[index] / total_weight
            phrases.append((piece, cursor, end, base_categories))
            cursor = end

    if not phrases:
        return []
    plan: list[ScriptSegment] = []
    for piece, start, end, base_categories in phrases:
        if end <= start:
            continue
        for clip_start, clip_end in split_phrase_time(start, end, hook_clip_duration):
            categories = ranked_categories(piece, available_categories)
            if not categories or score_category(piece, categories[0]) <= 0:
                categories = base_categories or available_categories
            category = categories[0] if categories else ""
            fallback_categories = [name for name in categories if name != category][:2]
            plan.append(ScriptSegment(piece, clip_start, clip_end, category, "hook", fallback_categories))
    return merge_tiny_hook_clips(plan, hook_clip_duration)


def split_hook_text(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", "", text or "")
    raw_parts = [part for part in re.split(r"[，,。.!！?？；;：:\n、]+", cleaned) if part]
    pieces: list[str] = []
    for part in raw_parts:
        pieces.extend(split_long_phrase(part))
    return pieces


def split_long_phrase(text: str) -> list[str]:
    if len(text) <= 6:
        return [text]
    chunks = re.findall(r"[0-9A-Za-z]+|[\u4e00-\u9fff]{1,4}|.", text)
    pieces: list[str] = []
    buffer = ""
    for chunk in chunks:
        if len(buffer) + len(chunk) > 5 and buffer:
            pieces.append(buffer)
            buffer = chunk
        else:
            buffer += chunk
    if buffer:
        pieces.append(buffer)
    return pieces


def phrase_weight(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text)) or len(text)


def split_phrase_time(start: float, end: float, preferred_max: float) -> list[tuple[float, float]]:
    duration = end - start
    if duration <= 0:
        return []
    max_duration = max(0.35, min(preferred_max, 0.9))
    if duration <= max_duration:
        return [(start, end)]
    count = max(1, math.ceil(duration / max_duration))
    step = duration / count
    return [(start + index * step, end if index == count - 1 else start + (index + 1) * step) for index in range(count)]


def merge_tiny_hook_clips(clips: list[ScriptSegment], max_duration: float) -> list[ScriptSegment]:
    merged: list[ScriptSegment] = []
    max_duration = max(0.35, min(max_duration, 0.9))
    for clip in clips:
        if merged and clip.end - clip.start < 0.28 and clip.end - merged[-1].start <= max_duration:
            previous = merged[-1]
            previous.end = clip.end
            previous.text = f"{previous.text}{clip.text}"
            previous.category = previous.category or clip.category
            continue
        merged.append(clip)
    return merged


def ranked_categories(text: str, available: list[str]) -> list[str]:
    if not available:
        return []
    scored: list[tuple[str, int]] = []
    for category in available:
        scored.append((category, score_category(text, category)))
    positives = [category for category, score in sorted(scored, key=lambda item: item[1], reverse=True) if score > 0]
    return positives or list(available)


def text_at_time(segments: list[ScriptSegment], seconds: float) -> str:
    if seconds < segments[0].start:
        return segments[0].text
    for segment in segments:
        if segment.start <= seconds < segment.end:
            return segment.text
    return segments[-1].text


def category_at_time(segments: list[ScriptSegment], seconds: float) -> str:
    if seconds < segments[0].start:
        return segments[0].category
    for segment in segments:
        if segment.start <= seconds < segment.end:
            return segment.category
    return segments[-1].category


def category_options_at_time(segments: list[ScriptSegment], seconds: float) -> list[str]:
    if seconds < segments[0].start:
        segment = segments[0]
    else:
        segment = segments[-1]
        for item in segments:
            if item.start <= seconds < item.end:
                segment = item
                break
    options: list[str] = []
    for category in [segment.category, *segment.fallback_categories]:
        if category and category not in options:
            options.append(category)
    return options


def choose_source(
    category: str,
    fallback_categories: list[str],
    categories: dict[str, list[str]],
    all_videos: list[Path],
    used_sources: set[Path],
) -> Path:
    for category_name in [category, *fallback_categories]:
        candidates = _unused_paths(categories.get(category_name, []), used_sources)
        if candidates:
            return random.choice(candidates)
    candidates = _unused_paths([str(path) for path in all_videos], used_sources)
    if candidates:
        return random.choice(candidates)
    raise RuntimeError("本次生成需要的画面数量超过素材库可用视频数。为避免同一个素材重复使用，请补充更多素材或缩短视频。")


def _unused_paths(paths: list[str], used_sources: set[Path]) -> list[Path]:
    return [Path(path) for path in paths if Path(path).resolve() not in used_sources]


def normalize_clip(source: Path, output: Path, start_at: float, duration: float) -> None:
    run_ffmpeg([
        "-ss",
        f"{start_at:.2f}",
        "-t",
        f"{duration:.2f}",
        "-i",
        str(source),
        "-vf",
        "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,format=yuv420p",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        str(output),
    ])


def prepare_final_audio(
    voice_path: Path,
    work_dir: Path,
    duration: float,
    voice_volume: float,
    music_path: Path | None,
    music_volume: float,
    auto_audio_mix: bool = True,
) -> Path:
    voice_volume = max(0.2, min(float(voice_volume), 3.0))
    music_volume = max(0.0, min(float(music_volume), 1.5))
    output = work_dir / "final_audio.m4a"
    if music_path and music_path.exists() and music_volume > 0:
        if auto_audio_mix:
            filter_complex = (
                f"[0:a]loudnorm=I=-16:TP=-1.5:LRA=11,volume={voice_volume:.3f},"
                f"apad,atrim=0:{duration:.3f},alimiter=limit=0.95,asplit=2[v_mix][v_key];"
                f"[1:a]loudnorm=I=-18:TP=-3:LRA=11,volume={music_volume:.3f},"
                f"atrim=0:{duration:.3f}[m_base];"
                "[m_base][v_key]sidechaincompress=threshold=0.16:ratio=2.2:attack=35:release=450[m_duck];"
                f"[v_mix][m_duck]amix=inputs=2:duration=longest:dropout_transition=0,"
                f"atrim=0:{duration:.3f},alimiter=limit=0.95[a]"
            )
        else:
            filter_complex = (
                f"[0:a]volume={voice_volume:.3f},apad,atrim=0:{duration:.3f}[v];"
                f"[1:a]volume={music_volume:.3f},atrim=0:{duration:.3f}[m];"
                f"[v][m]amix=inputs=2:duration=longest:dropout_transition=0,"
                f"atrim=0:{duration:.3f},alimiter=limit=0.95[a]"
            )
        run_ffmpeg([
            "-i",
            str(voice_path),
            "-stream_loop",
            "-1",
            "-i",
            str(music_path),
            "-filter_complex",
            filter_complex,
            "-map",
            "[a]",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(output),
        ])
    else:
        audio_filter = (
            f"loudnorm=I=-16:TP=-1.5:LRA=11,volume={voice_volume:.3f},"
            f"apad,atrim=0:{duration:.3f},alimiter=limit=0.95"
            if auto_audio_mix
            else f"volume={voice_volume:.3f},apad,atrim=0:{duration:.3f},alimiter=limit=0.95"
        )
        run_ffmpeg([
            "-i",
            str(voice_path),
            "-filter:a",
            audio_filter,
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(output),
        ])
    return output


def run_ffmpeg(args: list[str], cwd: Path | None = None) -> None:
    cmd = [ffmpeg_exe(), "-hide_banner", "-y", *args]
    result = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-2000:] or "FFmpeg 执行失败。")


def ass_time(seconds: float) -> str:
    seconds = max(seconds, 0)
    h = math.floor(seconds / 3600)
    m = math.floor((seconds % 3600) / 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def make_ass(
    segments: list[ScriptSegment],
    duration: float,
    watermark_text: str = "云屿摄影",
    watermark_position: str = "top_right",
    subtitle_font_size: int = 68,
    subtitle_margin_v: int = 260,
) -> str:
    def esc(text: str) -> str:
        cleaned = text.replace("{", "").replace("}", "").replace("\n", " ")
        return wrap_ass_text(cleaned)

    watermark_alignment, watermark_margin_l, watermark_margin_r, watermark_margin_v = watermark_style(watermark_position)
    subtitle_font_size = int(max(48, min(subtitle_font_size, 86)))
    subtitle_margin_v = int(max(180, min(subtitle_margin_v, 520)))
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: 1080",
        "PlayResY: 1920",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Subtitle,Microsoft YaHei,{subtitle_font_size},&H00FFFFFF,&H000000FF,&H9A000000,&HAA000000,1,0,0,0,100,100,0,0,1,5,1,2,80,80,{subtitle_margin_v},1",
        f"Style: Watermark,Microsoft YaHei,42,&H00FFFFFF,&H000000FF,&H70000000,&H66000000,1,0,0,0,100,100,0,0,1,3,1,{watermark_alignment},{watermark_margin_l},{watermark_margin_r},{watermark_margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if watermark_text.strip() and watermark_position != "off":
        lines.append(f"Dialogue: 3,{ass_time(0)},{ass_time(duration)},Watermark,,0,0,0,,{esc(watermark_text)}")
    for segment in segments:
        lines.append(
            f"Dialogue: 1,{ass_time(segment.start)},{ass_time(segment.end)},Subtitle,,0,0,0,,{esc(segment.text)}"
        )
    return "\n".join(lines) + "\n"


def watermark_style(position: str) -> tuple[int, int, int, int]:
    if position == "top_left":
        return 7, 40, 40, 40
    if position == "bottom_left":
        return 1, 40, 40, 300
    if position == "bottom_right":
        return 3, 40, 40, 300
    return 9, 40, 40, 40


def wrap_ass_text(text: str, max_chars: int = 20) -> str:
    chars = list(text.strip())
    if len(chars) <= max_chars:
        return "".join(chars)
    lines: list[str] = []
    while chars:
        lines.append("".join(chars[:max_chars]))
        chars = chars[max_chars:]
    return r"\N".join(lines[:3])
