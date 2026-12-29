"""Extract reference speech from a local upload or a supported share link."""

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO
from urllib.parse import urlsplit

import requests
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from . import models
from .config import SettingsStore, upload_filename
from .db import Database
from .processes import media_binary, tool_environment

MAX_MEDIA_BYTES = 256 * 1024 * 1024
_SHARE_LIMIT = 64 * 1024
_CHUNK = 256 * 1024
_SUFFIXES = frozenset({
    ".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mpeg", ".mpg", ".flv",
    ".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aif", ".aiff",
})
_FORMATS = "mov,matroska,webm,avi,mpeg,flv,wav,mp3,aac,flac,ogg,aiff"
_PLATFORMS = ("douyin.com", "iesdouyin.com", "xiaohongshu.com", "xhslink.com", "bilibili.com", "b23.tv")
_URL = re.compile(r"""https?://[^\s<>"'‘’“”【】（）。，、！？；]+""", re.I)
_LOCAL_HINT = "请直接拖入本地对标视频或音频文件，使用本机 Whisper 转写。"


class ShareRequest(BaseModel):
    url_or_text: str = Field(min_length=1, max_length=16384)


class ReferenceText(BaseModel):
    text: str


def extract_share_url(url_or_text: str) -> str:
    for match in _URL.finditer(url_or_text):
        url = match.group().rstrip(".,;!?)]}")
        try:
            parts = urlsplit(url)
            host = parts.hostname or ""
            if parts.username is not None or parts.password is not None or parts.port not in (None, 80, 443):
                continue
        except ValueError:
            continue
        if any(host == domain or host.endswith("." + domain) for domain in _PLATFORMS):
            return url
    raise ValueError("未识别到抖音、小红书或 B 站分享链接。" + _LOCAL_HINT)


def _response_chunks(response, limit: int, deadline: float):
    if not 200 <= response.status_code < 300:
        raise ValueError("链接解析或媒体下载受限。" + _LOCAL_HINT)
    size = 0
    for chunk in response.iter_content(_CHUNK):
        size += len(chunk)
        if size > limit or time.monotonic() > deadline:
            raise ValueError("解析响应或媒体下载超出大小或时间限制。" + _LOCAL_HINT)
        yield chunk


