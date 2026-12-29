"""Verify API keys are encrypted at rest on Windows and never returned by settings APIs."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-settings-secret-") as raw_root:
        path = Path(raw_root) / "settings.json"
        previous = os.environ.get("YUNYU_SETTINGS_PATH")
        os.environ["YUNYU_SETTINGS_PATH"] = str(path)
        try:
            from yunyu_shortvideo_factory.settings import load_settings, public_settings, save_settings

            save_settings(
                {
                    "llm_api_key": "unit-llm-secret",
                    "doubao_speech_api_key": "unit-doubao-secret",
                }
            )
            raw = path.read_text(encoding="utf-8")
            if os.name == "nt":
                assert "unit-llm-secret" not in raw
                assert "unit-doubao-secret" not in raw
                assert "llm_api_key_encrypted" in raw
                assert "doubao_speech_api_key_encrypted" in raw
            loaded = load_settings()
            assert loaded["llm_api_key"] == "unit-llm-secret"
            assert loaded["doubao_speech_api_key"] == "unit-doubao-secret"
            public = public_settings()
            assert public["llm_api_key"] == ""
            assert public["doubao_speech_api_key"] == ""
            assert "llm_api_key_encrypted" not in public
            assert "doubao_speech_api_key_encrypted" not in public
            print("settings secret storage verification passed")
        finally:
            if previous is None:
                os.environ.pop("YUNYU_SETTINGS_PATH", None)
            else:
                os.environ["YUNYU_SETTINGS_PATH"] = previous


if __name__ == "__main__":
    main()
