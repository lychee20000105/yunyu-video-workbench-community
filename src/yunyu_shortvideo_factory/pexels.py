"""Pexels stock-video search and download (optional).

Only an explicit API key enables this module.  Requests are made through the
project's hardened outbound session, redirects stay disabled and downloads are
bounded in size.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from uuid import uuid4

import requests

from .network_safety import safe_outbound_session
from .path_safety import safe_directory
from .settings import load_settings

API_ROOT = "https://api.pexels.com/videos/search"
MAX_DOWNLOAD_BYTES = 320 * 1024 * 1024


class PexelsError(RuntimeError):
    pass


def api_key() -> str:
    try:
        settings = load_settings()
    except Exception:
        settings = {}
    return str(os.getenv("PEXELS_API_KEY") or settings.get("pexels_api_key") or "").strip()


def pexels_status() -> dict:
    return {
        "configured": bool(api_key()),
        "source": "env" if os.getenv("PEXELS_API_KEY", "").strip() else ("settings" if api_key() else ""),
        "note": "在设置页填写 Pexels API Key 后即可按关键词搜索竖屏素材。" if not api_key() else "Pexels 已配置。",
    }


def search_videos(query: str, *, per_page: int = 12, page: int = 1) -> dict:
    key = api_key()
    if not key:
        raise PexelsError("未配置 PEXELS_API_KEY，无法搜索 Pexels 素材。")
    text = str(query or "").strip()
    if not text:
        raise PexelsError("请输入素材关键词。")
    params = {
        "query": text[:120],
        "per_page": max(1, min(int(per_page or 12), 30)),
        "page": max(1, int(page or 1)),
        "orientation": "portrait",
        "size": "medium",
    }
    with safe_outbound_session() as session:
        response = session.get(
            API_ROOT,
            params=params,
            headers={"Authorization": key, "Accept": "application/json"},
            timeout=(12, 40),
            allow_redirects=False,
        )
    if response.status_code == 401:
        raise PexelsError("Pexels API Key 无效或已过期。")
    if response.status_code == 429:
        raise PexelsError("Pexels 请求过于频繁，请稍后再试。")
    if response.status_code >= 400:
        raise PexelsError(f"Pexels 搜索失败（HTTP {response.status_code}）。")
    try:
        payload = response.json()
    except ValueError as exc:
        raise PexelsError("Pexels 返回了无法解析的内容。") from exc
    items: list[dict] = []
    for video in payload.get("videos", []) or []:
        file_row = _pick_file(video.get("video_files") or [])
        if not file_row:
            continue
        items.append(
            {
                "id": video.get("id"),
                "duration": video.get("duration"),
                "width": video.get("width"),
                "height": video.get("height"),
                "url": video.get("url"),
                "image": video.get("image"),
                "author": (video.get("user") or {}).get("name", ""),
                "download_url": file_row.get("link", ""),
                "file_width": file_row.get("width"),
                "file_height": file_row.get("height"),
                "fps": file_row.get("fps"),
                "quality": file_row.get("quality"),
            }
        )
    return {"query": text, "page": params["page"], "total_results": payload.get("total_results", 0), "items": items}


def _pick_file(files: list[dict]) -> dict | None:
    usable = [item for item in files if str(item.get("link") or "").startswith("https://")]
    if not usable:
        return None
    portrait = [item for item in usable if int(item.get("height") or 0) >= int(item.get("width") or 1)]
    pool = portrait or usable
    pool.sort(key=lambda item: abs(int(item.get("width") or 0) - 1080) + abs(int(item.get("height") or 0) - 1920))
    return pool[0]


def download_video(item: dict, target_dir: Path) -> Path:
    link = str(item.get("download_url") or item.get("link") or "").strip()
    if not link.startswith("https://"):
        raise PexelsError("素材下载地址无效。")
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    base = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "_", str(item.get("query") or "pexels"))[:40] or "pexels"
    name = f"pexels_{base}_{item.get('id') or uuid4().hex[:8]}.mp4"
    target = target_dir / name
    if target.exists():
        return target
    temporary = target_dir / f".{target.stem}.{uuid4().hex}.part"
    total = 0
    try:
        with safe_outbound_session() as session:
            with session.get(link, stream=True, timeout=(12, 90), allow_redirects=False) as response:
                if response.status_code >= 400:
                    raise PexelsError(f"素材下载失败（HTTP {response.status_code}）。")
                with temporary.open("wb") as output:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > MAX_DOWNLOAD_BYTES:
                            raise PexelsError("素材超过 320MB 下载上限。")
                        output.write(chunk)
        if total <= 0:
            raise PexelsError("下载的素材为空。")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def download_to_library(item: dict, category: str, video_library_dir: Path) -> dict:
    root = Path(video_library_dir)
    safe_category = re.sub(r"[\\/:*?\"<>|]+", "", str(category or "Pexels素材")).strip() or "Pexels素材"
    target_dir = safe_directory(root / safe_category, root)
    if not target_dir:
        raise PexelsError("Pexels 素材目录不在素材库内。")
    path = download_video(item, target_dir)
    return {"path": str(path), "name": path.name, "category": safe_category, "size": path.stat().st_size}
