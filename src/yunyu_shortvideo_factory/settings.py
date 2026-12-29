import base64
import ctypes
import json
import os
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

from .network_safety import assert_safe_outbound_url
from .paths import DATA_DIR, MUSIC_LIBRARY_DIR, VIDEO_LIBRARY_DIR


SETTINGS_PATH = DATA_DIR / "settings.json"
SECRET_FIELDS = ("llm_api_key", "doubao_speech_api_key", "pexels_api_key")
_SETTINGS_LOCK = threading.RLock()


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi_transform(value: str, *, decrypt: bool) -> str:
    if os.name != "nt" or not value:
        return ""
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        raw = base64.b64decode(value.encode("ascii"), validate=True) if decrypt else value.encode("utf-8")
        source = ctypes.create_string_buffer(raw)
        source_blob = _DataBlob(len(raw), ctypes.cast(source, ctypes.POINTER(ctypes.c_ubyte)))
        target_blob = _DataBlob()
        operation = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
        if not operation(ctypes.byref(source_blob), None, None, None, None, 0, ctypes.byref(target_blob)):
            return ""
        try:
            result = ctypes.string_at(target_blob.pbData, target_blob.cbData)
        finally:
            kernel32.LocalFree(target_blob.pbData)
        return result.decode("utf-8") if decrypt else base64.b64encode(result).decode("ascii")
    except (OSError, ValueError, TypeError):
        return ""


def _restore_encrypted_secrets(settings: dict[str, Any]) -> None:
    for field in SECRET_FIELDS:
        encrypted = str(settings.get(f"{field}_encrypted") or "").strip()
        if not encrypted:
            continue
        decrypted = _dpapi_transform(encrypted, decrypt=True)
        if decrypted:
            settings[field] = decrypted


def _persistable_settings(settings: dict[str, Any]) -> dict[str, Any]:
    persisted = dict(settings)
    for field in SECRET_FIELDS:
        value = str(settings.get(field) or "")
        if not value:
            continue
        encrypted = _dpapi_transform(value, decrypt=False)
        if encrypted:
            persisted[field] = ""
            persisted[f"{field}_encrypted"] = encrypted
        elif os.name == "nt":
            raise ValueError(f"无法安全保存 {field}，请检查当前 Windows 用户的本地加密能力。")
    return persisted


def _migrate_plaintext_secrets(path: Path, settings: dict[str, Any]) -> None:
    if os.name != "nt" or not path.exists():
        return
    persisted = dict(settings)
    migrated = False
    for field in SECRET_FIELDS:
        value = str(settings.get(field) or "")
        if not value or str(settings.get(f"{field}_encrypted") or "").strip():
            continue
        encrypted = _dpapi_transform(value, decrypt=False)
        if not encrypted:
            continue
        persisted[field] = ""
        persisted[f"{field}_encrypted"] = encrypted
        migrated = True
    if migrated:
        _atomic_write_json(path, persisted)

DEFAULT_CATEGORIES = [
    "客户到店",
    "客户沟通",
    "客户好评",
    "门店外景",
    "门店内景",
    "摄影棚灯光",
    "拍摄过程",
    "摄影师操作",
    "成片展示",
    "修图调色",
    "选片交付",
    "学习进修",
    "县城街道",
    "本地商家门头",
    "商家环境",
    "产品细节",
    "老板员工出镜",
    "活动现场",
]

DEFAULT_PROMPT = """你是云屿摄影的短视频运营文案助手。请输出适合抖音竖版口播的中文文案，短句、口语、有本地县城真实感。人物为小云，云屿摄影主理人，地点为示例小城。业务包含跟拍、肖像写真、本地商家短视频运营。不要输出标题解释，只输出可直接口播的正文。"""

DEFAULT_SCRIPT_AGENTS = [
    {
        "name": "云屿摄影IP口播",
        "prompt": DEFAULT_PROMPT,
    },
    {
        "name": "本地商家探店口播",
        "prompt": "你是云屿摄影的本地商家短视频文案助手。请为小城本地实体店生成适合抖音口播的短视频文案，突出真实到店体验、产品细节、老板态度、门店环境和评论互动。句子要短、口语化，不要输出标题解释，只输出可直接口播的正文。",
    },
]

