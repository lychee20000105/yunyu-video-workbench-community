"""Offline contract checks for the Doubao Voice Clone 2.0 adapter."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import yunyu_shortvideo_factory.tts as tts_module  # noqa: E402
from yunyu_shortvideo_factory.tts import (  # noqa: E402
    _doubao_json_request,
    _doubao_synthesize_chunk,
    _iter_concatenated_json,
    _split_doubao_text,
    _validate_custom_speaker_id,
)


class FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.status_code = 200
        self.headers: dict[str, str] = {}
        self.closed = False

    def iter_content(self, chunk_size: int = 8192):
        del chunk_size
        cuts = (1, 7, 13, 29, 61, len(self.payload))
        start = 0
        for end in cuts:
            if end > start:
                yield self.payload[start:end]
            start = end

    def close(self) -> None:
        self.closed = True


class FakeSession:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.trust_env = True
        self.closed = False
        self.calls: list[tuple[tuple, dict]] = []

    def post(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.response

    def close(self) -> None:
        self.closed = True


def session_factory(response: FakeResponse, sessions: list[FakeSession]):
    def create() -> FakeSession:
        session = FakeSession(response)
        sessions.append(session)
        return session

    return create


def main() -> None:
    audio = b"\x01\x02\x03\x04"
    events = [
        {"code": 0, "message": "", "data": base64.b64encode(audio).decode("ascii")},
        {"code": 0, "message": "", "data": None, "sentence": {"text": "小城口播"}},
        {"code": 20000000, "message": "ok", "data": None},
    ]
    raw = "".join(json.dumps(item, ensure_ascii=False) for item in events).encode("utf-8")
    parsed = list(_iter_concatenated_json(FakeResponse(raw)))
    assert parsed == events, parsed
    assert base64.b64decode(parsed[0]["data"]) == audio

    try:
        list(_iter_concatenated_json(FakeResponse(b'{"data":"' + b"x" * 32), max_buffer_chars=16))
    except RuntimeError as exc:
        assert "安全大小限制" in str(exc)
    else:
        raise AssertionError("Oversized incomplete JSON frame was not rejected.")

    stream_response = FakeResponse(raw)
    sessions: list[FakeSession] = []
    original_session = tts_module.requests.Session
    original_limit = tts_module.DOUBAO_MAX_STREAM_AUDIO_BYTES
    try:
        tts_module.requests.Session = session_factory(stream_response, sessions)
        tts_module.DOUBAO_MAX_STREAM_AUDIO_BYTES = 3
        try:
            _doubao_synthesize_chunk({}, "test-key")
        except RuntimeError as exc:
            assert "安全大小限制" in str(exc)
        else:
            raise AssertionError("Oversized audio response was not rejected.")
        assert stream_response.closed, "Response connection was not closed on failure."
        assert sessions and sessions[0].closed, "Session was not closed on failure."
        assert sessions[0].trust_env is False, "Doubao requests must ignore ambient proxy settings."
        assert sessions[0].calls[0][1].get("allow_redirects") is False, "Doubao requests must reject redirects."
    finally:
        tts_module.requests.Session = original_session
        tts_module.DOUBAO_MAX_STREAM_AUDIO_BYTES = original_limit

    redirect_response = FakeResponse(b"")
    redirect_response.status_code = 302
    sessions = []
    try:
        tts_module.requests.Session = session_factory(redirect_response, sessions)
        try:
            _doubao_json_request("https://openspeech.bytedance.com/api/v3/tts/get_voice", {}, "test-key")
        except RuntimeError as exc:
            assert "重定向已被拒绝" in str(exc)
        else:
            raise AssertionError("Redirecting Doubao response was accepted.")
        assert redirect_response.closed and sessions[0].closed
    finally:
        tts_module.requests.Session = original_session

    long_text = "。".join(["这是云屿摄影的一段真实口播" * 12 for _ in range(5)]) + "。"
    chunks = _split_doubao_text(long_text)
    assert chunks
    assert all(0 < len(item) <= 280 for item in chunks)
    assert "".join(chunks) == long_text

    _validate_custom_speaker_id("YunyuVoice_WangYaohong")
    try:
        _validate_custom_speaker_id("S_reserved")
    except RuntimeError:
        pass
    else:
        raise AssertionError("Reserved speaker prefix was not rejected.")

    print("Doubao voice adapter contract: PASS")


if __name__ == "__main__":
    main()
