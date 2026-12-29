import base64
import codecs
import ctypes
import json
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import threading
import wave
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from uuid import uuid4

import imageio_ffmpeg
import requests

from .paths import MODEL_CACHE_ROOT, VOICE_DIR, configure_model_cache_env
from .network_safety import safe_outbound_session
from .settings import load_settings


DOUBAO_VOICE_CLONE_URL = "https://openspeech.bytedance.com/api/v3/tts/voice_clone"
DOUBAO_VOICE_QUERY_URL = "https://openspeech.bytedance.com/api/v3/tts/get_voice"
DOUBAO_TTS_URL = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"
DOUBAO_CLONE_RESOURCE_ID = "seed-icl-2.0"
DOUBAO_PRESET_RESOURCE_ID = "seed-tts-2.0"
DOUBAO_SAMPLE_RATE = 24000
DOUBAO_READY_STATUSES = {2, 4}
# The API is streamed JSON with base64 PCM payloads. Keep both a malformed JSON
# frame and the accumulated PCM bounded so a broken upstream cannot exhaust RAM.
DOUBAO_MAX_JSON_BUFFER_CHARS = 2 * 1024 * 1024
DOUBAO_MAX_STREAM_AUDIO_BYTES = 8 * 1024 * 1024
DOUBAO_MAX_SYNTHESIS_AUDIO_BYTES = 64 * 1024 * 1024
_VOICE_PROFILE_LOCK = threading.RLock()


def _safe_profile_name(value: str) -> str | None:
    """Accept one directory name only; never turn user input into a path."""
    name = str(value or "").strip()
    if not name or name in {".", ".."} or "\x00" in name:
        return None
    if Path(name).is_absolute() or PureWindowsPath(name).is_absolute() or PureWindowsPath(name).drive:
        return None
    if any(separator in name for separator in ("/", "\\", ":")):
        return None
    if any(ord(char) < 32 for char in name) or len(name) > 120:
        return None
    return name


def _profile_dir(name: str) -> Path | None:
    safe_name = _safe_profile_name(name)
    if not safe_name:
        return None
    root = VOICE_DIR.resolve()
    candidate = (VOICE_DIR / safe_name).resolve(strict=False)
    if candidate == root or root not in candidate.parents:
        return None
    return candidate


def _assert_safe_write_target(path: Path, parent: Path) -> None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise RuntimeError("声音文件目标不可用，拒绝覆盖符号链接或非普通文件。")
    if path.exists():
        try:
            resolved = path.resolve(strict=True)
        except OSError as exc:
            raise RuntimeError("声音文件目标无法解析。") from exc
        if resolved.parent != parent:
            raise RuntimeError("声音文件目标必须位于当前声音配置目录。")


def _profile_audio_path(profile: dict, profile_name: str) -> Path | None:
    directory = _profile_dir(profile_name)
    if directory is None or not isinstance(profile, dict):
        return None
    raw_path = str(profile.get("reference_audio") or "").strip()
    if not raw_path:
        return None
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = directory / candidate
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return None
    if not resolved.is_file() or resolved.suffix.lower() not in {".wav", ".mp3", ".m4a", ".flac", ".ogg"}:
        return None
    if directory not in resolved.parents:
        return None
    return resolved


def save_voice_profile(name: str, audio_bytes: bytes, filename: str, transcript: str = "") -> dict:
    with _VOICE_PROFILE_LOCK:
        return _save_voice_profile_locked(name, audio_bytes, filename, transcript)


def _save_voice_profile_locked(name: str, audio_bytes: bytes, filename: str, transcript: str = "") -> dict:
    safe_name = "".join(ch for ch in name.strip() if ch not in '\\/:*?"<>|').strip() or "default"
    if not _safe_profile_name(safe_name):
        raise RuntimeError("Invalid voice profile name")
    profile_dir = _profile_dir(safe_name)
    if profile_dir is None:
        raise RuntimeError("Invalid voice profile name")
    profile_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(filename).suffix.lower() or ".wav"
    revision = uuid4().hex
    source_path = profile_dir / f"source-{revision}{suffix}"
    audio_path = profile_dir / f"reference-{revision}.wav"
    manifest_path = profile_dir / "manifest.json"
    for target in (source_path, audio_path, manifest_path):
        _assert_safe_write_target(target, profile_dir)
    try:
        source_path.write_bytes(audio_bytes)
        _normalize_reference_audio(source_path, audio_path)
        previous = _read_manifest(manifest_path)
        manifest = {
            "name": safe_name,
            "reference_audio": str(audio_path),
            "source_audio": str(source_path),
            "transcript": transcript.strip(),
        }
        for key in (
            "doubao_speaker_id",
            "doubao_custom_speaker_id",
            "doubao_status_code",
            "doubao_model_types",
            "doubao_demo_audio",
            "doubao_updated_at",
        ):
            if key in previous:
                manifest[key] = previous[key]
        if manifest.get("doubao_speaker_id") or manifest.get("doubao_custom_speaker_id"):
            manifest["doubao_status"] = "needs_retrain"
        _atomic_write_json(manifest_path, manifest)
        _prune_old_voice_revisions(profile_dir, manifest)
        return manifest
    except Exception:
        # The manifest keeps pointing to the previous complete revision.
        source_path.unlink(missing_ok=True)
        audio_path.unlink(missing_ok=True)
        raise


