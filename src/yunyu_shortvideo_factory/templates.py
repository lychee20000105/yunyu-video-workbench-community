import base64
import hashlib
import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .paths import ASSET_DIR, DATA_DIR
from .path_safety import safe_directory, safe_file


TEMPLATE_TYPES = {"voice", "copy", "editing", "video", "subtitle", "compose"}
TEMPLATE_STORE_PATH = DATA_DIR / "templates.json"
TEMPLATE_ASSET_DIR = DATA_DIR / "template_assets"
BUILTIN_TEMPLATE_ASSET_DIR = ASSET_DIR / "template_previews"
_TEMPLATE_LOCK = threading.RLock()
TEMPLATE_BUNDLE_FORMAT = "yunyu-template-bundle"
TEMPLATE_BUNDLE_VERSION = 1
MAX_TEMPLATE_IMPORT_BYTES = 50 * 1024 * 1024
MAX_TEMPLATE_BUNDLE_ITEMS = 50
MAX_TEMPLATE_PREVIEW_BYTES = 24 * 1024 * 1024


def _synchronized_template_write(func):
    def wrapped(*args, **kwargs):
        with _TEMPLATE_LOCK:
            return func(*args, **kwargs)

    return wrapped


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


BUILTIN_TEMPLATES: list[dict] = [
    {
        "id": "copy-photography-ip",
        "type": "copy",
        "name": "摄影主理人 IP 口播",
        "description": "从真实经历和专业判断出发，建立县城摄影主理人的可信形象。",
        "tags": ["摄影", "IP", "口播"],
        "source": "builtin",
        "builtin": True,
        "payload": {
            "prompt": "以摄影主理人的真实经历为核心，先锁定人物、地点和事件事实。开头提出一个具体争议或反常识判断，中段用一次真实工作细节解释，结尾留下可讨论的问题。句子短、口语化，不编造客户案例和数据。",
            "example": "县城摄影店最怕的，不是客人少，而是老板觉得自己已经不用学了。",
        },
    },
    {
        "id": "copy-county-startup",
        "type": "copy",
        "name": "县城创业故事",
        "description": "把创业选择、困难和行动写成有真实时间线的口播。",
        "tags": ["创业", "县城", "故事"],
        "source": "builtin",
        "builtin": True,
        "payload": {
            "prompt": "围绕县城创业的一个具体选择展开。开头直接给出当时的矛盾，中段按发生顺序写行动、代价和变化，避免励志口号，结尾给同处境的人一个可执行建议。",
            "example": "二十岁在县城开工作室，最难的不是租房和买设备，是别人都劝你先找份稳定工作。",
        },
    },
    {
        "id": "copy-local-shop",
        "type": "copy",
        "name": "本地商家探店",
        "description": "围绕到店体验、产品细节和老板特点写可拍、可验证的探店口播。",
        "tags": ["探店", "本地商家", "到店"],
        "source": "builtin",
        "builtin": True,
        "payload": {
            "prompt": "先写一个到店后能直接看到或尝到的细节，再解释它为什么值得注意。只使用用户提供的门店、产品、价格和人物事实，不写统一模板式夸赞，结尾引导用户分享真实体验。",
            "example": "我进门先注意到的不是蛋糕有多大，而是每一块水果都单独处理过。",
        },
    },
    {
        "id": "copy-event-story",
        "type": "copy",
        "name": "活动跟拍故事",
        "description": "适合婚礼、生日宴、宝宝宴、求婚和订婚等事件记录。",
        "tags": ["跟拍", "婚礼", "活动"],
        "source": "builtin",
        "builtin": True,
        "payload": {
            "prompt": "从现场一个容易被忽略但有情绪的瞬间开场，交代人物关系和事件进程，重点写动作和细节，不替当事人编造内心独白。结尾回到记录的意义。",
            "example": "仪式开始前，最先红眼睛的不是新娘，是一直在门口招呼客人的爸爸。",
        },
    },
    {
        "id": "copy-product-seeding",
        "type": "copy",
        "name": "产品种草说明",
        "description": "用使用场景、细节和取舍代替空泛卖点。",
        "tags": ["产品", "种草", "卖点"],
        "source": "builtin",
        "builtin": True,
        "payload": {
            "prompt": "从具体使用场景开始，依次说明一个核心优点、一个可验证细节和一个适用人群。不得编造功效、销量或用户评价，结尾说明不适合谁，增强可信度。",
            "example": "如果你买蛋糕最怕甜腻，这一款先别看造型，先看它奶油和水果的比例。",
        },
    },
    {
        "id": "copy-practical-teaching",
        "type": "copy",
        "name": "实用知识教学",
        "description": "适合手机摄影、短视频运营和县城商家 AI 办公教学。",
        "tags": ["教学", "知识", "步骤"],
        "source": "builtin",
        "builtin": True,
        "payload": {
            "prompt": "只解决一个具体问题。开头说明常见错误，中段给出不超过三个可执行动作，每个动作说明什么时候用，结尾提醒一个容易忽略的边界。避免堆术语。",
            "example": "手机拍人像总显脸大，先别急着开美颜，第一步是把镜头从脸前移开。",
        },
    },
    {
        "id": "editing-fast-talk",
        "type": "editing",
        "name": "快节奏口播",
        "description": "开头快速换镜，中段回到稳定信息节奏，适合观点和创业口播。",
        "tags": ["口播", "快切", "信息密度"],
        "source": "builtin",
        "builtin": True,
        "payload": {"hook_duration": 4.0, "hook_clip_duration": 0.55, "body_clip_min_duration": 1.6, "body_clip_max_duration": 2.7, "outro_padding": 0.3, "subtitle_font_size": 68, "subtitle_margin_v": 260, "storyboard": ["特写", "环境", "动作", "中景", "细节"]},
    },
    {
        "id": "editing-emotion-story",
        "type": "editing",
        "name": "情绪叙事",
        "description": "镜头停留更长，减少无意义快切，适合婚礼和人物故事。",
        "tags": ["叙事", "情绪", "跟拍"],
        "source": "builtin",
        "builtin": True,
        "payload": {"hook_duration": 2.5, "hook_clip_duration": 1.0, "body_clip_min_duration": 2.6, "body_clip_max_duration": 4.4, "outro_padding": 0.55, "subtitle_font_size": 64, "subtitle_margin_v": 280, "storyboard": ["情绪特写", "关系镜头", "现场动作", "环境留白"]},
    },
    {
        "id": "editing-shop-visit",
        "type": "editing",
        "name": "探店节奏",
        "description": "门头、环境、产品、老板和顾客反馈依次推进。",
        "tags": ["探店", "门店", "本地商家"],
        "source": "builtin",
        "builtin": True,
        "payload": {"hook_duration": 3.5, "hook_clip_duration": 0.7, "body_clip_min_duration": 1.8, "body_clip_max_duration": 3.0, "outro_padding": 0.35, "subtitle_font_size": 66, "subtitle_margin_v": 270, "storyboard": ["门头", "环境", "产品细节", "老板出镜", "顾客互动"]},
    },
    {
        "id": "editing-product-showcase",
        "type": "editing",
        "name": "产品展示",
        "description": "细节和使用过程优先，适合蛋糕、套餐和实体商品。",
        "tags": ["产品", "细节", "种草"],
        "source": "builtin",
        "builtin": True,
        "payload": {"hook_duration": 3.0, "hook_clip_duration": 0.65, "body_clip_min_duration": 1.7, "body_clip_max_duration": 2.8, "outro_padding": 0.4, "subtitle_font_size": 64, "subtitle_margin_v": 280, "storyboard": ["成品全景", "材质特写", "制作过程", "使用场景", "结果展示"]},
    },
    {
        "id": "editing-event-flash",
        "type": "editing",
        "name": "活动快闪",
        "description": "短镜头密集推进，适合活动花絮和现场氛围回顾。",
        "tags": ["活动", "快闪", "氛围"],
        "source": "builtin",
        "builtin": True,
        "payload": {"hook_duration": 5.0, "hook_clip_duration": 0.45, "body_clip_min_duration": 1.2, "body_clip_max_duration": 2.2, "outro_padding": 0.25, "subtitle_font_size": 66, "subtitle_margin_v": 250, "storyboard": ["场地", "人物入场", "关键动作", "表情", "全场"]},
    },
    {
        "id": "video-photography-story",
        "type": "video",
        "name": "摄影故事成片",
        "description": "人物口播配工作室、拍摄、沟通和成片展示的竖版模板。",
        "tags": ["摄影", "竖版", "故事"],
        "source": "builtin",
        "builtin": True,
        "payload": {"aspect_ratio": "9:16", "hook_duration": 4.0, "hook_clip_duration": 0.6, "body_clip_min_duration": 1.8, "body_clip_max_duration": 3.2, "storyboard": ["人物开场", "工作室环境", "拍摄过程", "客户互动", "成片收尾"]},
    },
    {
        "id": "video-shop-visit",
        "type": "video",
        "name": "本地探店成片",
        "description": "门头进入、环境建立、产品细节和人物互动的探店结构。",
        "tags": ["探店", "商家", "竖版"],
        "source": "builtin",
        "builtin": True,
        "payload": {"aspect_ratio": "9:16", "hook_duration": 3.5, "hook_clip_duration": 0.65, "body_clip_min_duration": 1.6, "body_clip_max_duration": 2.8, "storyboard": ["门头进入", "环境扫镜", "产品特写", "老板讲解", "到店提示"]},
    },
    {
        "id": "video-event-recap",
        "type": "video",
        "name": "活动回顾成片",
        "description": "从氛围到人物关系再到关键瞬间，适合婚礼、生日和宝宝宴。",
        "tags": ["活动", "回顾", "情绪"],
        "source": "builtin",
        "builtin": True,
        "payload": {"aspect_ratio": "9:16", "hook_duration": 2.5, "hook_clip_duration": 0.9, "body_clip_min_duration": 2.4, "body_clip_max_duration": 4.2, "storyboard": ["现场氛围", "主角出场", "家人互动", "关键仪式", "情绪收尾"]},
    },
    {
        "id": "video-product-detail",
        "type": "video",
        "name": "产品细节成片",
        "description": "全景建立、材质细节、制作过程和使用结果的产品结构。",
        "tags": ["产品", "展示", "竖版"],
        "source": "builtin",
        "builtin": True,
        "payload": {"aspect_ratio": "9:16", "hook_duration": 3.0, "hook_clip_duration": 0.55, "body_clip_min_duration": 1.5, "body_clip_max_duration": 2.6, "storyboard": ["成品全景", "材质细节", "制作动作", "使用场景", "品牌收尾"]},
    },
]


