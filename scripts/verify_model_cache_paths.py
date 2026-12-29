from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from yunyu_shortvideo_factory.app import app
from yunyu_shortvideo_factory.paths import MODEL_CACHE_ROOT


def main() -> None:
    expected = Path(os.getenv("YUNYU_MODEL_CACHE_ROOT", "").strip() or r"E:\AI\model-cache\yunyu-shortvideo-factory")
    assert MODEL_CACHE_ROOT == expected, f"MODEL_CACHE_ROOT mismatch: {MODEL_CACHE_ROOT} != {expected}"
    response = TestClient(app).get("/api/voice-clone/status")
    assert response.status_code == 200, response.text
    status = response.json()
    for key in ("model_cache_root", "local_model_dir", "cache_dir"):
        value = str(status.get(key) or "").replace("\\", "/")
        assert value.startswith(str(expected).replace("\\", "/")), f"{key} not under expected cache root: {value}"
    assert status.get("hf_endpoint") == "https://hf-mirror.com"
    assert os.environ.get("HF_HUB_DISABLE_XET") == "1"
    print("OK")
    print(status)


if __name__ == "__main__":
    main()
