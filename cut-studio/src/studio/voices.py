"""Voice profiles, provider adapters and normalized per-beat WAV output."""

from __future__ import annotations

import base64
import binascii
import codecs
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from threading import RLock
from typing import Any
from urllib.parse import urljoin, urlsplit
from uuid import uuid4
import wave

import requests

from .config import SettingsStore, atomic_writer, public_voice_endpoint, validate_base_url
from .db import Database
from .models import qwen_tts, transcribe_reference
from .processes import media_binary, tool_environment


SAMPLE_RATE = 24_000
_MAX_AUDIO = 64 * 1024 * 1024
_MAX_RESPONSE = 96 * 1024 * 1024
_MAX_REFERENCE_SECONDS = 300
_PROTOCOLS = {"custom_openai", "custom_sovits", "custom_http"}
_DEFAULT_MODELS = {
    "mlx_qwen3": "Qwen3-TTS-12Hz-1.7B-Base",
    "aliyun_bailian": "qwen-audio-3.1-tts-plus",
    "minimax": "speech-02-hd",
    "fish_audio": "s3-pro",
    "doubao": "seed-tts-2.0-standard",
    "custom_endpoint": "",
    "edge_preset": "zh-CN-XiaoxiaoNeural",
}
_DOUBAO_RESOURCE = "seed-icl-2.0"
_PLACEHOLDER = re.compile(r"\{\{(text|ref_text|ref_audio_base64|ref_audio_data_uri|voice_id|model|api_key)\}\}")