def list_templates(context: dict | None = None, template_type: str = "", include_pending: bool = False) -> list[dict]:
    context = context or {}
    owner_id = _owner_id(context)
    templates = [_decorate(dict(item), owner_id, context) for item in BUILTIN_TEMPLATES]
    user_templates = [_decorate(item, owner_id, context) for item in _load_user_templates()]
    if not _is_admin(context):
        user_templates = [item for item in user_templates if item.get("is_mine")]
    if not include_pending:
        user_templates = [item for item in user_templates if item.get("type") != "voice" or item.get("available")]
    templates.extend(user_templates)
    if template_type in TEMPLATE_TYPES:
        templates = [item for item in templates if item["type"] == template_type]
    return sorted(templates, key=lambda item: (item.get("source") != "builtin", str(item.get("created_at") or ""), item["name"]))


def get_template(template_id: str, context: dict | None = None) -> dict:
    template = next((item for item in list_templates(context) if item["id"] == template_id), None)
    if not template:
        raise ValueError("模板不存在。")
    return template


@_synchronized_template_write
def create_template(payload: dict, context: dict | None = None) -> dict:
    context = context or {}
    template_type = str(payload.get("type") or "").strip()
    if template_type not in TEMPLATE_TYPES:
        raise ValueError("模板类型不正确。")
    name = _clean_text(payload.get("name"), 60)
    if not name:
        raise ValueError("模板名称不能为空。")
    now = _now()
    template = {
        "id": f"tpl-{uuid4().hex[:12]}",
        "type": template_type,
        "name": name,
        "description": _clean_text(payload.get("description"), 240),
        "tags": _normalize_tags(payload.get("tags")),
        "source": "user",
        "builtin": False,
        "owner_id": _owner_id(context),
        "owner_name": _owner_name(context),
        "payload": _normalize_payload(template_type, payload.get("payload")),
        "preview_media": "",
        "created_at": now,
        "updated_at": now,
    }
    items = _load_user_templates()
    items.append(template)
    _save_user_templates(items)
    return _decorate(template, _owner_id(context), context)