def _parser_download(url: str, parser: dict, source: Path) -> None:
    # Keep the parser credential on the configured URL, even if it redirects.
    headers = {"Authorization": f"Bearer {parser['api_key']}"} if parser["api_key"] else {}
    deadline = time.monotonic() + 120
    try:
        with requests.post(parser["base_url"], json={"url": url}, headers=headers,
                           timeout=(8, 25), stream=True, allow_redirects=False) as response:
            payload = json.loads(b"".join(_response_chunks(response, _SHARE_LIMIT, deadline)))
        media_url = next((payload.get(k) for k in ("media_url", "audio_url", "video_url", "url")
                          if isinstance(payload, dict) and isinstance(payload.get(k), str)), "")
        parts = urlsplit(media_url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
            raise ValueError
        with requests.get(media_url, stream=True, timeout=(8, 25)) as media, source.open("wb") as output:
            output.writelines(_response_chunks(media, MAX_MEDIA_BYTES, deadline))
    except (requests.RequestException, ValueError, UnicodeError, RecursionError):
        raise ValueError("解析服务未能取得媒体，请检查解析接口或平台访问限制。" + _LOCAL_HINT) from None


def _download_link(url: str, parser: dict, source: Path) -> None:
    if parser["base_url"]:
        _parser_download(url, parser, source)
    else:
        binary = shutil.which("yt-dlp")
        if not binary:
            raise ValueError("未配置分享链接解析接口，且本机未找到 yt-dlp。" + _LOCAL_HINT)
        try:
            subprocess.run([
                binary, "--ignore-config", "--no-playlist", "--no-cache-dir", "--quiet",
                "--no-warnings", "--retries", "0", "--fragment-retries", "0", "--socket-timeout", "15",
                "--max-filesize", str(MAX_MEDIA_BYTES), "-f", "bestaudio/best",
                "-o", str(source), "--", url,
            ], env=tool_environment(), cwd=source.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, check=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            raise ValueError("链接拉取失败或超时，平台可能要求登录或验证。" + _LOCAL_HINT) from None
    if not source.is_file() or not 0 < source.stat().st_size <= MAX_MEDIA_BYTES:
        raise ValueError("链接未返回大小允许的有效媒体。" + _LOCAL_HINT)


def _transcribe(data_dir: Path, source: Path, *, from_link: bool) -> str:
    wav = source.with_name("reference.wav")
    try:
        subprocess.run([
            media_binary("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error",
            "-protocol_whitelist", "file", "-format_whitelist", _FORMATS,
            "-i", str(source), "-map", "0:a:0", "-vn", "-ar", "16000", "-ac", "1",
            "-c:a", "pcm_s16le", "-fs", str(MAX_MEDIA_BYTES), str(wav),
        ], env=tool_environment(), cwd=source.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            check=True, timeout=180)
    except (OSError, subprocess.SubprocessError):
        hint = "无法提取音轨，请检查文件是否含有效音轨，以及本机 ffmpeg 是否可用。"
        if from_link:
            hint += "链接可能返回了登录页面。" + _LOCAL_HINT
        raise ValueError(hint) from None
    if wav.stat().st_size >= MAX_MEDIA_BYTES:
        raise ValueError("解码后的音轨超过大小限制，请截取所需片段后重试。")
    try:
        text = models.transcribe_reference(data_dir, wav, language="zh").strip()
    except (OSError, ValueError, RuntimeError):
        raise ValueError("本机 Whisper 转写失败，请检查模型文件和可用内存。") from None
    if not text:
        raise ValueError("未识别到口播，请检查人声是否清晰。")
    return text


def extract_reference(data_dir: Path, *, upload: BinaryIO | None = None, filename: str | None = None,
                      share: str = "", parser: dict | None = None) -> ReferenceText:
    with TemporaryDirectory(prefix="studio-reference-") as folder:
        if upload is None:
            source = Path(folder) / "download.media"
            _download_link(extract_share_url(share), parser or {"base_url": ""}, source)
        else:
            name = upload_filename(filename, _SUFFIXES)
            source = Path(folder) / ("upload" + Path(name).suffix.lower())
            with source.open("wb") as output:
                while chunk := upload.read(_CHUNK):
                    if output.tell() + len(chunk) > MAX_MEDIA_BYTES:
                        raise HTTPException(413, "参考媒体超过大小限制。")
                    output.write(chunk)
            if not source.stat().st_size:
                raise ValueError("参考媒体文件为空。")
        return ReferenceText(text=_transcribe(data_dir, source, from_link=upload is None))


async def _bounded_body(request: Request, limit: int):
    size = 0
    declared_size = request.headers.get("content-length", "")
    if declared_size.isdecimal() and int(declared_size) > limit:
        raise HTTPException(413, "参考素材请求超过大小限制。")
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(413, "参考素材请求超过大小限制。")
        yield chunk


def build_reference_router(db: Database, settings: SettingsStore) -> APIRouter:
    router = APIRouter(tags=["文案工坊"])
    body = {"required": True, "content": {
        "application/json": {"schema": ShareRequest.model_json_schema()},
        "multipart/form-data": {"schema": {"type": "object", "required": ["file"], "properties": {
            "file": {"type": "string", "format": "binary", "description": "本地音频或视频，上限 256 MiB"},
        }}},
    }}

    @router.post("/api/copy/extract-reference", openapi_extra={"requestBody": body})
    async def reference(request: Request) -> ReferenceText:
        """本机转写上传媒体或分享链接。自定义解析器接收 POST {url} 并返回 {media_url}。"""
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type == "application/json":
            raw = b"".join([chunk async for chunk in _bounded_body(request, _SHARE_LIMIT)])
            try:
                share = ShareRequest.model_validate_json(raw)
            except ValidationError:
                raise HTTPException(400, "请提交包含 url_or_text 的分享链接。") from None
            from .workspaces import check_remote
            await run_in_threadpool(check_remote,db)
            return await run_in_threadpool(extract_reference, db.model_dir, share=share.url_or_text,
                                           parser=settings.private()["copy"]["link_parser"])
        if content_type != "multipart/form-data":
            raise HTTPException(415, "请提交 JSON 分享链接或 multipart/form-data 文件。")
        try:
            form = await MultiPartParser(request.headers, _bounded_body(request, MAX_MEDIA_BYTES + 65536),
                                         max_files=1, max_fields=0).parse()
        except MultiPartException:
            raise HTTPException(400, "请使用 file 字段上传一个本地视频或音频。") from None
        try:
            file = form.get("file")
            if not isinstance(file, UploadFile):
                raise HTTPException(400, "缺少参考媒体 file 文件。")
            return await run_in_threadpool(extract_reference, db.model_dir, upload=file.file, filename=file.filename)
        finally:
            await form.close()

    return router
