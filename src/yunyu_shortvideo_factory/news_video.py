"""News-style short video draft: image sequence + headline + body subtitles."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

from .subtitles import SubtitlePlan, assign_timeline, plan_subtitles
from .video import VIDEO_EXTS, ffmpeg_exe, video_duration

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def image_to_clip(image: Path, output: Path, duration: float, width: int = 1080, height: int = 1920) -> Path:
    """Turn a still image into a slow zoom clip using FFmpeg."""
    output.parent.mkdir(parents=True, exist_ok=True)
    zoom = (
        f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
        f"crop={width * 2}:{height * 2},"
        f"zoompan=z='min(zoom+0.0007,1.10)':d={max(1, int(duration * 30))}:"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps=30,"
        f"trim=duration={float(duration):.3f},setpts=PTS-STARTPTS"
    )
    command = [
        ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
        "-loop", "1", "-i", str(image),
        "-vf", zoom,
        "-t", f"{float(duration):.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-an",
        str(output),
    ]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    if result.returncode != 0 or not output.is_file():
        raise RuntimeError((result.stderr or "图片转视频失败")[-1200:])
    return output


def prepare_news_clips(images: list[Path], total: float, target_dir: Path, width: int = 1080, height: int = 1920) -> list[dict]:
    usable = [path for path in images if path and path.is_file() and path.suffix.lower() in IMAGE_EXTS]
    if not usable:
        return []
    target_dir.mkdir(parents=True, exist_ok=True)
    count = max(len(usable), 1)
    each = max(1.2, float(total) / count)
    clips: list[dict] = []
    cursor = 0.0
    for index, image in enumerate(usable):
        if cursor >= total - 0.05:
            break
        span = min(each, max(total - cursor, 1.2))
        target = target_dir / f"news_{index + 1:02d}_{uuid4().hex[:6]}.mp4"
        image_to_clip(image, target, span, width, height)
        clips.append({"path": str(target), "start": cursor, "duration": span, "source_start": 0.0})
        cursor += span
    return clips


def collect_images(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        path for path in folder.rglob("*") if path.is_file() and path.suffix.lower() in IMAGE_EXTS
    )