DEFAULT_SETTINGS: dict[str, Any] = {
    "default_voice_profile": "",
    "default_voice_engine": "voxcpm",
    "default_voice_clone_mode": "voice",
    "title": "年轻人在小城开摄影工作室",
    "brand": "云屿摄影",
    "hook_duration": 4.0,
    "hook_clip_duration": 0.5,
    "body_clip_min_duration": 1.8,
    "body_clip_max_duration": 3.2,
    "asr_enabled": True,
    "asr_engine": "auto",
    "material_library_dir": str(VIDEO_LIBRARY_DIR),
    "music_library_dir": str(MUSIC_LIBRARY_DIR),
    "voice_volume": 1.0,
    "music_enabled": True,
    "music_file": "",
    "music_volume": 0.45,
    "auto_audio_mix": True,
    "outro_padding": 0.35,
    "watermark_text": "云屿摄影",
    "watermark_position": "top_right",
    "subtitle_font_size": 68,
    "subtitle_margin_v": 260,
    "categories": [],
    "llm_api_base": "https://api.openai.com/v1",
    "llm_api_key": "",
    "llm_model": "",
    "llm_prompt": DEFAULT_PROMPT,
    "default_script_agent": "云屿摄影IP口播",
    "script_agents": DEFAULT_SCRIPT_AGENTS,
    "llm_category_enabled": True,
    "llm_category_provider": "ollama",
    "ollama_api_base": "http://127.0.0.1:11434",
    "ollama_model": "qwen2.5:3b",
    "doubao_speech_api_key": "",
    "doubao_speaker_id": "",
    "doubao_voice_model": "seed-tts-2.0-standard",
    "doubao_speech_rate": 0,
    "doubao_loudness_rate": 0,
    "pexels_api_key": "",
    "credits_enabled": True,
}


def ensure_default_material_dirs() -> None:
    VIDEO_LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    MUSIC_LIBRARY_DIR.mkdir(parents=True, exist_ok=True)


def settings_path() -> Path:
    override = os.getenv("YUNYU_SETTINGS_PATH", "").strip()
    return Path(override) if override else SETTINGS_PATH


def load_settings() -> dict[str, Any]:
    with _SETTINGS_LOCK:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        settings = dict(DEFAULT_SETTINGS)
        path = settings_path()
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    settings.update(loaded)
            except Exception:
                pass
        _migrate_plaintext_secrets(path, settings)
        _restore_encrypted_secrets(settings)
        settings["categories"] = normalize_categories(settings.get("categories"))
        settings["script_agents"] = normalize_script_agents(settings.get("script_agents"))
        if not settings["script_agents"]:
            settings["script_agents"] = list(DEFAULT_SCRIPT_AGENTS)
        agent_names = {agent["name"] for agent in settings["script_agents"]}
        if settings.get("default_script_agent") not in agent_names:
            settings["default_script_agent"] = settings["script_agents"][0]["name"]
        return settings


def public_settings() -> dict[str, Any]:
    settings = load_settings()
    if str(settings.get("default_voice_profile", "")).startswith(("test_", "verify_")):
        settings["default_voice_profile"] = ""
    public = dict(settings)
    public["llm_api_key_set"] = bool(settings.get("llm_api_key"))
    public["llm_api_key"] = ""
    public.pop("llm_api_key_encrypted", None)
    public["doubao_speech_api_key_set"] = bool(
        os.getenv("DOUBAO_SPEECH_API_KEY", "").strip() or settings.get("doubao_speech_api_key")
    )
    public["doubao_speech_api_key"] = ""
    public.pop("doubao_speech_api_key_encrypted", None)
    public["pexels_api_key_set"] = bool(os.getenv("PEXELS_API_KEY", "").strip() or settings.get("pexels_api_key"))
    public["pexels_api_key"] = ""
    public.pop("pexels_api_key_encrypted", None)
    return public