def update_voice_profile(name: str, new_name: str, transcript: str = "", audio_bytes: bytes | None = None, filename: str = "") -> dict:
    with _VOICE_PROFILE_LOCK:
        return _update_voice_profile_locked(name, new_name, transcript, audio_bytes, filename)


def _update_voice_profile_locked(name: str, new_name: str, transcript: str = "", audio_bytes: bytes | None = None, filename: str = "") -> dict:
    profile = _profile(name)
    if not profile:
        raise RuntimeError("没有找到这个声音配置。")
    safe_new_name = "".join(ch for ch in new_name.strip() if ch not in '\\/:*?"<>|').strip() or name
    old_dir = _profile_dir(name)
    new_dir = _profile_dir(safe_new_name)
    if old_dir is None or new_dir is None:
        raise RuntimeError("Invalid voice profile name")
    renamed = False
    if safe_new_name != name:
        if new_dir.exists():
            raise RuntimeError("新的配置名称已存在，请换一个名称。")
        old_dir.rename(new_dir)
        renamed = True
    try:
        if audio_bytes:
            return _save_voice_profile_locked(safe_new_name, audio_bytes, filename or "reference.wav", transcript)
        manifest_path = new_dir / "manifest.json"
        _assert_safe_write_target(manifest_path, new_dir)
        profile["name"] = safe_new_name
        profile["reference_audio"] = str(new_dir / Path(str(profile.get("reference_audio") or "reference.wav")).name)
        if profile.get("source_audio"):
            source_path = Path(str(profile["source_audio"]))
            profile["source_audio"] = str(new_dir / source_path.name)
        profile["transcript"] = transcript.strip()
        _atomic_write_json(manifest_path, profile)
        return profile
    except Exception:
        if renamed and new_dir.exists() and not old_dir.exists():
            new_dir.rename(old_dir)
        raise


def delete_voice_profile(name: str, confirm_text: str) -> dict:
    with _VOICE_PROFILE_LOCK:
        if confirm_text != "永久删除":
            raise RuntimeError("删除声音配置需要输入“永久删除”二次确认。")
        profile_dir = _profile_dir(name)
        if profile_dir is None:
            raise RuntimeError("Invalid voice profile name")
        manifest_path = profile_dir / "manifest.json"
        if not manifest_path.exists():
            raise RuntimeError("没有找到这个声音配置。")
        shutil.rmtree(profile_dir)
        return {"deleted": name}


def list_voice_profiles() -> list[dict]:
    profiles: list[dict] = []
    if not VOICE_DIR.exists():
        return profiles
    for manifest_path in VOICE_DIR.glob("*/manifest.json"):
        try:
            profile = _profile(manifest_path.parent.name)
            if not profile:
                continue
            if is_internal_test_profile(str(profile.get("name", ""))):
                continue
            profiles.append(profile)
        except Exception:
            continue
    return profiles


def is_internal_test_profile(name: str) -> bool:
    return name.startswith(("test_", "verify_", "probe_"))


