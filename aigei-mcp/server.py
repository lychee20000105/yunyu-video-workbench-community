#!/usr/bin/env python3
"""Aigei Open Platform (爱给开放平台) API v1 MCP server & CLI.

Zero third-party dependencies (Python 3.9+ stdlib).
Reads AIGEI_API_KEY from environment or sibling .env file on each request.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_URL = "https://www.aigei.com/open/api/v1"
ENV_PATH = Path(__file__).resolve().parent / ".env"
SERVER_INFO = {"name": "aigei", "version": "1.0.0"}
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

IMAGE_UPLOAD_EXTS = {".jpg", ".jpeg", ".png"}
AUDIO_UPLOAD_EXTS = {".mp3", ".wav"}
MAX_IMAGE_UPLOAD_BYTES = 4 * 1024 * 1024
MAX_AUDIO_UPLOAD_BYTES = 10 * 1024 * 1024

COST_WARNING = "部分预览和下载会扣除铜币。请先查询报价并取得使用者明确授权。"


class AigeiError(Exception):
    """Structured API or local validation error."""

    def __init__(self, message: str, detail: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


def load_api_key(env_path: Path = ENV_PATH) -> str:
    """Return AIGEI_API_KEY from process env, falling back to sibling .env."""
    env_key = os.environ.get("AIGEI_API_KEY", "").strip()
    if env_key:
        return env_key
    if not env_path.is_file():
        return ""
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() != "AIGEI_API_KEY":
            continue
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        return v.strip()
    return ""


def _redact(text: str, secret: str) -> str:
    return text.replace(secret, "***") if secret else text


def _build_multipart_file(file_path: Path) -> tuple[bytes, str]:
    if not file_path.is_file():
        raise AigeiError(f"参考文件不存在: {file_path}")
    ext = file_path.suffix.lower()
    size = file_path.stat().st_size
    if ext in IMAGE_UPLOAD_EXTS:
        if size > MAX_IMAGE_UPLOAD_BYTES:
            raise AigeiError("图片参考文件不能超过 4 MiB")
    elif ext in AUDIO_UPLOAD_EXTS:
        if size > MAX_AUDIO_UPLOAD_BYTES:
            raise AigeiError("音频参考文件不能超过 10 MiB")
    else:
        raise AigeiError("仅支持上传 JPEG/PNG（≤4 MiB）或 MP3/WAV（≤10 MiB）参考素材")

    boundary = f"----AigeiBoundary{uuid.uuid4().hex}"
    safe_name = re.sub(r'["\r\n\\]', "_", file_path.name)
    ctype = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
    raw = file_path.read_bytes()
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
        f"Content-Type: {ctype}\r\n\r\n"
    ).encode("utf-8")
    footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return header + raw + footer, f"multipart/form-data; boundary={boundary}"


def api_request(
    method: str,
    path: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    upload_path: Optional[Path] = None,
    timeout: int = 90,
) -> Dict[str, Any]:
    api_key = load_api_key()
    if not api_key:
        raise AigeiError(
            f"未配置 AIGEI_API_KEY。请在 {ENV_PATH} 中填入 AIGEI_API_KEY=<你的密钥> "
            "（或设置环境变量 AIGEI_API_KEY），保存后立即生效，无需重启。"
        )

    url = f"{BASE_URL}{path}"
    if params:
        clean_params = {k: v for k, v in params.items() if v is not None}
        if clean_params:
            url = f"{url}?{urllib.parse.urlencode(clean_params)}"

    headers: Dict[str, str] = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "User-Agent": "aigei-mcp/1.0",
    }
    data: Optional[bytes] = None
    if upload_path is not None:
        data, content_type = _build_multipart_file(upload_path)
        headers["Content-Type"] = content_type
    elif json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        err_text = _redact(e.read().decode("utf-8", errors="replace"), api_key)
        try:
            err_json = json.loads(err_text)
        except json.JSONDecodeError:
            raise AigeiError(f"HTTP {e.code}: {err_text[:400]}") from None
        code = err_json.get("code", "")
        msg = err_json.get("message", err_text[:200])
        req_id = err_json.get("requestId")
        raise AigeiError(
            f"爱给接口错误 (HTTP {e.code}, code={code}, requestId={req_id}): {msg}",
            detail=err_json,
        ) from None
    except urllib.error.URLError as e:
        raise AigeiError(f"网络请求失败: {_redact(str(e.reason), api_key)}") from None
    except TimeoutError:
        raise AigeiError(f"请求超时 ({timeout}s): {path}") from None

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError:
        raise AigeiError(f"响应不是有效 JSON: {raw_body[:300]}") from None

    if str(payload.get("code")) != "10001":
        code = payload.get("code")
        msg = payload.get("message", "Unknown error")
        req_id = payload.get("requestId")
        raise AigeiError(
            f"爱给业务错误 (code={code}, requestId={req_id}): {msg}",
            detail=payload,
        )
    return payload


def download_to_file(
    url: str,
    save_path: str,
    *,
    default_stem: str,
    ext: Optional[str] = None,
    timeout: int = 300,
) -> Dict[str, Any]:
    if not url or not url.startswith(("https://", "http://")):
        raise AigeiError("下载链接缺失或协议无效")

    expanded = os.path.expanduser(save_path)
    target = Path(expanded)
    is_dir_hint = save_path.endswith(("/", os.sep)) or target.is_dir()
    if is_dir_hint:
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", default_stem)[:48] or "aigei_asset"
        clean_ext = re.sub(r"[^A-Za-z0-9]+", "", ext or "")
        filename = f"{safe_stem}.{clean_ext}" if clean_ext else safe_stem
        target = target / filename

    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.part")
    total = 0
    req = urllib.request.Request(url, headers={"User-Agent": "aigei-mcp/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, part.open("wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)
                total += len(chunk)
        os.replace(part, target)
    except Exception as e:
        if part.exists():
            part.unlink(missing_ok=True)
        raise AigeiError(f"文件下载落盘失败: {e}") from None

    return {"savedFile": str(target.resolve()), "savedBytes": total}


def _require_str(args: Dict[str, Any], field: str) -> str:
    val = args.get(field)
    if not isinstance(val, str) or not val.strip():
        raise AigeiError(f"缺少必填字符串参数: {field}")
    return val.strip()


def _handle_search(endpoint: str, args: Dict[str, Any]) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "keyword": _require_str(args, "keyword"),
        "cat": _require_str(args, "cat"),
    }
    if args.get("pageNumber") is not None:
        body["pageNumber"] = int(args["pageNumber"])
    if isinstance(args.get("condition"), dict) and args["condition"]:
        body["condition"] = args["condition"]
    return api_request("POST", endpoint, json_body=body)


def _handle_detail(endpoint: str, args: Dict[str, Any]) -> Dict[str, Any]:
    return api_request("GET", endpoint, params={"itemId": _require_str(args, "itemId")})


def _handle_download(endpoint: str, args: Dict[str, Any], *, is_preview: bool) -> Dict[str, Any]:
    file_id = _require_str(args, "fileId")
    params: Dict[str, Any] = {"fileId": file_id}
    if is_preview and args.get("imageSize"):
        params["imageSize"] = str(args["imageSize"]).strip()

    payload = api_request("GET", endpoint, params=params)
    save_path = args.get("savePath")
    if isinstance(save_path, str) and save_path.strip():
        data = payload.get("data") or {}
        file_obj = data if is_preview else (data.get("file") or {})
        url = file_obj.get("fileDownloadUrl")
        ext = file_obj.get("fileExtName")
        payload["localFile"] = download_to_file(
            url, save_path.strip(), default_stem=file_id[:16], ext=ext
        )
    return payload


def _handle_similar(endpoint: str, args: Dict[str, Any]) -> Dict[str, Any]:
    item_id = (args.get("itemId") or "").strip() if isinstance(args.get("itemId"), str) else ""
    file_url = (args.get("fileUrl") or "").strip() if isinstance(args.get("fileUrl"), str) else ""
    file_path = (args.get("filePath") or "").strip() if isinstance(args.get("filePath"), str) else ""

    if sum(bool(x) for x in (item_id, file_url, file_path)) != 1:
        raise AigeiError("itemId、fileUrl、filePath 三者必须且只能提供一个")

    body: Dict[str, Any] = {}
    if file_path:
        up = api_request(
            "POST", "/reference/upload", upload_path=Path(os.path.expanduser(file_path))
        )
        uploaded_name = (up.get("data") or {}).get("fileName")
        if not uploaded_name:
            raise AigeiError("上传参考素材成功但未返回 fileName")
        body["fileUrl"] = uploaded_name
    elif item_id:
        body["itemId"] = item_id
    else:
        body["fileUrl"] = file_url

    if args.get("cat"):
        body["cat"] = str(args["cat"]).strip()
    if args.get("pageNumber") is not None:
        body["pageNumber"] = int(args["pageNumber"])

    return api_request("POST", endpoint, json_body=body)


def _handle_reference_upload(args: Dict[str, Any]) -> Dict[str, Any]:
    file_path = Path(os.path.expanduser(_require_str(args, "filePath")))
    return api_request("POST", "/reference/upload", upload_path=file_path)


TOOLS: List[Dict[str, Any]] = [
    {
        "name": "aigei_user_info",
        "description": "查询当前爱给账号的基本信息、会员等级/到期日及铜币余额（免费调用）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "aigei_audio_search",
        "description": (
            "按关键词搜索爱给音效或配乐（免费调用，消耗查询额度）。"
            "返回 itemId、规格及各版本 downloadFund 报价。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "搜索关键词（1-200字）"},
                "cat": {
                    "type": "string",
                    "enum": ["sound", "music"],
                    "description": "sound=音效，music=配乐",
                },
                "pageNumber": {"type": "integer", "minimum": 1, "default": 1},
                "condition": {
                    "type": "object",
                    "description": (
                        "可选筛选条件：{fileCommon: {fileSizeMbMin, fileSizeMbMax, "
                        "fileExtNameIn('mp3,wav,ogg,wma,flac')}, fileAudio: "
                        "{audioDurationSecondsMin, audioDurationSecondsMax, "
                        "audioSampleRateKHzMin(22|44), audioBitRateKbpsMin(64|128|320|1411|2116|4608), "
                        "audioChannelEq('mono'|'stereo')}}"
                    ),
                },
            },
            "required": ["keyword", "cat"],
        },
    },
    {
        "name": "aigei_audio_detail",
        "description": "按已知 itemId 查询单个音频素材的详情与最新报价（免费调用）。",
        "inputSchema": {
            "type": "object",
            "properties": {"itemId": {"type": "string", "description": "搜索结果中的资源编号 itemId"}},
            "required": ["itemId"],
        },
    },
    {
        "name": "aigei_audio_download",
        "description": f"根据 fileId 获取音频正式下载链接，可选直接保存到 savePath。{COST_WARNING}",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fileId": {"type": "string", "description": "搜索/详情 fileList 中的正式 fileId"},
                "savePath": {"type": "string", "description": "可选：直接下载到本地文件路径或目录（以 / 结尾则自动命名）"},
            },
            "required": ["fileId"],
        },
    },
    {
        "name": "aigei_audio_similar_search",
        "description": (
            "以声搜声：按爱给音频 itemId、已上传临时文件名 fileUrl，或本地音频路径 filePath（自动上传）查找相似音效/配乐（免费调用）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "itemId": {"type": "string", "description": "站内参考音频 itemId（与 fileUrl/filePath 三选一）"},
                "fileUrl": {"type": "string", "description": "上传参考素材返回的 data.fileName（三选一）"},
                "filePath": {"type": "string", "description": "本地 MP3/WAV 文件路径，≤10 MiB，自动先上传再搜索（三选一）"},
                "cat": {"type": "string", "enum": ["sound", "music"], "description": "可选分类过滤"},
                "pageNumber": {"type": "integer", "minimum": 1, "default": 1},
            },
        },
    },
    {
        "name": "aigei_image_search",
        "description": "按关键词搜索爱给图片素材（免费调用，消耗查询额度）。返回规格、预览图及 downloadFund 报价。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "搜索关键词（1-200字）"},
                "cat": {
                    "type": "string",
                    "enum": ["image", "imageElement", "imageBg", "imageIcon", "imageGif"],
                    "description": "image=全部图片, imageElement=元素, imageBg=背景, imageIcon=图标, imageGif=动图",
                },
                "pageNumber": {"type": "integer", "minimum": 1, "default": 1},
                "condition": {
                    "type": "object",
                    "description": (
                        "可选筛选条件：{fileCommon: {fileSizeMbMin, fileSizeMbMax, "
                        "fileExtNameIn('psd,cdr,ai,jpg,png,bmp,gif,eps,ico,jpeg,svg')}, "
                        "fileImage: {imageWidthPxMin, imageWidthPxMax, "
                        "imageLayoutEq('landscape'|'portrait'|'square'), "
                        "imageColorIn('red,yellow,green,blue,cyan,white,black,orange,gray,pink,purple,brown')}}"
                    ),
                },
            },
            "required": ["keyword", "cat"],
        },
    },
    {
        "name": "aigei_image_detail",
        "description": "按已知 itemId 查询单个图片素材的详情、预览列表与最新报价（免费调用）。",
        "inputSchema": {
            "type": "object",
            "properties": {"itemId": {"type": "string", "description": "搜索结果中的资源编号 itemId"}},
            "required": ["itemId"],
        },
    },
    {
        "name": "aigei_image_download",
        "description": f"根据 fileId 获取图片正式文件下载链接，可选直接保存到 savePath。{COST_WARNING}",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fileId": {"type": "string", "description": "搜索/详情 fileList 中的正式 fileId"},
                "savePath": {"type": "string", "description": "可选：直接下载到本地文件路径或目录"},
            },
            "required": ["fileId"],
        },
    },
    {
        "name": "aigei_image_preview_download",
        "description": f"获取图片水印预览图链接（mini/middle/large 分别计价），可选保存到 savePath。{COST_WARNING}",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fileId": {"type": "string", "description": "prevImageList 中的预览 fileId"},
                "imageSize": {
                    "type": "string",
                    "enum": ["mini", "middle", "large"],
                    "default": "mini",
                    "description": "预览尺寸档位（缺省 mini）",
                },
                "savePath": {"type": "string", "description": "可选：直接下载到本地文件路径或目录"},
            },
            "required": ["fileId"],
        },
    },
    {
        "name": "aigei_image_similar_search",
        "description": (
            "以图搜图：按爱给图片 itemId、已上传临时文件名 fileUrl，或本地图片路径 filePath（自动上传）查找相似图片（免费调用）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "itemId": {"type": "string", "description": "站内参考图片 itemId（与 fileUrl/filePath 三选一）"},
                "fileUrl": {"type": "string", "description": "上传参考素材返回的 data.fileName（三选一）"},
                "filePath": {"type": "string", "description": "本地 JPEG/PNG 文件路径，≤4 MiB，自动先上传再搜索（三选一）"},
                "cat": {
                    "type": "string",
                    "enum": ["image", "imageElement", "imageBg", "imageIcon", "imageGif"],
                    "description": "可选分类过滤",
                },
                "pageNumber": {"type": "integer", "minimum": 1, "default": 1},
            },
        },
    },
    {
        "name": "aigei_video_search",
        "description": "按关键词搜索爱给视频素材（免费调用，消耗查询额度）。返回分辨率、时长、预览列表及 downloadFund 报价。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "搜索关键词（1-200字）"},
                "cat": {
                    "type": "string",
                    "enum": [
                        "video",
                        "videoFootage",
                        "videoEffect",
                        "videoBg",
                        "videoShort",
                        "videoCreative",
                        "videoVr",
                    ],
                    "description": (
                        "video=全部视频, videoFootage=高清实拍, videoEffect=后期特效, "
                        "videoBg=舞台背景, videoShort=短视频, videoCreative=创意片库, videoVr=VR视频"
                    ),
                },
                "pageNumber": {"type": "integer", "minimum": 1, "default": 1},
                "condition": {
                    "type": "object",
                    "description": (
                        "可选筛选条件：{fileCommon: {fileSizeMbMin, fileSizeMbMax, "
                        "fileExtNameIn('mp4,mov,flv,mkv,avi')}, fileVideo: "
                        "{videoDurationSecondsMin, videoDurationSecondsMax, "
                        "videoWidthPxMin, videoWidthPxMax, "
                        "videoLayoutEq('landscape'|'portrait'|'square'|'9_16'|'3_4'|'1_1'|'4_3'|'3_2'|'16_9'|'2_1'|'235:1')}}"
                    ),
                },
            },
            "required": ["keyword", "cat"],
        },
    },
    {
        "name": "aigei_video_detail",
        "description": "按已知 itemId 查询单个视频素材的详情、预览列表与最新报价（免费调用）。",
        "inputSchema": {
            "type": "object",
            "properties": {"itemId": {"type": "string", "description": "搜索结果中的资源编号 itemId"}},
            "required": ["itemId"],
        },
    },
    {
        "name": "aigei_video_download",
        "description": f"根据 fileId 获取视频正式文件下载链接，可选直接保存到 savePath。{COST_WARNING}",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fileId": {"type": "string", "description": "搜索/详情 fileList 中的正式 fileId"},
                "savePath": {"type": "string", "description": "可选：直接下载到本地文件路径或目录"},
            },
            "required": ["fileId"],
        },
    },
    {
        "name": "aigei_video_preview_download",
        "description": (
            f"获取视频试看（取自 prevVideoList，不传 imageSize）或视频预览图（取自 prevImageList，可传 imageSize）链接。{COST_WARNING}"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "fileId": {"type": "string", "description": "prevVideoList 或 prevImageList 中的预览 fileId"},
                "imageSize": {
                    "type": "string",
                    "enum": ["mini", "middle", "large"],
                    "description": "仅下载视频预览图时传入；下载预览视频时不传",
                },
                "savePath": {"type": "string", "description": "可选：直接下载到本地文件路径或目录"},
            },
            "required": ["fileId"],
        },
    },
    {
        "name": "aigei_reference_upload",
        "description": (
            "上传本地参考音频（MP3/WAV ≤10 MiB）或参考图片（JPEG/PNG ≤4 MiB），"
            "返回 data.fileName 供以声搜声/以图搜图使用（免费调用）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"filePath": {"type": "string", "description": "本地参考文件路径"}},
            "required": ["filePath"],
        },
    },
]


def call_tool(name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    params = args if isinstance(args, dict) else {}
    if name == "aigei_user_info":
        return api_request("GET", "/user/info")
    if name == "aigei_audio_search":
        return _handle_search("/audio/search", params)
    if name == "aigei_audio_detail":
        return _handle_detail("/audio/detail", params)
    if name == "aigei_audio_download":
        return _handle_download("/audio/download", params, is_preview=False)
    if name == "aigei_audio_similar_search":
        return _handle_similar("/audio/similar-search", params)
    if name == "aigei_image_search":
        return _handle_search("/image/search", params)
    if name == "aigei_image_detail":
        return _handle_detail("/image/detail", params)
    if name == "aigei_image_download":
        return _handle_download("/image/download", params, is_preview=False)
    if name == "aigei_image_preview_download":
        return _handle_download("/image/preview-download", params, is_preview=True)
    if name == "aigei_image_similar_search":
        return _handle_similar("/image/similar-search", params)
    if name == "aigei_video_search":
        return _handle_search("/video/search", params)
    if name == "aigei_video_detail":
        return _handle_detail("/video/detail", params)
    if name == "aigei_video_download":
        return _handle_download("/video/download", params, is_preview=False)
    if name == "aigei_video_preview_download":
        return _handle_download("/video/preview-download", params, is_preview=True)
    if name == "aigei_reference_upload":
        return _handle_reference_upload(params)
    raise AigeiError(f"未知工具: {name}")


def _write_rpc(msg: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle_rpc_message(msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if req_id is None:
        return None

    if method == "initialize":
        req_ver = params.get("protocolVersion")
        ver = req_ver if isinstance(req_ver, str) and req_ver else DEFAULT_PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": ver,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        try:
            res = call_tool(tool_name, tool_args)
            text = json.dumps(res, ensure_ascii=False, indent=2)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}], "isError": False},
            }
        except AigeiError as e:
            body: Dict[str, Any] = {"error": e.message}
            if e.detail is not None:
                body["detail"] = e.detail
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False, indent=2)}],
                    "isError": True,
                },
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"内部错误: {e}"}],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_mcp() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            _write_rpc(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {e}"}}
            )
            continue
        resp = handle_rpc_message(msg)
        if resp is not None:
            _write_rpc(resp)


def main(argv: List[str]) -> int:
    if not argv:
        serve_mcp()
        return 0
    if argv[0] in ("-h", "--help", "--list"):
        for t in TOOLS:
            print(f"{t['name']}: {t['description']}")
        return 0
    tool_name = argv[0]
    raw_args = argv[1] if len(argv) > 1 else "{}"
    try:
        parsed_args = json.loads(raw_args)
    except json.JSONDecodeError as e:
        print(f"参数 JSON 解析失败: {e}", file=sys.stderr)
        return 2
    try:
        res = call_tool(tool_name, parsed_args)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except AigeiError as e:
        out: Dict[str, Any] = {"error": e.message}
        if e.detail is not None:
            out["detail"] = e.detail
        print(json.dumps(out, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
