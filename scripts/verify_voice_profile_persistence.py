"""Verify a failed voice replacement never damages the active sample."""

from __future__ import annotations

import json
import tempfile
import threading
import time
from unittest.mock import patch
from pathlib import Path


def main() -> None:
    from yunyu_shortvideo_factory import tts

    with tempfile.TemporaryDirectory(prefix="yunyu-voice-write-") as raw_root:
        root = Path(raw_root)
        original_voice_dir = tts.VOICE_DIR
        original_normalize = tts._normalize_reference_audio
        tts.VOICE_DIR = root / "voice_profiles"

        def normalize(source: Path, output: Path) -> None:
            output.write_bytes(b"R" * 2048 + source.read_bytes())

        try:
            tts._normalize_reference_audio = normalize
            first = tts.save_voice_profile("owner-voice", b"original-sample", "original.wav", "original text")
            profile_dir = tts.VOICE_DIR / "owner-voice"
            manifest_path = profile_dir / "manifest.json"
            before_manifest = manifest_path.read_bytes()
            before_reference = Path(first["reference_audio"]).read_bytes()
            before_source = Path(first["source_audio"]).read_bytes()

            def fail_after_source(_source: Path, _output: Path) -> None:
                raise RuntimeError("simulated normalization failure")

            tts._normalize_reference_audio = fail_after_source
            try:
                tts.save_voice_profile("owner-voice", b"replacement-sample", "replacement.wav", "replacement text")
            except RuntimeError as exc:
                assert "simulated" in str(exc)
            else:
                raise AssertionError("failing replacement was accepted")

            assert manifest_path.read_bytes() == before_manifest
            active = json.loads(manifest_path.read_text(encoding="utf-8"))
            assert active["transcript"] == "original text"
            assert Path(active["reference_audio"]).read_bytes() == before_reference
            assert Path(active["source_audio"]).read_bytes() == before_source
            assert len(list(profile_dir.glob("source-*"))) == 1
            assert len(list(profile_dir.glob("reference-*"))) == 1
            assert not list(profile_dir.glob(".*.tmp"))

            try:
                tts.update_voice_profile(
                    "owner-voice",
                    "renamed-voice",
                    "replacement text",
                    b"replacement-sample",
                    "replacement.wav",
                )
            except RuntimeError as exc:
                assert "simulated" in str(exc)
            else:
                raise AssertionError("failing rename and replacement was accepted")
            assert (tts.VOICE_DIR / "owner-voice").exists()
            assert not (tts.VOICE_DIR / "renamed-voice").exists()
            assert manifest_path.read_bytes() == before_manifest

            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest.update({"doubao_speaker_id": "speaker-a", "doubao_status": "ready", "doubao_status_code": 2})
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            stale = dict(manifest)
            tts._normalize_reference_audio = normalize
            replacement = tts.save_voice_profile("owner-voice", b"fresh-sample", "fresh.wav", "fresh text")
            assert replacement["doubao_status"] == "needs_retrain"
            assert len(list(profile_dir.glob("source-*"))) == 1
            assert len(list(profile_dir.glob("reference-*"))) == 1
            tts._store_doubao_profile_status(
                "owner-voice",
                stale,
                {"speaker_id": "speaker-a", "status": 2, "speaker_status": []},
                "speaker-a",
                "",
            )
            final = json.loads(manifest_path.read_text(encoding="utf-8"))
            assert final["reference_audio"] == replacement["reference_audio"]
            assert final["source_audio"] == replacement["source_audio"]
            assert final["doubao_status"] == "needs_retrain"
            assert final["doubao_status_code"] == 2
            with patch.object(tts, "load_settings", return_value={"doubao_speech_api_key": "test-key"}):
                status = tts.doubao_voice_status("owner-voice")
            assert status["ok"] is False
            assert status["status"] == "needs_retrain"

            started = threading.Event()
            release = threading.Event()
            original_normalize = tts._normalize_reference_audio

            def blocked_normalize(source: Path, output: Path) -> None:
                started.set()
                assert release.wait(3)
                original_normalize(source, output)

            tts._normalize_reference_audio = blocked_normalize
            save_thread = threading.Thread(
                target=tts.save_voice_profile,
                args=("owner-voice", b"locked-sample", "locked.wav", "locked text"),
            )
            save_thread.start()
            assert started.wait(3)
            deleted: list[dict] = []
            delete_thread = threading.Thread(
                target=lambda: deleted.append(tts.delete_voice_profile("owner-voice", "永久删除")),
            )
            delete_thread.start()
            time.sleep(0.1)
            assert delete_thread.is_alive(), "delete bypassed the active voice write lock"
            release.set()
            save_thread.join(3)
            delete_thread.join(3)
            assert not save_thread.is_alive() and not delete_thread.is_alive()
            assert deleted == [{"deleted": "owner-voice"}]
            assert not (tts.VOICE_DIR / "owner-voice").exists()
        finally:
            tts.VOICE_DIR = original_voice_dir
            tts._normalize_reference_audio = original_normalize
    print("voice profile persistence verification passed")


if __name__ == "__main__":
    main()