def _profile(name: str) -> dict | None:
    profile_dir = _profile_dir(name)
    if profile_dir is None:
        return None
    manifest_path = profile_dir / "manifest.json"
    try:
        resolved_manifest = manifest_path.resolve(strict=True)
    except OSError:
        return None
    if resolved_manifest.parent != profile_dir or resolved_manifest.name != "manifest.json":
        return None
    try:
        profile = json.loads(resolved_manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(profile, dict):
        return None
    profile["name"] = _safe_profile_name(name) or ""
    reference = _profile_audio_path(profile, name)
    profile["reference_audio"] = str(reference) if reference else ""
    source = str(profile.get("source_audio") or "").strip()
    if source:
        source_candidate = Path(source)
        if not source_candidate.is_absolute():
            source_candidate = profile_dir / source_candidate
        try:
            resolved_source = source_candidate.resolve(strict=True)
        except OSError:
            resolved_source = None
        profile["source_audio"] = str(resolved_source) if resolved_source and profile_dir in resolved_source.parents else ""
    return profile


def voice_reference_path(name: str) -> Path | None:
    profile = _profile(name)
    return _profile_audio_path(profile, name) if profile else None


def _read_manifest(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _atomic_write_json(path: Path, value: dict) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _prune_old_voice_revisions(profile_dir: Path, manifest: dict) -> None:
    """Remove only superseded revision files after a manifest switch succeeds."""
    active = {
        Path(str(manifest.get("source_audio") or "")).name,
        Path(str(manifest.get("reference_audio") or "")).name,
    }
    for pattern in ("source-*", "reference-*.wav"):
        for candidate in profile_dir.glob(pattern):
            if candidate.name in active or candidate.is_symlink() or not candidate.is_file():
                continue
            try:
                candidate.unlink()
            except OSError:
                # Retention is safer than turning a successful upload into a failure.
                continue


def synthesize(
    text: str,
    output_path: Path,
    engine: str = "windows",
    voice_profile: str = "",
    voice_clone_mode: str = "voice",
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if engine == "voxcpm":
        return _synthesize_voxcpm(text, output_path, voice_profile, voice_clone_mode)
    if engine == "doubao":
        return _synthesize_doubao(text, output_path, voice_profile)
    if engine == "windows":
        return _synthesize_windows_sapi(text, output_path)
    raise RuntimeError("未知的配音引擎，请重新选择。")


def doubao_voice_status(profile_name: str = "") -> dict:
    settings = load_settings()
    profile = _profile(profile_name) if profile_name else None
    profile_speaker_id = str((profile or {}).get("doubao_speaker_id") or "").strip()
    default_speaker_id = str(settings.get("doubao_speaker_id") or "").strip()
    speaker_id = profile_speaker_id or default_speaker_id
    custom_speaker_id = str((profile or {}).get("doubao_custom_speaker_id") or "").strip()
    status_code = int((profile or {}).get("doubao_status_code") or 0)
    configured = bool(_doubao_api_key(settings))
    has_profile_speaker = bool(custom_speaker_id or profile_speaker_id)
    using_default_speaker = bool(default_speaker_id) and not has_profile_speaker
    needs_retrain = str((profile or {}).get("doubao_status") or "") == "needs_retrain"
    ready = configured and (
        (has_profile_speaker and not needs_retrain and status_code in DOUBAO_READY_STATUSES)
        or using_default_speaker
    )
    if not configured:
        message = "未配置豆包语音 API Key，请在配置中心填写后再训练或合成。"
    elif using_default_speaker:
        message = "已配置默认豆包音色，可直接用于云端配音。"
    elif not profile:
        message = "请先选择一个已保存的声音样本。"
    elif not (custom_speaker_id or speaker_id):
        message = "这个声音样本尚未提交豆包声音复刻。"
    elif needs_retrain:
        message = "参考音频已更新，请重新提交豆包声音复刻。"
    elif status_code in DOUBAO_READY_STATUSES:
        message = "豆包声音复刻已就绪，可用声音复刻 2.0 云端合成。"
    elif status_code == 1:
        message = "豆包正在训练音色，请稍后刷新状态。"
    elif status_code == 3:
        message = "豆包音色训练失败，请检查参考音频和控制台权限。"
    else:
        message = "豆包音色状态尚未确认，请刷新状态。"
    return {
        "ok": ready,
        "configured": configured,
        "profile": profile_name,
        "speaker_id": custom_speaker_id or speaker_id,
        "status": str((profile or {}).get("doubao_status") or "unconfigured"),
        "status_code": status_code,
        "model_types": list((profile or {}).get("doubao_model_types") or []),
        "updated_at": str((profile or {}).get("doubao_updated_at") or ""),
        "message": message,
        "billing_notice": "后付费自定义音色首次调用合成后会产生音色槽位费用；请先确认控制台套餐与计费。",
    }


def train_doubao_voice_profile(
    profile_name: str,
    speaker_id: str = "",
    custom_speaker_id: str = "",
) -> dict:
    profile = _profile(profile_name)
    if not profile:
        raise RuntimeError("没有找到这个声音样本，请先保存参考音频。")
    reference_path = _profile_audio_path(profile, profile_name)
    if not reference_path or reference_path.stat().st_size <= 1024:
        raise RuntimeError("参考音频无效，请重新保存 10-30 秒清晰人声。")
    if reference_path.stat().st_size > 10 * 1024 * 1024:
        raise RuntimeError("豆包声音复刻参考音频不能超过 10MB。")

    settings = load_settings()
    api_key = _require_doubao_api_key(settings)
    requested_speaker = str(speaker_id or settings.get("doubao_speaker_id") or "").strip()
    requested_custom = str(custom_speaker_id or "").strip()
    if not requested_speaker and not requested_custom:
        requested_custom = f"YunyuVoice_{uuid4().hex[:12]}"
    if requested_custom:
        _validate_custom_speaker_id(requested_custom)
        request_speaker = "custom_speaker_id"
    else:
        request_speaker = requested_speaker
    if not request_speaker:
        raise RuntimeError("请填写火山引擎控制台分配的 Speaker ID，或使用后付费自定义音色代号。")

    payload = {
        "speaker_id": request_speaker,
        "audio": {
            "data": base64.b64encode(reference_path.read_bytes()).decode("ascii"),
            "format": "wav",
        },
        "language": 0,
        "extra_params": {
            "enable_audio_denoise": False,
            "enable_crop_by_asr": True,
        },
    }
    transcript = str(profile.get("transcript") or "").strip()
    if transcript:
        payload["text"] = transcript
    if requested_custom:
        payload["custom_speaker_id"] = requested_custom
    response_data = _doubao_json_request(DOUBAO_VOICE_CLONE_URL, payload, api_key)
    return _store_doubao_profile_status(profile_name, profile, response_data, request_speaker, requested_custom)


def refresh_doubao_voice_profile(profile_name: str) -> dict:
    profile = _profile(profile_name)
    if not profile:
        raise RuntimeError("没有找到这个声音配置。")
    settings = load_settings()
    api_key = _require_doubao_api_key(settings)
    speaker_id = str(profile.get("doubao_speaker_id") or settings.get("doubao_speaker_id") or "").strip()
    custom_speaker_id = str(profile.get("doubao_custom_speaker_id") or "").strip()
    if not speaker_id and not custom_speaker_id:
        raise RuntimeError("这个声音样本尚未提交豆包声音复刻。")
    payload = {"speaker_id": "custom_speaker_id" if custom_speaker_id else speaker_id}
    if custom_speaker_id:
        payload["custom_speaker_id"] = custom_speaker_id
    response_data = _doubao_json_request(DOUBAO_VOICE_QUERY_URL, payload, api_key)
    return _store_doubao_profile_status(profile_name, profile, response_data, speaker_id, custom_speaker_id)


def _store_doubao_profile_status(
    profile_name: str,
    profile: dict,
    response_data: dict,
    speaker_id: str,
    custom_speaker_id: str,
) -> dict:
    status_code = int(response_data.get("status") or 0)
    model_types = sorted(
        {
            int(item.get("model_type"))
            for item in (response_data.get("speaker_status") or [])
            if isinstance(item, dict) and str(item.get("model_type", "")).isdigit()
        }
    )
    demo_audio = next(
        (
            str(item.get("demo_audio") or "")
            for item in (response_data.get("speaker_status") or [])
            if isinstance(item, dict) and item.get("demo_audio") and int(item.get("model_type") or 0) in {4, 5}
        ),
        "",
    )
    profile["doubao_speaker_id"] = str(response_data.get("speaker_id") or speaker_id or "").strip()
    profile["doubao_custom_speaker_id"] = custom_speaker_id
    profile["doubao_status_code"] = status_code
    profile["doubao_status"] = {
        1: "training",
        2: "ready",
        3: "failed",
        4: "active",
    }.get(status_code, "unknown")
    profile["doubao_model_types"] = model_types
    profile["doubao_demo_audio"] = demo_audio
    profile["doubao_updated_at"] = datetime.now(timezone.utc).isoformat()
    profile_dir = _profile_dir(profile_name)
    if profile_dir is None:
        raise RuntimeError("Invalid voice profile name")
    manifest_path = profile_dir / "manifest.json"
    _assert_safe_write_target(manifest_path, profile_dir)
    with _VOICE_PROFILE_LOCK:
        current = _read_manifest(manifest_path)
        if current:
            # A remote status response must not roll back a newer audio upload.
            media_changed = any(
                str(current.get(key) or "") != str(profile.get(key) or "")
                for key in ("reference_audio", "source_audio")
            )
            for key in ("reference_audio", "source_audio", "transcript", "name"):
                if key in current:
                    profile[key] = current[key]
            if media_changed:
                # The remote result belongs to an older sample revision. Keep
                # the replacement's explicit retraining requirement instead.
                for key in (
                    "doubao_speaker_id",
                    "doubao_custom_speaker_id",
                    "doubao_status_code",
                    "doubao_status",
                    "doubao_model_types",
                    "doubao_demo_audio",
                    "doubao_updated_at",
                ):
                    if key in current:
                        profile[key] = current[key]
        _atomic_write_json(manifest_path, profile)
    status = doubao_voice_status(profile_name)
    status["available_training_times"] = response_data.get("available_training_times")
    status["demo_audio"] = demo_audio
    return status


def _synthesize_doubao(text: str, output_path: Path, voice_profile: str) -> Path:
    clean_text = str(text or "").strip()
    if not clean_text:
        raise RuntimeError("文案不能为空。")
    settings = load_settings()
    api_key = _require_doubao_api_key(settings)
    preset_speaker_id = ""
    if str(voice_profile or "").startswith("preset:"):
        preset_speaker_id = str(voice_profile).split(":", 1)[1].strip()
    profile = _profile(voice_profile) if voice_profile and not preset_speaker_id else None
    custom_speaker_id = str((profile or {}).get("doubao_custom_speaker_id") or "").strip()
    speaker_id = str(
        preset_speaker_id
        or custom_speaker_id
        or (profile or {}).get("doubao_speaker_id")
        or settings.get("doubao_speaker_id")
        or ""
    ).strip()
    if not speaker_id:
        raise RuntimeError("没有可用的豆包 Speaker ID。请先在声音配置里训练音色，或填写默认 Speaker ID。")
    has_profile_speaker = bool((profile or {}).get("doubao_custom_speaker_id") or (profile or {}).get("doubao_speaker_id"))
    if has_profile_speaker and int((profile or {}).get("doubao_status_code") or 0) not in DOUBAO_READY_STATUSES:
        raise RuntimeError("当前声音样本的豆包音色尚未训练完成，请先刷新复刻状态。")

    resource_id = DOUBAO_CLONE_RESOURCE_ID if has_profile_speaker else DOUBAO_PRESET_RESOURCE_ID
    model = str(settings.get("doubao_voice_model") or "seed-tts-2.0-standard")
    speech_rate = int(settings.get("doubao_speech_rate") or 0)
    loudness_rate = int(settings.get("doubao_loudness_rate") or 0)
    pcm_parts: list[bytes] = []
    total_pcm_bytes = 0
    for part in _split_doubao_text(clean_text):
        payload = {
            "user": {"uid": "yunyu-shortvideo-factory"},
            "req_params": {
                "text": part,
                "speaker": speaker_id,
                "model": model,
                "audio_params": {
                    "format": "pcm",
                    "sample_rate": DOUBAO_SAMPLE_RATE,
                    "speech_rate": speech_rate,
                    "loudness_rate": loudness_rate,
                },
                "additions": json.dumps(
                    {"disable_markdown_filter": False, "explicit_language": "zh-cn"},
                    ensure_ascii=False,
                ),
            },
        }
        pcm_part = _doubao_synthesize_chunk(payload, api_key, resource_id)
        total_pcm_bytes += len(pcm_part)
        if total_pcm_bytes > DOUBAO_MAX_SYNTHESIS_AUDIO_BYTES:
            raise RuntimeError("豆包语音返回的音频超过安全大小限制，请缩短文案后重试。")
        pcm_parts.append(pcm_part)
    if not pcm_parts or not any(pcm_parts):
        raise RuntimeError("豆包语音接口没有返回有效音频。")
    silence = b"\x00\x00" * int(DOUBAO_SAMPLE_RATE * 0.08)
    pcm = silence.join(pcm_parts)
    with wave.open(str(output_path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(DOUBAO_SAMPLE_RATE)
        wav_file.writeframes(pcm)
    return output_path


def _doubao_synthesize_chunk(payload: dict, api_key: str, resource_id: str = DOUBAO_CLONE_RESOURCE_ID) -> bytes:
    request_id = str(uuid4())
    headers = {
        "Content-Type": "application/json",
        "X-Api-Key": api_key,
        "X-Api-Resource-Id": resource_id,
        "X-Api-Request-Id": request_id,
    }
    try:
        response = _doubao_post(
            DOUBAO_TTS_URL,
            headers=headers,
            json=payload,
            stream=True,
            timeout=(15, 180),
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"豆包语音服务连接失败：{str(exc)[:300]}") from exc
    try:
        if 300 <= response.status_code < 400:
            raise RuntimeError("豆包语音服务重定向已被拒绝。")
        if response.status_code != 200:
            raise RuntimeError(_doubao_response_error(response, "豆包语音合成失败"))

        audio_parts: list[bytes] = []
        total_audio_bytes = 0
        finished = False
        for event in _iter_concatenated_json(response):
            code = int(event.get("code") or 0)
            if code == 20000000:
                finished = True
                continue
            if code != 0:
                message = str(event.get("message") or "unknown error")
                logid = response.headers.get("X-Tt-Logid", "")
                suffix = f"；LogID：{logid}" if logid else ""
                raise RuntimeError(f"豆包语音合成失败：{message}{suffix}")
            encoded = event.get("data")
            if encoded:
                try:
                    audio_part = base64.b64decode(encoded, validate=True)
                except Exception as exc:
                    raise RuntimeError("豆包语音返回了无法解析的音频数据。") from exc
                total_audio_bytes += len(audio_part)
                if total_audio_bytes > DOUBAO_MAX_STREAM_AUDIO_BYTES:
                    raise RuntimeError("豆包语音单段响应超过安全大小限制，请缩短文案后重试。")
                audio_parts.append(audio_part)
        if not finished or not audio_parts:
            logid = response.headers.get("X-Tt-Logid", "")
            suffix = f"；LogID：{logid}" if logid else ""
            raise RuntimeError(f"豆包语音合成未正常结束或没有音频数据{suffix}")
        return b"".join(audio_parts)
    finally:
        _close_doubao_response(response)


def _iter_concatenated_json(response: requests.Response, *, max_buffer_chars: int = DOUBAO_MAX_JSON_BUFFER_CHARS):
    utf8_decoder = codecs.getincrementaldecoder("utf-8")()
    json_decoder = json.JSONDecoder()
    buffer = ""
    for chunk in response.iter_content(chunk_size=8192):
        if not chunk:
            continue
        buffer += utf8_decoder.decode(chunk)
        if len(buffer) > max_buffer_chars:
            raise RuntimeError("豆包语音响应帧超过安全大小限制。")
        buffer, objects = _decode_json_buffer(buffer, json_decoder, final=False)
        yield from objects
    buffer += utf8_decoder.decode(b"", final=True)
    buffer, objects = _decode_json_buffer(buffer, json_decoder, final=True)
    yield from objects
    if buffer.strip():
        raise RuntimeError("豆包语音返回格式不完整，无法解析。")


def _decode_json_buffer(buffer: str, decoder: json.JSONDecoder, *, final: bool) -> tuple[str, list[dict]]:
    objects: list[dict] = []
    remaining = buffer
    while remaining:
        stripped = remaining.lstrip()
        if not stripped:
            return "", objects
        try:
            value, end = decoder.raw_decode(stripped)
        except json.JSONDecodeError:
            if final:
                return stripped, objects
            return remaining, objects
        if isinstance(value, dict):
            objects.append(value)
        remaining = stripped[end:]
    return remaining, objects


def _split_doubao_text(text: str, max_chars: int = 280) -> list[str]:
    sentences = [item.strip() for item in re.split(r"(?<=[。！？!?；;\n])", text) if item.strip()]
    if not sentences:
        sentences = [text.strip()]
    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        pieces = [sentence[index : index + max_chars] for index in range(0, len(sentence), max_chars)]
        for piece in pieces:
            if current and len(current) + len(piece) > max_chars:
                chunks.append(current)
                current = piece
            else:
                current += piece
    if current:
        chunks.append(current)
    return chunks


def _doubao_json_request(url: str, payload: dict, api_key: str) -> dict:
    headers = {
        "Content-Type": "application/json",
        "X-Api-Key": api_key,
        "X-Api-Request-Id": str(uuid4()),
    }
    try:
        response = _doubao_post(url, headers=headers, json=payload, timeout=(15, 180))
    except requests.RequestException as exc:
        raise RuntimeError(f"豆包声音复刻服务连接失败：{str(exc)[:300]}") from exc
    try:
        if 300 <= response.status_code < 400:
            raise RuntimeError("豆包声音复刻服务重定向已被拒绝。")
        if response.status_code != 200:
            raise RuntimeError(_doubao_response_error(response, "豆包声音复刻请求失败"))
        data = response.json()
    except ValueError as exc:
        raise RuntimeError("豆包声音复刻返回了无法解析的数据。") from exc
    finally:
        _close_doubao_response(response)
    if not isinstance(data, dict):
        raise RuntimeError("豆包声音复刻返回格式不正确。")
    if int(data.get("code") or 0) not in {0, 20000000}:
        raise RuntimeError(f"豆包声音复刻失败：{str(data.get('message') or data.get('code'))[:300]}")
    return data


def _doubao_post(url: str, **kwargs) -> requests.Response:
    """Call the fixed official endpoint without inheriting host proxy settings."""
    session = safe_outbound_session()
    try:
        response = session.post(url, allow_redirects=False, **kwargs)
    except Exception:
        session.close()
        raise
    # Streaming synthesis needs the session open until the response body is
    # consumed. Attach it only as private transport cleanup state.
    setattr(response, "_yunyu_session", session)
    return response


def _close_doubao_response(response: requests.Response) -> None:
    try:
        response.close()
    finally:
        session = getattr(response, "_yunyu_session", None)
        if session is not None:
            session.close()


def _doubao_response_error(response: requests.Response, prefix: str) -> str:
    message = ""
    try:
        data = response.json()
        if isinstance(data, dict):
            message = str(data.get("message") or data.get("code") or "")
    except ValueError:
        message = response.text[:300]
    logid = response.headers.get("X-Tt-Logid", "")
    details = f"：{message}" if message else f"（HTTP {response.status_code}）"
    return f"{prefix}{details}" + (f"；LogID：{logid}" if logid else "")


def _doubao_api_key(settings: dict | None = None) -> str:
    current = settings or load_settings()
    return str(os.getenv("DOUBAO_SPEECH_API_KEY") or current.get("doubao_speech_api_key") or "").strip()


def _require_doubao_api_key(settings: dict | None = None) -> str:
    api_key = _doubao_api_key(settings)
    if not api_key:
        raise RuntimeError("未配置豆包语音 API Key。请在配置中心填写，或设置 DOUBAO_SPEECH_API_KEY。")
    return api_key


def _validate_custom_speaker_id(value: str) -> None:
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{6,254}[A-Za-z0-9]", value):
        raise RuntimeError("自定义音色代号需为 8-256 位，以字母开头，只能包含字母、数字、-、_，且不能以 - 或 _ 结尾。")
    forbidden_prefix = re.compile(
        r"^(S_|ICL_|MIX_|DiT_|BV|[a-z]{2}_|(wvae|moon|mercury|venus|earth|mars|jupiter|saturn|uranus|neptune|pluto|umm)_)",
        re.IGNORECASE,
    )
    if forbidden_prefix.search(value) or re.search(r"_(bigtts|bigtts_cc|tob|cs_tob|streaming)$", value, re.IGNORECASE):
        raise RuntimeError("这个自定义音色代号与官方保留命名冲突，请换一个名称。")


def _synthesize_voxcpm(text: str, output_path: Path, voice_profile: str, voice_clone_mode: str = "voice") -> Path:
    profile = _profile(voice_profile)
    if not profile:
        raise RuntimeError("未找到声音配置，请先上传参考音频。")
    reference_path = _profile_audio_path(profile, voice_profile)
    if not reference_path or reference_path.stat().st_size <= 1024:
        raise RuntimeError("Voice profile has no usable reference audio")
    model_status = voxcpm_model_status()
    if not model_status.get("ok"):
        raise RuntimeError(str(model_status.get("message") or "VoxCPM2 is not available on this machine"))
    configure_model_cache_env()
    try:
        from voxcpm import VoxCPM  # type: ignore
        import soundfile as sf  # type: ignore
    except Exception as exc:
        raise RuntimeError("VoxCPM2 未安装。请先双击 安装VoxCPM2声音克隆.bat。") from exc

    try:
        model = VoxCPM.from_pretrained(
            _voxcpm_model_ref(),
            load_denoiser=False,
            optimize=False,
            device=os.getenv("YUNYU_VOXCPM_DEVICE", "").strip() or None,
        )
    except BaseException as exc:
        raise RuntimeError(_voxcpm_model_load_error(exc)) from exc
    transcript = str(profile.get("transcript") or "").strip()
    if voice_clone_mode == "dialect":
        if not transcript:
            raise RuntimeError("方言/口音保留模式需要填写参考音频逐字稿，否则模型无法学习说话方式。")
        kwargs = {
            "text": text,
            "prompt_wav_path": str(reference_path),
            "prompt_text": transcript,
        }
    else:
        kwargs = {"text": text, "reference_wav_path": str(reference_path)}
    if transcript and voice_clone_mode != "dialect":
        kwargs["prompt_wav_path"] = str(reference_path)
        kwargs["prompt_text"] = transcript
    try:
        wav = model.generate(**kwargs)
    except Exception as exc:
        raise RuntimeError(
            "VoxCPM2 读取参考音频失败。请重新上传声音样本，系统会自动转成标准 WAV；"
            "如果仍失败，建议上传 10-30 秒清晰人声、少背景音乐的 wav/mp3/m4a。"
        ) from exc
    sf.write(str(output_path), wav, model.tts_model.sample_rate)
    return output_path


def _voxcpm_model_load_error(exc: BaseException) -> str:
    raw = str(exc)
    lowered = raw.lower()
    network_markers = (
        "connecttimeout",
        "readtimeout",
        "winerror 10060",
        "max retries",
        "huggingface",
        "hub",
        "snapshot",
        "local disk",
        "connection",
    )
    if any(marker in lowered for marker in network_markers):
        return (
            "VoxCPM2 模型文件未在本机缓存完整，软件尝试联网补下载时连接超时。"
            "请先确认网络能访问 Hugging Face，或把 openbmb/VoxCPM2 模型完整下载到本机缓存后再生成；"
            "本机默认会优先使用 HF 镜像 https://hf-mirror.com；"
            "如果刚换过网络或开关过代理，请重启软件后再试。原始错误摘要："
            f"{raw[:500]}"
        )
    return f"VoxCPM2 模型加载失败：{raw[:500]}"


def voxcpm_model_status() -> dict:
    configure_model_cache_env()
    installed = importlib.util.find_spec("voxcpm") is not None
    import_error = "" if installed else "VoxCPM2 Python package is not installed."
    cache_dir = _hf_model_cache_dir()
    local_dir = _voxcpm_local_model_dir()
    snapshots_dir = cache_dir / "snapshots"
    snapshots = []
    if snapshots_dir.exists():
        snapshots = [p for p in snapshots_dir.iterdir() if p.is_dir()]
    has_local_model = _looks_like_local_voxcpm_model(local_dir)
    has_cache = bool(snapshots)
    ok_model = has_local_model or has_cache
    memory_total = _physical_memory_bytes()
    model_bytes = _model_weight_bytes(local_dir) if has_local_model else 0
    memory_limited = bool(has_local_model and memory_total and memory_total < max(48 * 1024**3, model_bytes * 8))
    if installed and ok_model and memory_limited:
        status = "insufficient_memory"
    else:
        status = "ready" if installed and ok_model else ("missing_model" if installed else "missing_package")
    if status == "ready":
        message = "VoxCPM2 已安装，且本机已有模型缓存。"
    elif status == "insufficient_memory":
        message = "VoxCPM2 \u6a21\u578b\u6587\u4ef6\u5b58\u5728\uff0c\u4f46\u672c\u673a\u7269\u7406\u5185\u5b58\u4f4e\u4e8e\u4fdd\u5b88\u542f\u52a8\u95e8\u69db\uff0c\u65e0\u6cd5\u7a33\u5b9a\u52a0\u8f7d\uff1b\u8bf7\u6539\u7528\u8c46\u5305\u4e91\u7aef\u58f0\u97f3\uff0c\u6216\u91ca\u653e\u8d44\u6e90\u540e\u7531\u7ba1\u7406\u5458\u91cd\u65b0\u68c0\u6d4b\u3002"
    elif status == "missing_package":
        message = "VoxCPM2 依赖未安装，请先运行安装脚本。"
    else:
        message = "VoxCPM2 已安装，但本机没有模型缓存；首次生成会联网下载 openbmb/VoxCPM2，网络超时会导致克隆失败。"
    return {
        "ok": status == "ready",
        "status": status,
        "installed": installed,
        "has_cache": ok_model,
        "has_hf_cache": has_cache,
        "has_local_model": has_local_model,
        "local_model_dir": str(local_dir),
        "cache_dir": str(cache_dir),
        "snapshot_count": len(snapshots),
        "memory_total_bytes": memory_total,
        "model_weight_bytes": model_bytes,
        "hf_endpoint": os.environ.get("HF_ENDPOINT", ""),
        "model_cache_root": str(MODEL_CACHE_ROOT),
        "message": message,
        "import_error": import_error,
    }


def _model_weight_bytes(path: Path) -> int:
    total = 0
    for item in path.glob("*.safetensors"):
        try:
            total += item.stat().st_size
        except OSError:
            continue
    return total


def _physical_memory_bytes() -> int:
    if os.name != "nt":
        return 0

    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_ulong),
            ("memory_load", ctypes.c_ulong),
            ("total_phys", ctypes.c_ulonglong),
            ("avail_phys", ctypes.c_ulonglong),
            ("total_page", ctypes.c_ulonglong),
            ("avail_page", ctypes.c_ulonglong),
            ("total_virtual", ctypes.c_ulonglong),
            ("avail_virtual", ctypes.c_ulonglong),
            ("avail_extended", ctypes.c_ulonglong),
        ]

    status = MemoryStatusEx()
    status.length = ctypes.sizeof(MemoryStatusEx)
    try:
        return int(ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) and status.total_phys)
    except (AttributeError, OSError):
        return 0


def _hf_model_cache_dir() -> Path:
    explicit = os.getenv("HUGGINGFACE_HUB_CACHE", "").strip()
    if explicit:
        return Path(explicit) / "models--openbmb--VoxCPM2"
    hf_home = os.getenv("HF_HOME", "").strip()
    if hf_home:
        return Path(hf_home) / "hub" / "models--openbmb--VoxCPM2"
    return Path.home() / ".cache" / "huggingface" / "hub" / "models--openbmb--VoxCPM2"


def _voxcpm_local_model_dir() -> Path:
    return Path(os.getenv("YUNYU_VOXCPM_MODEL_PATH", "").strip() or (MODEL_CACHE_ROOT / "voxcpm2"))


def _voxcpm_model_ref() -> str:
    local_dir = _voxcpm_local_model_dir()
    if _looks_like_local_voxcpm_model(local_dir):
        return str(local_dir)
    return "openbmb/VoxCPM2"


def _looks_like_local_voxcpm_model(path: Path) -> bool:
    if not path.exists() or not path.is_dir():
        return False
    markers = {"config.json", "model.safetensors", "pytorch_model.bin"}
    names = {item.name for item in path.iterdir() if item.is_file()}
    if names & markers:
        return True
    return any(item.suffix.lower() in {".bin", ".pt", ".pth", ".safetensors"} for item in path.rglob("*") if item.is_file())


def _normalize_reference_audio(source_path: Path, output_path: Path) -> None:
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    result = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-y",
            "-i",
            str(source_path),
            "-ac",
            "1",
            "-ar",
            "24000",
            "-sample_fmt",
            "s16",
            str(output_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    if result.returncode != 0 or not output_path.exists() or output_path.stat().st_size <= 1024:
        raise RuntimeError(f"参考音频转换 WAV 失败：{result.stderr[-1000:]}")


def _synthesize_windows_sapi(text: str, output_path: Path) -> Path:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        text_path = tmp_dir / "script.txt"
        ps_path = tmp_dir / "speak.ps1"
        text_path.write_text(text, encoding="utf-8")
        ps_path.write_text(
            """
param([string]$TextPath, [string]$OutPath)
Add-Type -AssemblyName System.Speech
$text = Get-Content -LiteralPath $TextPath -Raw -Encoding UTF8
$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer
$speaker.Rate = 1
$speaker.Volume = 100
$speaker.SetOutputToWaveFile($OutPath)
$speaker.Speak($text)
$speaker.Dispose()
""".strip(),
            encoding="utf-8",
        )
        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps_path),
                str(text_path),
                str(output_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr or "Windows 本地语音生成失败。")
    return output_path
