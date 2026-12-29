from __future__ import annotations

import os
from pathlib import Path

from huggingface_hub import snapshot_download


ROOT = Path(__file__).resolve().parents[1]
MODEL_CACHE_ROOT = Path(os.getenv("YUNYU_MODEL_CACHE_ROOT", "").strip() or r"E:\AI\model-cache\yunyu-shortvideo-factory")
LOCAL_MODEL_DIR = Path(os.getenv("YUNYU_VOXCPM_MODEL_PATH", "").strip() or (MODEL_CACHE_ROOT / "voxcpm2"))


def main() -> None:
    MODEL_CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    LOCAL_MODEL_DIR.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("YUNYU_MODEL_CACHE_ROOT", str(MODEL_CACHE_ROOT))
    os.environ.setdefault("YUNYU_VOXCPM_MODEL_PATH", str(LOCAL_MODEL_DIR))
    os.environ.setdefault("HF_HOME", str(MODEL_CACHE_ROOT / "huggingface"))
    os.environ.setdefault("HUGGINGFACE_HUB_CACHE", str(MODEL_CACHE_ROOT / "huggingface" / "hub"))
    os.environ.setdefault("TRANSFORMERS_CACHE", str(MODEL_CACHE_ROOT / "huggingface" / "transformers"))
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    path = snapshot_download(
        "openbmb/VoxCPM2",
        local_dir=str(LOCAL_MODEL_DIR),
        max_workers=2,
    )
    print(path)


if __name__ == "__main__":
    main()