@_synchronized_template_write
def update_template(template_id: str, payload: dict, context: dict | None = None) -> dict:
    context = context or {}
    items = _load_user_templates()
    index = next((i for i, item in enumerate(items) if item.get("id") == template_id), -1)
    if index < 0:
        raise ValueError("内置模板不能直接修改，请先复制为我的模板。")
    _require_owner(items[index], context)
    item = dict(items[index])
    if "name" in payload:
        item["name"] = _clean_text(payload.get("name"), 60)
    if not item.get("name"):
        raise ValueError("模板名称不能为空。")
    if "description" in payload:
        item["description"] = _clean_text(payload.get("description"), 240)
    if "tags" in payload:
        item["tags"] = _normalize_tags(payload.get("tags"))
    if "payload" in payload:
        item["payload"] = _normalize_payload(str(item.get("type")), payload.get("payload"))
    item["updated_at"] = _now()
    items[index] = item
    _save_user_templates(items)
    return _decorate(item, _owner_id(context), context)


def _canonical_bundle_items(items: list) -> list[dict]:
    rows = []
    for item in items:
        if not isinstance(item, dict):
            rows.append({"invalid": True})
            continue
        preview = item.get("preview")
        rows.append({
            "type": str(item.get("type") or ""),
            "name": _clean_text(item.get("name"), 60),
            "description": _clean_text(item.get("description"), 240),
            "tags": _normalize_tags(item.get("tags")),
            "payload": _normalize_payload(str(item.get("type") or ""), item.get("payload")),
            "preview": dict(preview) if isinstance(preview, dict) else None,
        })
    return rows


