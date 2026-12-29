import os
from pathlib import Path


def _path_anchor_available(path: Path) -> bool:
    if not path.is_absolute():
        return True
    anchor = path.anchor
    return not anchor or Path(anchor).exists()


ROOT = Path(__file__).resolve().parents[2]
REQUESTED_DATA_ROOT = os.getenv("YUNYU_DATA_ROOT", "").strip()
DEFAULT_MODEL_CACHE_ROOT = Path("E:/AI/model-cache/yunyu-shortvideo-factory") if Path("E:/").exists() else ROOT / "model_cache"
REQUESTED_MODEL_CACHE_ROOT = Path(os.getenv("YUNYU_MODEL_CACHE_ROOT", "").strip() or DEFAULT_MODEL_CACHE_ROOT)
MODEL_CACHE_ROOT = (
    REQUESTED_MODEL_CACHE_ROOT
    if _path_anchor_available(REQUESTED_MODEL_CACHE_ROOT)
    else DEFAULT_MODEL_CACHE_ROOT
)
DEFAULT_SHARED_LIBRARY_ROOT = (
    "\\\\192.168.1.100\\"
    "h\u76d8\uff08\u8fd0\u8425\uff09\\"
    "\u4e91\u5c7f\u77ed\u89c6\u9891\u5de5\u5382\u8d44\u6599\u5e93"
)


def _resolve_library_root() -> Path:
    requested = Path(os.getenv("YUNYU_LIBRARY_ROOT", "").strip() or ROOT)
    if requested == ROOT:
        return ROOT
    try:
        requested.mkdir(parents=True, exist_ok=True)
        for name in ("\u7d20\u6750\u5e93", "\u97f3\u4e50\u5e93", "\u751f\u6210\u8bb0\u5f55\u548c\u8bd5\u542c", "\u6210\u7247\u5e93"):
            (requested / name).mkdir(parents=True, exist_ok=True)
    except OSError:
        os.environ["YUNYU_LIBRARY_ROOT"] = str(ROOT)
        return ROOT
    os.environ["YUNYU_LIBRARY_ROOT"] = str(requested)
    return requested


LIBRARY_ROOT = _resolve_library_root()
DATA_DIR = Path(REQUESTED_DATA_ROOT) if REQUESTED_DATA_ROOT else ROOT / "data"
if not DATA_DIR.is_absolute():
    raise RuntimeError("YUNYU_DATA_ROOT 必须是绝对路径。")
CREDIT_LEDGER_PATH = DATA_DIR / "credits.json"
USER_STORE_PATH = DATA_DIR / "users.json"
REVOKED_SESSION_PATH = DATA_DIR / "revoked_sessions.json"
PROJECTS_PATH = DATA_DIR / "projects.json"
VOICE_DIR = DATA_DIR / "voice_profiles"
ASSET_DIR = ROOT / "assets"
if LIBRARY_ROOT == ROOT:
    VIDEO_LIBRARY_DIR = ASSET_DIR / "video_library"
    MUSIC_LIBRARY_DIR = ASSET_DIR / "music_library"
    OUTPUT_DIR = ROOT / "output"
    FINISHED_VIDEO_DIR = OUTPUT_DIR / "finished_videos"
else:
    VIDEO_LIBRARY_DIR = LIBRARY_ROOT / "\u7d20\u6750\u5e93"
    MUSIC_LIBRARY_DIR = LIBRARY_ROOT / "\u97f3\u4e50\u5e93"
    OUTPUT_DIR = LIBRARY_ROOT / "\u751f\u6210\u8bb0\u5f55\u548c\u8bd5\u542c"
    FINISHED_VIDEO_DIR = LIBRARY_ROOT / "\u6210\u7247\u5e93"
TMP_DIR = DATA_DIR / "tmp"
WEB_DIR = ROOT / "web"


def configure_model_cache_env() -> None:
    MODEL_CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    defaults = {
        "HF_HOME": MODEL_CACHE_ROOT / "huggingface",
        "HUGGINGFACE_HUB_CACHE": MODEL_CACHE_ROOT / "huggingface" / "hub",
        "TRANSFORMERS_CACHE": MODEL_CACHE_ROOT / "huggingface" / "transformers",
        "MODELSCOPE_CACHE": MODEL_CACHE_ROOT / "modelscope",
        "MODELSCOPE_CACHE_DIR": MODEL_CACHE_ROOT / "modelscope",
        "TORCH_HOME": MODEL_CACHE_ROOT / "torch",
        "XDG_CACHE_HOME": MODEL_CACHE_ROOT / "xdg",
        "WHISPER_CACHE_DIR": MODEL_CACHE_ROOT / "whisper",
    }
    for key, path in defaults.items():
        configured = Path(os.environ.get(key, "").strip() or path)
        if not _path_anchor_available(configured):
            configured = path
        try:
            configured.mkdir(parents=True, exist_ok=True)
        except OSError:
            configured = path
            configured.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(configured)
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")


def ensure_dirs() -> None:
    configure_model_cache_env()
    for path in (DATA_DIR, VOICE_DIR, VIDEO_LIBRARY_DIR, MUSIC_LIBRARY_DIR, OUTPUT_DIR, FINISHED_VIDEO_DIR, TMP_DIR):
        path.mkdir(parents=True, exist_ok=True)
