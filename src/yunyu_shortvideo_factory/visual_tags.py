"""Rule-based visual metadata and optional local-frame classification.

Every asset is tagged from stable folder/file names first.  Optional frame
sampling can add resolution, scene colour and a small set of visual descriptors
without requiring a cloud model.  The module never invents a semantic tag when
the available evidence does not support it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from collections import Counter
from pathlib import Path

from .video import IMAGE_EXTS, VIDEO_EXTS, ffmpeg_exe

INDEX_FILENAME = ".visual-index.json"
TAG_RULES: dict[str, tuple[str, ...]] = {
    "人物": ("人物", "出镜", "老板", "员工", "团队", "新娘", "新郎", "宝宝", "客户", "人物"),
    "婚礼": ("婚礼", "接亲", "新娘", "新郎", "订婚", "仪式", "晚宴", "敬酒"),
    "宝宝宴": ("宝宝", "满月", "周岁", "儿童", "孩子", "生日"),
    "门店": ("门店", "店内", "店里", "工作室", "店面", "前台", "环境"),
    "外景": ("外景", "街道", "县城", "公园", "户外", "门头"),
    "拍摄": ("拍摄", "跟拍", "摄影", "镜头", "现场", "花絮", "记录"),
    "后期": ("修图", "调色", "后期", "精修", "选片"),
    "产品": ("产品", "蛋糕", "甜品", "新品", "细节", "商品"),
    "交付": ("成片", "作品", "交付", "打印", "相册", "画框"),
    "空镜": ("空镜", "风景", "环境", "装饰", "灯光", "素材"),
}

SCENE_ORDER = ("婚礼", "宝宝宴", "门店", "拍摄", "产品", "人物", "交付", "后期", "外景", "空镜")


def _asset_id(path: Path) -> str:
    raw = f"{path.resolve()}|{path.stat().st_mtime_ns}|{path.stat().st_size}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _matches(text: str) -> list[str]:
    lowered = str(text or "").lower()
    return [tag for tag, words in TAG_RULES.items() if any(word.lower() in lowered for word in words)]


def _probe(path: Path) -> dict:
    if path.suffix.lower() in IMAGE_EXTS:
        return {"kind": "image", "duration": 0.0, "width": 0, "height": 0}
    try:
        from .video import video_duration

        duration = float(video_duration(path) or 0.0)
    except Exception:
        duration = 0.0
    return {"kind": "video", "duration": round(duration, 3), "width": 0, "height": 0}


def _frame_hint(path: Path, temp_dir: Path) -> dict:
    """Sample one frame and retain only bounded, deterministic color metrics."""
    if path.suffix.lower() not in VIDEO_EXTS and path.suffix.lower() not in IMAGE_EXTS:
        return {}
    temp_dir.mkdir(parents=True, exist_ok=True)
    target = temp_dir / f"{hashlib.sha256(str(path).encode()).hexdigest()[:12]}.jpg"
    try:
        command = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", "-ss", "0.4", "-i", str(path), "-frames:v", "1", "-vf", "scale=64:64", str(target)]
        result = subprocess.run(command, capture_output=True, timeout=25, text=True, encoding="utf-8", errors="replace")
        if result.returncode != 0 or not target.is_file():
            return {}
        try:
            from PIL import Image, ImageStat
        except Exception:
            return {}
        with Image.open(target) as image:
            image = image.convert("RGB")
            stat = ImageStat.Stat(image)
            mean = [round(float(value), 1) for value in stat.mean[:3]]
            r, g, b = mean
            brightness = round((r + g + b) / 3, 1)
            warmth = round(r - b, 1)
            return {"sample_frame": True, "mean_rgb": mean, "brightness": brightness, "warmth": warmth}
    except Exception:
        return {}
    finally:
        target.unlink(missing_ok=True)


def _automatic_tags(name: str, folder: str, hint: dict) -> list[str]:
    tags = _matches(f"{folder} {name}")
    brightness = float(hint.get("brightness") or 0)
    warmth = float(hint.get("warmth") or 0)
    if brightness and brightness < 70:
        tags.append("暗调")
    elif brightness > 175:
        tags.append("明亮")
    if warmth > 25:
        tags.append("暖色")
    elif warmth < -25:
        tags.append("冷色")
    return list(dict.fromkeys(tags))


def scan_visual_tags(video_library_dir: Path, *, temp_dir: Path | None = None) -> dict:
    root = Path(video_library_dir)
    root.mkdir(parents=True, exist_ok=True)
    index_path = root / INDEX_FILENAME
    cached = {}
    if index_path.is_file():
        try:
            cached = json.loads(index_path.read_text(encoding="utf-8"))
        except Exception:
            cached = {}
    if not isinstance(cached, dict):
        cached = {}
    result = {}
    changed = False
    for folder in sorted(path for path in root.rglob("*") if path.is_dir()):
        for file in sorted(folder.iterdir()):
            if file.suffix.lower() not in VIDEO_EXTS | IMAGE_EXTS or not file.is_file():
                continue
            try:
                asset_id = _asset_id(file)
            except OSError:
                continue
            row = cached.get(str(file.resolve())) if isinstance(cached.get(str(file.resolve())), dict) else {}
            if row.get("asset_id") != asset_id:
                hint = _frame_hint(file, temp_dir or root / ".frames")
                row = {
                    "asset_id": asset_id,
                    "path": str(file.resolve()),
                    "name": file.name,
                    "folder": folder.name,
                    "kind": "image" if file.suffix.lower() in IMAGE_EXTS else "video",
                    "tags": _automatic_tags(file.stem, folder.name, hint),
                    "hint": hint,
                    **_probe(file),
                }
                cached[str(file.resolve())] = row
                changed = True
            result.setdefault(folder.name, []).append(row)
    if changed:
        temp = index_path.with_name(f".{INDEX_FILENAME}.{os.getpid()}.tmp")
        temp.write_text(json.dumps(cached, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, index_path)
    return {
        "categories": [
            {"name": name, "count": len(rows), "tags": sorted({tag for row in rows for tag in row.get("tags", [])})}
            for name, rows in sorted(result.items())
        ],
        "total": sum(len(rows) for rows in result.values()),
        "assets": [row for rows in result.values() for row in rows],
    }


def suggest_tags_for_text(text: str) -> list[str]:
    tags = _matches(text)
    return tags or ["空镜"]


def rebuild_visual_index(video_library_dir: Path, *, temp_dir: Path | None = None) -> dict:
    root = Path(video_library_dir)
    (root / INDEX_FILENAME).unlink(missing_ok=True)
    return scan_visual_tags(root, temp_dir=temp_dir)


def rank_assets_by_tags(text: str, assets: list[dict]) -> list[dict]:
    wanted = set(suggest_tags_for_text(text))
    scored = []
    for asset in assets:
        tags = set(asset.get("tags") or [])
        score = 50 if wanted & tags else 10
        if asset.get("kind") == "video":
            score += 2
        scored.append({"asset": asset, "score": score, "overlap": sorted(wanted & tags)})
    return sorted(scored, key=lambda item: (-item["score"], item["asset"].get("name", "")))