def _bundle_digest(items: list) -> str:
    canonical = json.dumps(_canonical_bundle_items(items), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def export_template_bundle(template_id: str, context: dict | None = None) -> dict:
    """Export one readable template as a portable, self-verifying bundle."""
    template = get_template(template_id, context)
    preview_path = _preview_path(template)
    preview = None
    if preview_path and preview_path.is_file():
        data = preview_path.read_bytes()
        if len(data) > MAX_TEMPLATE_PREVIEW_BYTES:
            raise ValueError("模板预览媒体过大，无法导出完整模板包。")
        preview = {
            "suffix": preview_path.suffix.lower(),
            "sha256": hashlib.sha256(data).hexdigest(),
            "base64": base64.b64encode(data).decode("ascii"),
        }
    portable = {
        "type": template.get("type"),
        "name": template.get("name"),
        "description": template.get("description", ""),
        "tags": list(template.get("tags") or []),
        "payload": dict(template.get("payload") or {}),
        "preview": preview,
    }
    return {
        "format": TEMPLATE_BUNDLE_FORMAT,
        "version": TEMPLATE_BUNDLE_VERSION,
        "exported_at": _now(),
        "template_count": 1,
        "sha256": hashlib.sha256(json.dumps([portable], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest(),
        "templates": [portable],
    }


@_synchronized_template_write
def import_template_bundle(bundle: object, context: dict | None = None) -> dict:
    """Import a portable bundle into the current user's template library."""
    if not isinstance(bundle, dict):
        raise ValueError("模板包必须是 JSON 对象。")
    if str(bundle.get("format") or "") != TEMPLATE_BUNDLE_FORMAT:
        raise ValueError("不是云屿模板包。")
    try:
        version = int(bundle.get("version") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("模板包版本无效。") from exc
    if version != TEMPLATE_BUNDLE_VERSION:
        raise ValueError("模板包版本不受支持。")
    items = bundle.get("templates")
    if not isinstance(items, list) or not items or len(items) > MAX_TEMPLATE_BUNDLE_ITEMS:
        raise ValueError("模板包条目数量无效。")
    supplied_hash = str(bundle.get("sha256") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", supplied_hash):
        raise ValueError("模板包缺少完整性校验值。")
    # Compare the exact declared content first. This rejects changes to display
    # names, tags, preview bytes or payload before any template is written.
    declared = json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if hashlib.sha256(declared).hexdigest() != supplied_hash:
        raise ValueError("模板包完整性校验失败。")
    canonical = _canonical_bundle_items(items)
    if any(item.get("invalid") for item in canonical):
        raise ValueError("模板包包含无效条目。")
    created = []
    for item in canonical:
        template = create_template(item, context)
        preview = item.get("preview")
        if isinstance(preview, dict):
            suffix = str(preview.get("suffix") or "").lower()
            encoded = str(preview.get("base64") or "")
            try:
                data = base64.b64decode(encoded, validate=True)
            except Exception as exc:
                delete_template(template["id"], "永久删除", context)
                raise ValueError("模板预览媒体编码无效。") from exc
            if len(data) > MAX_TEMPLATE_PREVIEW_BYTES:
                delete_template(template["id"], "永久删除", context)
                raise ValueError("模板预览媒体过大。")
            if hashlib.sha256(data).hexdigest() != str(preview.get("sha256") or "").lower():
                delete_template(template["id"], "永久删除", context)
                raise ValueError("模板预览媒体完整性校验失败。")
            try:
                template = attach_preview_media(template["id"], suffix, data, context)
            except ValueError:
                delete_template(template["id"], "永久删除", context)
                raise
        created.append(template)
    return {"ok": True, "imported": len(created), "templates": created}


@_synchronized_template_write
def clone_template(template_id: str, context: dict | None = None) -> dict:
    source = get_template(template_id, context)
    return create_template(
        {
            "type": source["type"],
            "name": f"{source['name']} 副本",
            "description": source.get("description", ""),
            "tags": source.get("tags", []),
            "payload": source.get("payload", {}),
        },
        context,
    )


@_synchronized_template_write
def delete_template(template_id: str, confirm_text: str, context: dict | None = None) -> dict:
    if str(confirm_text or "").strip() != "永久删除":
        raise ValueError("删除模板需要输入“永久删除”二次确认。")
    context = context or {}
    items = _load_user_templates()
    item = next((entry for entry in items if entry.get("id") == template_id), None)
    if not item:
        raise ValueError("内置模板不能删除。")
    _require_owner(item, context)
    preview_path = _preview_path(item)
    if preview_path and preview_path.exists():
        preview_path.unlink(missing_ok=True)
    _save_user_templates([entry for entry in items if entry.get("id") != template_id])
    return {"ok": True, "deleted": template_id}


def validate_preview_media_upload(template_id: str, suffix: str, context: dict | None = None) -> str:
    """Validate ownership and media type before the request body is consumed."""
    context = context or {}
    items = _load_user_templates()
    index = next((i for i, item in enumerate(items) if item.get("id") == template_id), -1)
    if index < 0:
        raise ValueError("请先复制内置模板或创建我的模板，再上传预览视频。")
    _require_owner(items[index], context)
    template_type = str(items[index].get("type") or "")
    allowed = {
        "video": {".mp4", ".mov", ".webm", ".m4v"},
        "editing": {".mp4", ".mov", ".webm", ".m4v"},
        "voice": {".wav", ".mp3", ".m4a", ".flac", ".ogg"},
    }
    if template_type not in allowed:
        raise ValueError("只有声音、剪辑和视频模板可以上传预览媒体。")
    requested_suffix = suffix.lower()
    if requested_suffix not in allowed[template_type]:
        raise ValueError("预览媒体格式不支持。")
    return requested_suffix


@_synchronized_template_write
def attach_preview_media(template_id: str, suffix: str, content: bytes, context: dict | None = None) -> dict:
    safe_suffix = validate_preview_media_upload(template_id, suffix, context)
    context = context or {}
    items = _load_user_templates()
    index = next((i for i, item in enumerate(items) if item.get("id") == template_id), -1)
    if index < 0:
        raise ValueError("请先复制内置模板或创建我的模板，再上传预览视频。")
    asset_root = safe_directory(TEMPLATE_ASSET_DIR, DATA_DIR)
    if not asset_root:
        raise ValueError("模板预览目录不可用。")
    asset_root.mkdir(parents=True, exist_ok=True)
    path = asset_root / f"{template_id}{safe_suffix}"
    if path.is_symlink() or (path.exists() and not safe_file(path, asset_root)):
        raise ValueError("模板预览文件不可用。")
    temporary = asset_root / f".{template_id}.{uuid4().hex}{safe_suffix}.tmp"
    try:
        temporary.write_bytes(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    items[index]["preview_media"] = path.name
    items[index]["updated_at"] = _now()
    _save_user_templates(items)
    return _decorate(items[index], _owner_id(context), context)


def preview_media_path(template_id: str, context: dict | None = None) -> Path:
    context = context or {}
    template = next(
        (item for item in [*BUILTIN_TEMPLATES, *_load_user_templates()] if item.get("id") == template_id),
        None,
    )
    if not template:
        raise ValueError("这个模板还没有预览视频。")
    if not template.get("builtin"):
        _require_owner(template, context)
    path = _preview_path(template)
    allowed_parents = {TEMPLATE_ASSET_DIR.resolve(), BUILTIN_TEMPLATE_ASSET_DIR.resolve()}
    if not path:
        raise ValueError("这个模板还没有预览视频。")
    resolved = next((safe_file(path, parent) for parent in allowed_parents if safe_file(path, parent)), None)
    if not resolved or resolved.parent not in allowed_parents:
        raise ValueError("这个模板还没有预览视频。")
    return resolved


def _decorate(template: dict, owner_id: str, context: dict) -> dict:
    result = dict(template)
    result["payload"] = dict(result.get("payload") or {})
    result["tags"] = list(result.get("tags") or [])
    result["can_edit"] = not result.get("builtin") and (_is_admin(context) or str(result.get("owner_id") or "") == owner_id)
    result["can_delete"] = result["can_edit"]
    result["is_mine"] = not result.get("builtin") and str(result.get("owner_id") or "") == owner_id
    preview_path = _preview_path(result)
    has_preview = bool(preview_path and preview_path.exists() and preview_path.is_file())
    result["has_preview"] = has_preview
    result["preview_url"] = f"/api/templates/{result['id']}/media" if has_preview else ""
    result["preview_kind"] = "audio" if result.get("type") == "voice" else "video" if result.get("type") in {"editing", "video"} else "text"
    result["available"] = result.get("type") != "voice" or _voice_template_ready(result)
    result["availability_reason"] = "" if result["available"] else "缺少可直接播放的真实样音"
    result.pop("preview_media", None)
    if not _is_admin(context):
        result.pop("owner_id", None)
    return result


def _voice_template_ready(template: dict) -> bool:
    preview_path = _preview_path(template)
    if not preview_path or not preview_path.exists():
        return False
    payload = template.get("payload") if isinstance(template.get("payload"), dict) else {}
    engine = str(payload.get("engine") or "")
    if engine == "doubao":
        return bool(payload.get("speaker_id") or payload.get("profile"))
    if engine == "voxcpm":
        return bool(payload.get("profile"))
    return engine == "windows"


def _normalize_payload(template_type: str, value: Any) -> dict:
    payload = value if isinstance(value, dict) else {}
    if template_type == "voice":
        engine = str(payload.get("engine") or "windows")
        if engine not in {"windows", "doubao", "voxcpm"}:
            engine = "windows"
        return {
            "engine": engine,
            "speaker_id": _clean_identifier(payload.get("speaker_id"), 256),
            "profile": _clean_text(payload.get("profile"), 80),
            "sample_text": _clean_text(payload.get("sample_text"), 180) or "这是模板声音试听。",
            "speech_rate": int(_clamp(payload.get("speech_rate"), -50, 100, 0)),
            "loudness_rate": int(_clamp(payload.get("loudness_rate"), -50, 100, 0)),
            "requires_speaker_id": bool(payload.get("requires_speaker_id")),
        }
    if template_type == "copy":
        return {
            "prompt": _clean_text(payload.get("prompt"), 8000),
            "example": _clean_text(payload.get("example"), 1200),
        }
    if template_type == "subtitle":
        return {
            "theme": _clean_identifier(payload.get("theme"), 40) or "classic",
            "min_chars": int(_clamp(payload.get("min_chars"), 2, 30, 5)),
            "max_chars": int(_clamp(payload.get("max_chars"), 4, 40, 15)),
            "font_size": int(_clamp(payload.get("font_size"), 40, 120, 68)),
            "emphasis_ratio": int(_clamp(payload.get("emphasis_ratio"), 0, 80, 30)),
        }
    if template_type == "compose":
        return {
            "theme": _clean_identifier(payload.get("theme"), 40) or "classic",
            "font_size": int(_clamp(payload.get("font_size"), 40, 120, 68)),
            "voice_engine": _clean_identifier(payload.get("voice_engine"), 20) or "windows",
            "voice_profile": _clean_text(payload.get("voice_profile"), 80),
            "auto_match": bool(payload.get("auto_match", True)),
            "add_sound_effects": bool(payload.get("add_sound_effects", False)),
            "title_lines": [_clean_text(item, 30) for item in list(payload.get("title_lines") or [])[:3] if _clean_text(item, 30)],
        }
    normalized = {
        "hook_duration": _clamp(payload.get("hook_duration"), 0, 12, 4),
        "hook_clip_duration": _clamp(payload.get("hook_clip_duration"), 0.35, 2, 0.5),
        "body_clip_min_duration": _clamp(payload.get("body_clip_min_duration"), 1, 6, 1.8),
        "body_clip_max_duration": _clamp(payload.get("body_clip_max_duration"), 1, 8, 3.2),
        "outro_padding": _clamp(payload.get("outro_padding"), 0, 2, 0.35),
        "subtitle_font_size": int(_clamp(payload.get("subtitle_font_size"), 48, 86, 68)),
        "subtitle_margin_v": int(_clamp(payload.get("subtitle_margin_v"), 180, 520, 260)),
        "storyboard": [_clean_text(item, 40) for item in list(payload.get("storyboard") or [])[:12] if _clean_text(item, 40)],
    }
    if template_type == "video":
        normalized["aspect_ratio"] = "9:16"
    return normalized


def _load_user_templates() -> list[dict]:
    if not TEMPLATE_STORE_PATH.exists():
        return []
    try:
        data = json.loads(TEMPLATE_STORE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("模板数据文件损坏或无法读取，请先备份后修复 data/templates.json。") from exc
    if not isinstance(data, list):
        raise ValueError("模板数据文件格式无效，请先备份后修复 data/templates.json。")
    return [dict(item) for item in data if isinstance(item, dict) and item.get("type") in TEMPLATE_TYPES]


def _save_user_templates(items: list[dict]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = TEMPLATE_STORE_PATH.with_name(f"{TEMPLATE_STORE_PATH.name}.{uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, TEMPLATE_STORE_PATH)
    finally:
        tmp.unlink(missing_ok=True)


def _preview_path(template: dict) -> Path | None:
    name = Path(str(template.get("preview_media") or "")).name
    if name:
        return (BUILTIN_TEMPLATE_ASSET_DIR if template.get("builtin") else TEMPLATE_ASSET_DIR) / name
    if template.get("builtin") and template.get("type") in {"editing", "video"}:
        return BUILTIN_TEMPLATE_ASSET_DIR / f"{template.get('id')}.mp4"
    return None


def _require_owner(template: dict, context: dict) -> None:
    if _is_admin(context):
        return
    if str(template.get("owner_id") or "") != _owner_id(context):
        raise ValueError("只能修改自己创建的模板。")


def _owner_id(context: dict) -> str:
    return _clean_identifier(context.get("sub") or context.get("id") or context.get("username") or "local", 100) or "local"


def _owner_name(context: dict) -> str:
    return _clean_text(context.get("display_name") or context.get("username") or "本机用户", 80)


def _is_admin(context: dict) -> bool:
    return str(context.get("role") or "") == "admin"


def _normalize_tags(value: Any) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,，\s]+", value)
    return [_clean_text(item, 18) for item in list(value or [])[:8] if _clean_text(item, 18)]


def _clean_text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _clean_identifier(value: Any, limit: int) -> str:
    return re.sub(r"[^A-Za-z0-9_.:-]", "", str(value or "").strip())[:limit]


def _clamp(value: Any, minimum: float, maximum: float, fallback: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return max(minimum, min(maximum, number))