def _save_settings_locked(updates: dict[str, Any]) -> dict[str, Any]:
    settings = load_settings()
    allowed = set(DEFAULT_SETTINGS)
    for key, value in updates.items():
        if key not in allowed:
            continue
        if key in {"llm_api_key", "doubao_speech_api_key", "pexels_api_key"} and value == "":
            continue
        settings[key] = value

    settings["hook_duration"] = _clamp_float(settings.get("hook_duration"), 0.0, 12.0, 4.0)
    settings["hook_clip_duration"] = _clamp_float(settings.get("hook_clip_duration"), 0.35, 2.0, 0.5)
    settings["body_clip_min_duration"] = _clamp_float(settings.get("body_clip_min_duration"), 1.0, 6.0, 1.8)
    settings["body_clip_max_duration"] = _clamp_float(settings.get("body_clip_max_duration"), 1.0, 8.0, 3.2)
    settings["voice_volume"] = _clamp_float(settings.get("voice_volume"), 0.2, 3.0, 1.0)
    settings["music_volume"] = _clamp_float(settings.get("music_volume"), 0.0, 1.0, 0.45)
    settings["outro_padding"] = _clamp_float(settings.get("outro_padding"), 0.0, 2.0, 0.35)
    settings["subtitle_font_size"] = int(_clamp_float(settings.get("subtitle_font_size"), 48, 86, 68))
    settings["subtitle_margin_v"] = int(_clamp_float(settings.get("subtitle_margin_v"), 180, 520, 260))
    settings["asr_enabled"] = bool(settings.get("asr_enabled"))
    settings["music_enabled"] = bool(settings.get("music_enabled"))
    settings["auto_audio_mix"] = bool(settings.get("auto_audio_mix"))
    if settings.get("watermark_position") not in {"top_right", "top_left", "bottom_right", "bottom_left", "off"}:
        settings["watermark_position"] = "top_right"
    if settings.get("default_voice_clone_mode") not in {"voice", "dialect"}:
        settings["default_voice_clone_mode"] = "voice"
    if settings.get("asr_engine") not in {"auto", "whisper_segment", "funasr_timestamp", "disabled", "estimate"}:
        settings["asr_engine"] = "auto"
    settings["llm_category_enabled"] = bool(settings.get("llm_category_enabled"))
    settings["credits_enabled"] = bool(settings.get("credits_enabled", True))
    if settings.get("llm_category_provider") not in {"ollama", "api", "disabled"}:
        settings["llm_category_provider"] = "ollama"
    if not str(settings.get("ollama_api_base", "")).strip():
        settings["ollama_api_base"] = "http://127.0.0.1:11434"
    if not str(settings.get("ollama_model", "")).strip():
        settings["ollama_model"] = "qwen2.5:3b"
    try:
        settings["llm_api_base"] = assert_safe_outbound_url(str(settings.get("llm_api_base") or "https://api.openai.com/v1"))
        settings["ollama_api_base"] = assert_safe_outbound_url(str(settings.get("ollama_api_base") or "http://127.0.0.1:11434"))
    except ValueError as exc:
        raise ValueError(f"模型服务地址无效：{exc}") from exc
    if settings.get("default_voice_engine") not in {"voxcpm", "doubao", "windows"}:
        settings["default_voice_engine"] = "voxcpm"
    if settings.get("doubao_voice_model") not in {"seed-tts-2.0-standard", "seed-tts-2.0-expressive"}:
        settings["doubao_voice_model"] = "seed-tts-2.0-standard"
    settings["doubao_speech_rate"] = int(_clamp_float(settings.get("doubao_speech_rate"), -50, 100, 0))
    settings["doubao_loudness_rate"] = int(_clamp_float(settings.get("doubao_loudness_rate"), -50, 100, 0))
    settings["doubao_speaker_id"] = str(settings.get("doubao_speaker_id") or "").strip()[:256]
    if settings["body_clip_max_duration"] < settings["body_clip_min_duration"]:
        settings["body_clip_max_duration"] = settings["body_clip_min_duration"]
    if not isinstance(settings.get("categories"), list):
        settings["categories"] = []
    settings["categories"] = normalize_categories(settings.get("categories"))
    settings["script_agents"] = normalize_script_agents(settings.get("script_agents"))
    if not settings["script_agents"]:
        settings["script_agents"] = list(DEFAULT_SCRIPT_AGENTS)
    agent_names = {agent["name"] for agent in settings["script_agents"]}
    if settings.get("default_script_agent") not in agent_names:
        settings["default_script_agent"] = settings["script_agents"][0]["name"]
    if str(settings.get("default_voice_profile", "")).startswith(("test_", "verify_")):
        settings["default_voice_profile"] = ""

    path = settings_path()
    _atomic_write_json(path, _persistable_settings(settings))
    ensure_default_material_dirs()
    return public_settings()


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    """Serialize configuration read-modify-write operations in the single app process."""
    with _SETTINGS_LOCK:
        return _save_settings_locked(updates)


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _clamp_float(value: Any, minimum: float, maximum: float, fallback: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return max(minimum, min(maximum, number))


def normalize_categories(value: Any) -> list[str]:
    categories: list[str] = []
    if isinstance(value, list):
        for item in value:
            name = str(item).strip()
            if name and name not in categories:
                categories.append(name)
    return categories


def normalize_script_agents(value: Any) -> list[dict[str, str]]:
    agents: list[dict[str, str]] = []
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            prompt = str(item.get("prompt") or "").strip()
            if not name or not prompt:
                continue
            if any(agent["name"] == name for agent in agents):
                continue
            agents.append({"name": name[:40], "prompt": prompt})
    return agents