class VoiceError(RuntimeError):
    """A provider or media conversion failed."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize(source: Path, output: Path, *, reference: bool = False) -> dict[str, Any]:
    limit = ["-t", str(_MAX_REFERENCE_SECONDS + 1)] if reference else []
    try:
        result = subprocess.run(
            [
                media_binary("ffmpeg"), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                "-protocol_whitelist", "file,pipe", "-i", str(source.resolve()), "-map", "0:a:0",
                *limit, "-ar", str(SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav",
                str(output.resolve()),
            ],
            cwd=output.parent, env=tool_environment(default_path=""), capture_output=True, text=True, timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise VoiceError("无法完成 FFmpeg 音频转换。") from error
    if result.returncode:
        raise VoiceError(f"FFmpeg 音频转换失败。{result.stderr.strip()}")
    info = _metrics(output)
    if reference and info["duration"] > _MAX_REFERENCE_SECONDS:
        raise ValueError(f"声音参考最长 {_MAX_REFERENCE_SECONDS} 秒。")
    return info


def _metrics(path: Path) -> dict[str, Any]:
    import numpy as np
    import soundfile as sf

    try:
        samples, sample_rate = sf.read(path, dtype="float32")
    except (OSError, RuntimeError) as error:
        raise VoiceError("声音引擎生成了无法读取的音频。") from error
    if not len(samples) or sample_rate != SAMPLE_RATE or samples.ndim != 1:
        raise VoiceError("声音引擎未生成有效的 24 kHz 单声道 WAV。")
    absolute = np.abs(samples)
    highest = float(absolute.max())
    peaks = [
        round(float(piece.max()) / highest, 3) if piece.size and highest else 0.0
        for piece in np.array_split(absolute, 64)
    ]
    return {"duration": len(samples) / sample_rate, "waveform_peaks": peaks, "sample_rate": sample_rate}


def _wave(pcm: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    if len(pcm) % 2 or not pcm or not 8_000 <= sample_rate <= 192_000:
        raise VoiceError("提供方返回的 PCM 数据或采样率无效。")
    output = BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return output.getvalue()


def _relative_path(path: str) -> str:
    parsed = urlsplit(path)
    if (
        not path.startswith("/") or path.startswith("//") or parsed.scheme or parsed.netloc
        or parsed.query or parsed.fragment or "\\" in path
        or any(character.isspace() or ord(character) < 32 for character in path)
    ):
        raise ValueError("接口路径必须为 API 基准地址下的相对路径，例如 /audio/speech。")
    return path


def _url(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + _relative_path(path)


@contextmanager
def _response(method: str, url: str, **params: Any) -> Iterator[requests.Response]:
    with requests.Session() as session:
        session.trust_env = False
        try:
            with session.request(
                method, url, allow_redirects=False, timeout=(10, 90), stream=True, **params,
            ) as response:
                if not 200 <= response.status_code < 300:
                    raise VoiceError(f"声音提供方返回 HTTP {response.status_code}。")
                yield response
        except requests.RequestException:
            raise VoiceError("无法连接声音提供方或读取响应。") from None


def _read(response: requests.Response, limit: int = _MAX_RESPONSE) -> bytes:
    content = bytearray()
    for chunk in response.iter_content(65536):
        content.extend(chunk)
        if len(content) > limit:
            raise VoiceError("声音提供方返回的数据超过大小限制。")
    return bytes(content)


def _json(content: bytes) -> dict[str, Any]:
    try:
        value = json.loads(content)
    except (UnicodeError, ValueError):
        raise VoiceError("声音提供方返回的 JSON 无效。") from None
    if not isinstance(value, dict):
        raise VoiceError("声音提供方返回的 JSON 结构无效。")
    return value


def _post_json(url: str, **params: Any) -> dict[str, Any]:
    with _response("POST", url, **params) as response:
        return _json(_read(response))


def _remote_audio(url: str, origin: str) -> bytes:
    target = urljoin(origin + "/", url)
    try:
        parsed = urlsplit(target)
        port = parsed.port
    except ValueError:
        raise VoiceError("声音提供方返回的音频地址无效。") from None
    if (
        parsed.scheme not in {"http", "https"} or not parsed.hostname or port == 0
        or parsed.username is not None or parsed.password is not None or parsed.fragment
    ):
        raise VoiceError("声音提供方返回的音频地址无效。")
    with _response("GET", target) as response:
        return _read(response, _MAX_AUDIO)


def _base64_audio(value: str) -> bytes:
    if value.startswith("data:"):
        prefix, separator, value = value.partition(",")
        if not separator or ";base64" not in prefix:
            raise VoiceError("声音提供方返回的 Base64 音频无效。")
    try:
        return base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        raise VoiceError("声音提供方返回的 Base64 音频无效。") from None


def _audio_response(base: str, path: str, *, pcm_rate: int | None = None, **params: Any) -> bytes:
    with _response("POST", _url(base, path), **params) as response:
        body = _read(response)
        mime = response.headers.get("Content-Type", "").lower()
    if "json" in mime or body.lstrip().startswith(b"{"):
        record = _json(body)
        value = record.get("data")
        if isinstance(value, dict):
            record = value
        if isinstance(record.get("audio_url"), str):
            return _remote_audio(record["audio_url"], base)
        if isinstance(record.get("audio_base64"), str):
            return _base64_audio(record["audio_base64"])
        raise VoiceError("声音接口的 JSON 未包含 audio_url 或 audio_base64。")
    if pcm_rate is not None and not body.startswith((b"RIFF", b"RF64", b"ID3", b"OggS", b"fLaC")):
        return _wave(body, pcm_rate)
    return body


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"} if key else {}


def _format_value(template: Any, variables: Mapping[str, str]) -> Any:
    if isinstance(template, str):
        return _PLACEHOLDER.sub(lambda token: variables.get(token[1], ""), template)
    if isinstance(template, list):
        return [_format_value(value, variables) for value in template]
    if isinstance(template, dict):
        return {key: _format_value(value, variables) for key, value in template.items()}
    return template


def _reference_base64(reference: Path | None) -> str:
    return base64.b64encode(reference.read_bytes()).decode("ascii") if reference else ""


def _voice_id(profile: dict) -> str:
    return str(profile.get("external_voice_id") or "")


def _enroll_aliyun(base: str, key: str, profile: dict, reference: Path) -> str:
    result = _post_json(
        _url(base, "/services/audio/tts/customization"), headers=_auth(key),
        json={"model": "voice-enrollment", "input": {
            "action": "create_voice", "target_model": profile["model_name"],
            "prefix": "yunyu", "audio": "data:audio/wav;base64," + _reference_base64(reference),
        }},
    )
    voice = result.get("output", {}).get("voice_id")
    if not isinstance(voice, str) or not voice:
        raise VoiceError("百炼音色注册没有返回 voice_id。")
    return voice


def _aliyun(base: str, key: str, profile: dict, text: str) -> bytes:
    response = _post_json(
        _url(base, "/services/audio/tts/SpeechSynthesizer"), headers=_auth(key),
        json={"model": profile["model_name"], "input": {
            "text": text, "voice": _voice_id(profile), "format": "wav", "sample_rate": SAMPLE_RATE,
        }},
    )
    url = response.get("output", {}).get("audio", {}).get("url")
    if not isinstance(url, str) or not url:
        raise VoiceError("百炼合成未返回音频。请核对音色已就绪并与合成模型匹配。")
    return _remote_audio(url, base)


def _minimax_ok(result: dict) -> None:
    if result.get("base_resp", {}).get("status_code") != 0:
        raise VoiceError("MiniMax 拒绝了语音请求。")


def _enroll_minimax(base: str, key: str, profile: dict, reference: Path) -> str:
    with wave.open(str(reference), "rb") as sample:
        if sample.getnframes() < 10 * SAMPLE_RATE or reference.stat().st_size > 20 * 1024 * 1024:
            raise ValueError("MiniMax 参考音频须至少 10 秒且文件不超过 20 MB。")
    with reference.open("rb") as audio:
        upload = _post_json(
            _url(base, "/v1/files/upload"), headers=_auth(key),
            data={"purpose": "voice_clone"}, files={"file": ("reference.wav", audio, "audio/wav")},
        )
    _minimax_ok(upload)
    source_id = upload.get("file", {}).get("file_id")
    if source_id is None:
        raise VoiceError("MiniMax 上传结果缺少 file_id。")
    voice = "yunyu" + profile["id"]
    result = _post_json(
        _url(base, "/v1/voice_clone"), headers=_auth(key), json={"file_id": source_id, "voice_id": voice},
    )
    _minimax_ok(result)
    return voice


def _minimax(base: str, key: str, profile: dict, text: str) -> bytes:
    result = _post_json(
        _url(base, "/v1/t2a_v2"), headers=_auth(key),
        json={
            "model": profile["model_name"], "text": text, "stream": False, "output_format": "hex",
            "voice_setting": {"voice_id": _voice_id(profile)},
            "audio_setting": {"format": "wav", "sample_rate": SAMPLE_RATE, "channel": 1},
        },
    )
    _minimax_ok(result)
    try:
        return bytes.fromhex(result["data"]["audio"])
    except (KeyError, TypeError, ValueError):
        raise VoiceError("MiniMax 未返回有效的十六进制音频。") from None


def _enroll_fish(base: str, key: str, profile: dict, reference: Path) -> str:
    with reference.open("rb") as audio:
        result = _post_json(
            _url(base, "/model"), headers=_auth(key),
            data={
                "type": "tts", "title": profile["name"], "train_mode": "fast",
                "visibility": "private", "texts": profile["ref_text"],
            },
            files={"voices": ("reference.wav", audio, "audio/wav")},
        )
    voice = result.get("_id")
    if not isinstance(voice, str) or not voice:
        raise VoiceError("Fish Audio 注册结果缺少音色 ID。")
    return voice


def _fish(base: str, key: str, profile: dict, text: str) -> bytes:
    return _audio_response(
        base, "/v1/tts", headers={**_auth(key), "model": profile["model_name"]},
        json={"text": text, "reference_id": _voice_id(profile), "format": "wav", "sample_rate": SAMPLE_RATE},
    )


def _doubao_headers(key: str) -> dict[str, str]:
    return {"X-Api-Key": key, "X-Api-Request-Id": str(uuid4())}


def _doubao_json(base: str, key: str, path: str, payload: dict) -> dict:
    response = _post_json(_url(base, path), headers=_doubao_headers(key), json=payload)
    if str(response.get("code", 0)) not in {"0", "20000000"}:
        raise VoiceError("豆包声音复刻接口拒绝了请求。")
    return response


def _enroll_doubao(base: str, key: str, profile: dict, reference: Path) -> str:
    if reference.stat().st_size > 10 * 1024 * 1024:
        raise ValueError("豆包声音复刻参考音频不能超过 10 MB。")
    voice = "YunyuVoice_" + profile["id"][:12]
    result = _doubao_json(base, key, "/api/v3/tts/voice_clone", {
        "speaker_id": "custom_speaker_id", "custom_speaker_id": voice,
        "audio": {"data": _reference_base64(reference), "format": "wav"},
        "language": 0, "text": profile["ref_text"],
        "extra_params": {"enable_audio_denoise": False, "enable_crop_by_asr": True},
    })
    if str(result.get("status")) == "3":
        raise VoiceError("豆包未能训练音色。")
    return voice


def _doubao_events(response: requests.Response) -> Iterator[dict[str, Any]]:
    utf8 = codecs.getincrementaldecoder("utf-8")()
    decoder = json.JSONDecoder()
    buffer = ""
    try:
        for chunk in response.iter_content(8192):
            buffer += utf8.decode(chunk)
            if len(buffer) > 2 * 1024 * 1024:
                raise VoiceError("豆包语音响应帧过大。")
            buffer = buffer.lstrip()
            while buffer:
                try:
                    value, end = decoder.raw_decode(buffer)
                except ValueError:
                    break
                if not isinstance(value, dict):
                    raise VoiceError("豆包返回了无效的合成事件。")
                yield value
                buffer = buffer[end:].lstrip()
        if (buffer + utf8.decode(b"", final=True)).strip():
            raise VoiceError("豆包语音事件不完整。")
    except UnicodeError:
        raise VoiceError("豆包返回了无效的语音事件编码。") from None


def _sentence_parts(text: str, size: int) -> Iterator[str]:
    current = ""
    for sentence in re.split(r"(?<=[。！？!?；;\n])", text):
        for start in range(0, len(sentence), size):
            fragment = sentence[start:start + size]
            if current and len(current) + len(fragment) > size:
                yield current
                current = ""
            current += fragment
    if current:
        yield current


def _doubao(base: str, key: str, profile: dict, text: str) -> bytes:
    voice = _voice_id(profile)
    if voice.startswith("YunyuVoice_"):
        status = _doubao_json(base, key, "/api/v3/tts/get_voice", {
            "speaker_id": "custom_speaker_id", "custom_speaker_id": voice,
        })
        if str(status.get("status")) not in {"2", "4"}:
            raise VoiceError("豆包音色尚未就绪。")
    pcm = bytearray()
    for part in _sentence_parts(text, 280):
        if pcm:
            pcm.extend(b"\x00\x00" * int(SAMPLE_RATE * 0.08))
        headers = {**_doubao_headers(key), "X-Api-Resource-Id": _DOUBAO_RESOURCE}
        finished = False
        size_before = len(pcm)
        payload = {"user": {"uid": "yunyu-cut-studio"}, "req_params": {
            "text": part, "speaker": voice, "model": profile["model_name"],
            "audio_params": {"format": "pcm", "sample_rate": SAMPLE_RATE, "speech_rate": 0, "loudness_rate": 0},
            "additions": json.dumps({"disable_markdown_filter": False, "explicit_language": "zh-cn"}),
        }}
        with _response(
            "POST", _url(base, "/api/v3/tts/unidirectional"), headers=headers, json=payload,
        ) as response:
            for event in _doubao_events(response):
                code = str(event.get("code", 0))
                if code == "20000000":
                    finished = True
                elif code != "0":
                    raise VoiceError("豆包语音合成失败。")
                elif isinstance(event.get("data"), str) and event["data"]:
                    pcm.extend(_base64_audio(event["data"]))
                    if len(pcm) > _MAX_AUDIO:
                        raise VoiceError("豆包合成音频超过大小限制。")
        if not finished or len(pcm) == size_before:
            raise VoiceError("豆包合成未正常结束或没有音频。")
    return _wave(bytes(pcm))


_ENROLL = {
    "aliyun_bailian": _enroll_aliyun, "minimax": _enroll_minimax,
    "fish_audio": _enroll_fish, "doubao": _enroll_doubao,
}
_CLOUD = {
    "aliyun_bailian": _aliyun, "minimax": _minimax, "fish_audio": _fish, "doubao": _doubao,
}


def _registration(endpoint: dict, profile: dict, reference: Path) -> str:
    settings = endpoint["config"]
    with reference.open("rb") as file:
        body = _post_json(
            _url(endpoint["base_url"], settings.get("registration_path", "/uploads/audio/voice")),
            headers=_auth(endpoint["api_key"]),
            data={"customName": profile["name"], "model": profile["model_name"], "text": profile["ref_text"]},
            files={"file": ("reference.wav", file, "audio/wav")},
        )
    voice = body.get("data") if isinstance(body.get("data"), dict) else body
    voice = voice.get("id") or voice.get("voice_id") or voice.get("voice") or voice.get("uri")
    if not isinstance(voice, str) or not voice:
        raise VoiceError("自定义接口注册结果缺少音色 ID。")
    return voice


def _custom_openai(endpoint: dict, profile: dict, text: str, reference: Path | None) -> bytes:
    config = endpoint["config"]
    if not profile["model_name"]:
        raise ValueError("OpenAI 兼容接口需要设置模型名称。")
    return _audio_response(
        endpoint["base_url"], config.get("speech_path", "/audio/speech"),
        headers=_auth(endpoint["api_key"]), json={
            "model": profile["model_name"], "input": text,
            "voice": _voice_id(profile) or config.get("voice", "alloy"), "response_format": "wav",
        },
    )


def _custom_sovits(endpoint: dict, profile: dict, text: str, reference: Path | None) -> bytes:
    config = endpoint["config"]
    base = endpoint["base_url"]
    headers = _auth(endpoint["api_key"])
    variant = config.get("variant", "gpt_sovits")
    if variant == "gpt_sovits":
        ref_path = config.get("reference_path")
        if not ref_path and reference and urlsplit(base).hostname in {"127.0.0.1", "localhost", "::1"}:
            ref_path = str(reference)
        if not ref_path:
            raise ValueError("GPT-SoVITS 需要推理服务可访问的 reference_path。")
        return _audio_response(base, config.get("path", "/tts"), headers=headers, json={
            "text": text, "text_lang": config.get("text_lang", "zh"), "ref_audio_path": ref_path,
            "prompt_text": profile["ref_text"], "prompt_lang": config.get("prompt_lang", "zh"),
            "text_split_method": config.get("text_split_method", "cut5"), "media_type": "wav",
            "streaming_mode": False,
        })
    if not reference:
        raise ValueError("此自建语音协议需要上传参考音频。")
    with reference.open("rb") as file:
        if variant == "cosyvoice":
            return _audio_response(
                base, config.get("path", "/inference_zero_shot"), headers=headers,
                data={"tts_text": text, "prompt_text": profile["ref_text"]},
                files={"prompt_wav": ("reference.wav", file, "audio/wav")},
                pcm_rate=int(config.get("sample_rate", SAMPLE_RATE)),
            )
        return _audio_response(
            base, config.get("path", "/tts"), headers=headers,
            data={config.get("text_field", "text"): text},
            files={config.get("file_field", "speaker_audio"): ("reference.wav", file, "audio/wav")},
        )


def _custom_http(endpoint: dict, profile: dict, text: str, reference: Path | None) -> bytes:
    config = endpoint["config"]
    encoded = _reference_base64(reference)
    variables = {
        "text": text, "ref_text": profile["ref_text"], "ref_audio_base64": encoded,
        "ref_audio_data_uri": "data:audio/wav;base64," + encoded if encoded else "",
        "voice_id": _voice_id(profile), "model": profile["model_name"],
    }
    headers = {
        **_auth(endpoint["api_key"]),
        **_format_value(config.get("headers", {}), {**variables, "api_key": endpoint["api_key"]}),
    }
    data = _format_value(config.get("body", {"text": "{{text}}", "voice_id": "{{voice_id}}"}), variables)
    base = endpoint["base_url"]
    path = config.get("path", "/tts")
    rate = int(config.get("sample_rate", SAMPLE_RATE)) if config.get("response_format") == "pcm" else None
    if config.get("request_type", "json") == "json":
        return _audio_response(base, path, headers=headers, json=data, pcm_rate=rate)
    form = {name: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False) for name, value in data.items()}
    fields = [(name, (None, value)) for name, value in form.items()]
    file_field = config.get("file_field", "reference")
    if reference and file_field:
        with reference.open("rb") as audio:
            fields.append((file_field, ("reference.wav", audio, "audio/wav")))
            return _audio_response(base, path, headers=headers, files=fields, pcm_rate=rate)
    if not fields:
        raise ValueError("Multipart 接口至少需要一个表单字段或参考文件。")
    return _audio_response(base, path, headers=headers, files=fields, pcm_rate=rate)


_CUSTOM = {
    "custom_openai": _custom_openai, "custom_sovits": _custom_sovits, "custom_http": _custom_http,
}


def _endpoint(
    name: str, protocol: str, *, base_url: str, api_key: str = "", model_name: str = "",
    config: Mapping[str, Any] | None = None,
) -> dict:
    if not name.strip() or protocol not in _PROTOCOLS:
        raise ValueError("请填写接口名称和受支持的语音协议。")
    if config is not None and not isinstance(config, Mapping):
        raise ValueError("自定义接口配置必须为 JSON 对象。")
    settings = dict(config or {})
    for field in ("path", "speech_path", "registration_path"):
        if field in settings:
            if not isinstance(settings[field], str):
                raise ValueError("自定义接口路径必须为字符串。")
            _relative_path(settings[field])
    if protocol == "custom_http":
        if settings.get("request_type", "json") not in {"json", "multipart"}:
            raise ValueError("自定义 HTTP 暂支持 JSON 或 Multipart 请求。")
        if not isinstance(settings.get("body", {}), dict) or not isinstance(settings.get("headers", {}), dict):
            raise ValueError("接口请求正文和请求头必须为 JSON 对象。")
        if any(not isinstance(value, str) for value in settings.get("headers", {}).values()):
            raise ValueError("接口请求头的值必须为字符串。")
    if protocol == "custom_sovits" and settings.get("variant", "gpt_sovits") not in {
        "gpt_sovits", "cosyvoice", "indextts",
    }:
        raise ValueError("不支持的自建语音协议类型。")
    sample_rate = settings.get("sample_rate", SAMPLE_RATE)
    if not isinstance(sample_rate, int) or not 8_000 <= sample_rate <= 192_000:
        raise ValueError("PCM 采样率必须为 8000 至 192000 之间的整数。")
    if settings.get("file_field") is not None and not isinstance(settings["file_field"], str):
        raise ValueError("参考文件的表单字段必须为字符串。")
    try:
        encoded = json.dumps(settings, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError("自定义接口配置必须为有效 JSON。") from None
    return {
        "id": uuid4().hex, "name": name.strip(), "protocol": protocol, "base_url": validate_base_url(base_url),
        "api_key": api_key.strip(), "model_name": model_name.strip(), "config": settings,
        "config_json": encoded, "created_at": _now(),
    }


def _edge(text: str, voice: str, work: Path) -> bytes:
    import aiohttp
    import edge_tts

    try:
        output = work / "edge.mp3"
        edge_tts.Communicate(text, voice, connect_timeout=5, receive_timeout=10).save_sync(str(output))
        if output.stat().st_size:
            return output.read_bytes()
    except (OSError, ValueError, RuntimeError, aiohttp.ClientError, edge_tts.exceptions.EdgeTTSException):
        pass
    source = work / "speech.txt"
    source.write_text(text, encoding="utf-8")
    fallback_voice = ["-v", "Tingting"] if re.search(r"[\u3400-\u9fff]", text) else []
    try:
        result = subprocess.run(
            ["/usr/bin/say", *fallback_voice, "-f", "speech.txt", "-o", "speech.aiff"],
            cwd=work, env=tool_environment(default_path=""), capture_output=True, text=True, timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise VoiceError("macOS say 无法生成离线语音。") from error
    if result.returncode:
        raise VoiceError(f"macOS say 生成失败。{result.stderr.strip()}")
    return (work / "speech.aiff").read_bytes()


def _local_qwen(data_dir: Path, text: str, reference: Path, ref_text: str) -> bytes:
    import numpy as np
    import soundfile as sf

    try:
        with qwen_tts(data_dir) as model:
            parts = list(model.generate(
                text=text, lang_code="auto", ref_audio=str(reference), ref_text=ref_text, verbose=False,
            ))
            chunks = [np.asarray(item.audio, dtype=np.float32) for item in parts]
    except (OSError, TypeError, ValueError, RuntimeError) as error:
        raise VoiceError(f"Qwen3-TTS 本地合成失败。{error}") from error
    if not chunks:
        raise VoiceError("Qwen3-TTS 没有产生音频。")
    output = BytesIO()
    sf.write(output, np.concatenate(chunks), parts[0].sample_rate, format="WAV", subtype="PCM_16")
    return output.getvalue()


def _public_profile(row: Any) -> dict:
    data = dict(row)
    return {
        key: data[key]
        for key in ("id", "name", "provider", "endpoint_id", "model_name", "ref_text", "external_voice_id", "created_at")
    } | {"has_reference": bool(data["ref_audio_path"])}


class VoiceCenter:
    def __init__(self, db: Database, settings: SettingsStore | None = None) -> None:
        self.db = db
        self.settings = settings or SettingsStore(db.data_dir)
        self._references = db.data_dir / "voice_references"
        self._lock = RLock()

    def list_endpoints(self) -> list[dict]:
        with self.db.connect() as connection:
            rows = connection.execute("SELECT * FROM custom_voice_endpoints ORDER BY created_at, id").fetchall()
        return [public_voice_endpoint(row) for row in rows]

    def create_endpoint(
        self, name: str, protocol: str, *, base_url: str, api_key: str = "", model_name: str = "",
        config: Mapping[str, Any] | None = None,
    ) -> dict:
        endpoint = _endpoint(name, protocol, base_url=base_url, api_key=api_key, model_name=model_name, config=config)
        with self.db.connect(write=True) as connection:
            connection.execute(
                """INSERT INTO custom_voice_endpoints
                   (id,name,protocol,base_url,api_key,model_name,config_json,created_at)
                   VALUES (:id,:name,:protocol,:base_url,:api_key,:model_name,:config_json,:created_at)""",
                endpoint,
            )
        return public_voice_endpoint(endpoint)

    def _get_endpoint(self, endpoint_id: str) -> dict:
        with self.db.connect() as connection:
            row = connection.execute("SELECT * FROM custom_voice_endpoints WHERE id=?", (endpoint_id,)).fetchone()
        if row is None:
            raise KeyError("找不到指定声音接口。")
        return dict(row) | {"config": json.loads(row["config_json"])}

    def delete_endpoint(self, endpoint_id: str) -> None:
        with self.db.connect(write=True) as connection:
            try:
                cursor = connection.execute("DELETE FROM custom_voice_endpoints WHERE id=?", (endpoint_id,))
            except sqlite3.IntegrityError:
                raise ValueError("该接口正在被声音档案使用。") from None
            if not cursor.rowcount:
                raise KeyError("找不到指定声音接口。")

    def list_profiles(self) -> list[dict]:
        with self.db.connect() as connection:
            rows = connection.execute("SELECT * FROM voice_profiles WHERE NOT archived ORDER BY created_at, id").fetchall()
        return [_public_profile(row) for row in rows]

    def _get_profile(self, profile_id: str) -> dict:
        with self.db.connect() as connection:
            row = connection.execute("SELECT * FROM voice_profiles WHERE id=?", (profile_id,)).fetchone()
        if row is None:
            raise KeyError("找不到指定声音档案。")
        return dict(row)

    def get_profile(self, profile_id: str) -> dict:
        profile = self._get_profile(profile_id)
        if profile["archived"]:
            raise KeyError("音色已归档")
        return _public_profile(profile)

    def reference_path(self, profile_id: str) -> Path:
        with self._lock:
            try:
                path = self._reference(self._get_profile(profile_id))
            except VoiceError as error:
                raise FileNotFoundError(profile_id) from error
        if path is None:
            raise FileNotFoundError(profile_id)
        return path

    def _provider_config(self, provider: str) -> tuple[str, str]:
        value = self.settings.private()["providers"][provider]
        if not value["api_key"] or not value["base_url"]:
            raise ValueError("该声音提供方需要配置 API Key 和基准地址。")
        return value["base_url"], value["api_key"]

    def _reference(self, profile: dict) -> Path | None:
        if not profile["ref_audio_path"]:
            return None
        filename = profile["id"] + ".wav"
        path = self._references / filename
        if (
            profile["ref_audio_path"] != f"voice_references/{filename}" or path.parent.is_symlink()
            or path.is_symlink() or not path.is_file()
        ):
            raise VoiceError("声音档案的参考文件无法访问。")
        return path

    def create_profile(
        self, name: str, provider: str, *, reference: Path | None = None, ref_text: str | None = None,
        model_name: str = "", endpoint_id: str | None = None, external_voice_id: str | None = None,
    ) -> dict:
        if not name.strip() or provider not in _DEFAULT_MODELS:
            raise ValueError("请填写声音档案名称和受支持的引擎。")
        if (provider == "custom_endpoint") != bool(endpoint_id):
            raise ValueError("仅自定义声音档案需要指定一个接口。")
        endpoint = self._get_endpoint(endpoint_id) if endpoint_id else None
        voice = (external_voice_id or "").strip() or None
        if provider == "mlx_qwen3" and not reference:
            raise ValueError("Qwen3-TTS 声音克隆需要参考音视频。")
        if provider in _CLOUD and not voice and not reference:
            raise ValueError("请上传参考音视频或指定已有云端音色。")
        profile_id = uuid4().hex
        model = model_name.strip() or (endpoint["model_name"] if endpoint else _DEFAULT_MODELS[provider])
        profile = {
            "id": profile_id, "name": name.strip(), "provider": provider, "endpoint_id": endpoint_id,
            "model_name": model, "ref_audio_path": f"voice_references/{profile_id}.wav" if reference else None,
            "ref_text": (ref_text or "").strip(), "external_voice_id": voice, "created_at": _now(),
        }
        with TemporaryDirectory(prefix="studio_voice_", dir="/tmp") as directory:
            normalized = Path(directory) / "reference.wav" if reference else None
            if reference and normalized:
                _normalize(Path(reference), normalized, reference=True)
                if not profile["ref_text"]:
                    profile["ref_text"] = transcribe_reference(self.db.model_dir, normalized)
            if provider == "mlx_qwen3" and not profile["ref_text"]:
                raise VoiceError("未能提取参考音频中的文字，请填写准确的参考词。")
            if normalized and not voice:
                if enrollment := _ENROLL.get(provider):
                    base, key = self._provider_config(provider)
                    from .workspaces import check_remote
                    check_remote(self.db,base)
                    profile["external_voice_id"] = enrollment(base, key, profile, normalized)
                elif endpoint and endpoint["protocol"] == "custom_openai" and endpoint["config"].get("register_voice"):
                    from .workspaces import check_remote
                    check_remote(self.db,endpoint["base_url"])
                    profile["external_voice_id"] = _registration(endpoint, profile, normalized)
            self._store_profile(profile, normalized)
        return _public_profile(profile)

    def _store_profile(self, profile: dict, reference: Path | None) -> None:
        with self._lock:
            stored = None
            try:
                with self.db.connect(write=True) as connection:
                    if reference:
                        self._references.mkdir(mode=0o700, exist_ok=True)
                        if self._references.is_symlink():
                            raise VoiceError("参考音频目录不可使用符号链接。")
                        destination = self._references / (profile["id"] + ".wav")
                        with atomic_writer(destination, sync=True) as stream, reference.open("rb") as source:
                            shutil.copyfileobj(source, stream)
                        stored = destination
                    connection.execute(
                        """INSERT INTO voice_profiles
                           (id,name,provider,endpoint_id,model_name,ref_audio_path,ref_text,external_voice_id,created_at)
                           VALUES (:id,:name,:provider,:endpoint_id,:model_name,:ref_audio_path,:ref_text,
                                   :external_voice_id,:created_at)""",
                        profile,
                    )
            except BaseException:
                if stored:
                    stored.unlink(missing_ok=True)
                raise

    def delete_profile(self, profile_id: str, *, purge: bool = False) -> None:
        from .db import Conflict
        with self._lock, self.db.connect(write=True) as connection:
            if not purge:
                if not connection.execute("UPDATE voice_profiles SET archived=1 WHERE id=?", (profile_id,)).rowcount:
                    raise KeyError(profile_id)
                return
            refs = connection.execute(
                "SELECT title FROM projects WHERE json_extract(timeline_json,'$.voice_profile_id')=?", (profile_id,)
            ).fetchall()
            if refs:
                raise Conflict("请先改绑以下工程的音色：" + "、".join(row[0] for row in refs))
            row = connection.execute("DELETE FROM voice_profiles WHERE id=? AND archived RETURNING *", (profile_id,)).fetchone()
            if row is None:
                raise KeyError("请先归档声音档案。")
        if row["ref_audio_path"]:
            path = self._references / (row["id"] + ".wav")
            if not path.parent.is_symlink():
                path.unlink(missing_ok=True)

    def _render(self, audio: bytes, destination: Path, work: Path) -> dict[str, Any]:
        if not audio or len(audio) > _MAX_AUDIO:
            raise VoiceError("合成未返回有效音频或数据超过大小限制。")
        source = work / "synthesis.audio"
        source.write_bytes(audio)
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with atomic_writer(destination, suffix=".wav") as stream:
            return _normalize(source, Path(stream.name))

    def synthesize(self, profile_id: str, text: str, destination: Path) -> dict[str, Any]:
        text = text.strip()
        if not text:
            raise ValueError("合成文案不能为空。")
        with TemporaryDirectory(prefix="studio_voice_", dir="/tmp") as directory:
            work = Path(directory)
            with self._lock:
                profile = self._get_profile(profile_id)
                endpoint = self._get_endpoint(profile["endpoint_id"]) if profile["endpoint_id"] else None
                stored = self._reference(profile)
                reference = work / "reference.wav" if stored else None
                if stored and reference:
                    shutil.copyfile(stored, reference)
            provider = profile["provider"]
            if provider != "mlx_qwen3":
                from .workspaces import check_remote
                check_remote(self.db,endpoint["base_url"] if endpoint else "")
            if endpoint:
                audio = _CUSTOM[endpoint["protocol"]](endpoint, profile, text, reference)
            elif adapter := _CLOUD.get(provider):
                if not _voice_id(profile):
                    raise VoiceError("当前档案缺少已注册的云端音色。")
                base, key = self._provider_config(provider)
                audio = adapter(base, key, profile, text)
            elif provider == "mlx_qwen3":
                if reference is None:
                    raise VoiceError("声音档案缺少参考音频。")
                audio = _local_qwen(self.db.model_dir, text, reference, profile["ref_text"])
            else:
                audio = _edge(text, _voice_id(profile) or profile["model_name"], work)
            return self._render(audio, destination, work)

    def test_endpoint(
        self, endpoint_id: str | None, text: str, destination: Path, *,
        reference: Path | None = None, ref_text: str | None = None, external_voice_id: str | None = None,
        endpoint: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if bool(endpoint_id) == bool(endpoint):
            raise ValueError("请选择一个已保存的声音接口或提供接口草稿。")
        text = text.strip()
        if not text:
            raise ValueError("试听文案不能为空。")
        data = self._get_endpoint(endpoint_id) if endpoint_id else _endpoint(**endpoint)
        from .workspaces import check_remote
        check_remote(self.db,data["base_url"])
        with TemporaryDirectory(prefix="studio_voice_test_", dir="/tmp") as directory:
            work = Path(directory)
            normalized = work / "reference.wav" if reference else None
            if reference and normalized:
                _normalize(Path(reference), normalized, reference=True)
            profile = {
                "model_name": data["model_name"], "ref_text": (ref_text or "").strip(),
                "external_voice_id": external_voice_id,
            }
            audio = _CUSTOM[data["protocol"]](data, profile, text, normalized)
            return self._render(audio, destination, work)
