import atexit
from pathlib import Path
import json
import os
import subprocess
import sys

import requests

from yunyu_shortvideo_factory.paths import MUSIC_LIBRARY_DIR, OUTPUT_DIR, VIDEO_LIBRARY_DIR
from yunyu_shortvideo_factory.video import run_ffmpeg


BASE = os.getenv("YUNYU_BASE_URL", "http://127.0.0.1:8877")


def main() -> None:
    http = requests.Session()
    created_account_id: str | None = None

    def archive_created_account() -> None:
        if not created_account_id:
            return
        try:
            http.post(
                f"{BASE}/api/accounts/{created_account_id}/archive",
                json={"archived": True},
                timeout=20,
            )
        except requests.RequestException:
            pass

    atexit.register(archive_created_account)
    auth = http.get(f"{BASE}/api/auth/status", timeout=20).json()
    if auth.get("public_mode") and not auth.get("authenticated"):
        config = _read_lan_admin_config()
        username = os.getenv("YUNYU_ADMIN_USERNAME") or config.get("admin_username") or "admin"
        password = os.getenv("YUNYU_ADMIN_PASSWORD") or config.get("admin_password") or ""
        assert password, "login mode needs YUNYU_ADMIN_PASSWORD or data/lan_startup.env.json"
        login = http.post(
            f"{BASE}/login",
            data={"username": username, "password": password, "next": "/app"},
            headers={"Referer": f"{BASE}/login", "Origin": BASE},
            allow_redirects=False,
            timeout=20,
        )
        assert login.status_code in {302, 303}, login.status_code
        auth = http.get(f"{BASE}/api/auth/status", timeout=20).json()
    if auth.get("csrf_token"):
        http.headers.update({"X-Yunyu-CSRF": str(auth["csrf_token"])})
    requests.get = http.get
    requests.post = http.post
    assert auth["authenticated"] is True
    assert auth["user"]["role"] == "admin"
    account_items = requests.get(f"{BASE}/api/accounts", timeout=20).json().get("items") or []
    account = next(
        (item for item in account_items if item.get("status") != "archived" and (item.get("intake") or {}).get("status") == "completed"),
        None,
    )
    if not account:
        account = requests.post(
            f"{BASE}/api/accounts",
            json={"project_id": "yunyu", "name": "UI backend regression", "platform": "douyin"},
            timeout=20,
        ).json()
        account_id = str(account["id"])
        created_account_id = account_id
        intake = {
            "identity": {"business": "local content", "offer": "short-video operations"},
            "positioning": {"positioning": "practical local account", "style": "spoken and concrete"},
            "audience": {"audience": "local customers", "conversion_path": "comment to consult"},
            "history": {"history": "regression sample", "baseline": "new account"},
            "benchmarks": {"benchmarks": "local samples", "constraints": "do not fabricate data"},
        }
        account = requests.post(
            f"{BASE}/api/accounts/{account_id}/intake",
            json=intake,
            timeout=20,
        ).json()
    account_id = str(account["id"])
    settings = requests.get(f"{BASE}/api/settings", timeout=20).json()
    script_agents = settings.get("script_agents") or [{"name": "验证智能体", "prompt": "只输出一句云屿摄影测试文案。"}]
    default_script_agent = settings.get("default_script_agent") or script_agents[0]["name"]
    original_music_enabled = bool(settings.get("music_enabled"))
    original_music_file = str(settings.get("music_file") or "")
    original_music_volume = float(settings.get("music_volume") or 0.45)
    original_auto_audio_mix = bool(settings.get("auto_audio_mix", True))
    for required in (
        "hook_duration",
        "material_library_dir",
        "asr_engine",
        "default_voice_clone_mode",
        "llm_category_enabled",
        "llm_category_provider",
        "ollama_api_base",
        "music_library_dir",
        "voice_volume",
        "music_enabled",
        "music_volume",
        "auto_audio_mix",
        "outro_padding",
        "watermark_text",
        "watermark_position",
        "subtitle_font_size",
        "subtitle_margin_v",
        "default_script_agent",
        "script_agents",
        "credits_enabled",
        "doubao_speech_api_key_set",
        "doubao_speaker_id",
        "doubao_voice_model",
    ):
        assert required in settings, required

    updated = requests.post(
        f"{BASE}/api/settings",
        json={
            "hook_duration": 4,
            "hook_clip_duration": 0.5,
            "body_clip_min_duration": 1.2,
            "body_clip_max_duration": 2.2,
            "title": "\u4e91\u5c7f\u6444\u5f71\u9a8c\u8bc1",
            "brand": "\u4e91\u5c7f\u6444\u5f71",
            "asr_enabled": True,
            "asr_engine": "auto",
            "default_voice_clone_mode": "voice",
            "llm_category_enabled": True,
            "llm_category_provider": "ollama",
            "ollama_api_base": "http://127.0.0.1:11434",
            "ollama_model": "qwen2.5:3b",
            "voice_volume": 1.15,
            "music_enabled": original_music_enabled,
            "music_file": original_music_file,
            "music_volume": original_music_volume,
            "auto_audio_mix": original_auto_audio_mix,
            "outro_padding": 0.4,
            "watermark_text": "\u4e91\u5c7f\u6444\u5f71",
            "watermark_position": "top_right",
            "subtitle_font_size": 70,
            "subtitle_margin_v": 280,
            "default_script_agent": default_script_agent,
            "script_agents": script_agents,
        },
        timeout=20,
    ).json()
    assert updated["hook_clip_duration"] == 0.5
    assert updated["asr_engine"] == "auto"
    assert updated["default_voice_clone_mode"] == "voice"
    assert updated["llm_category_enabled"] is True
    assert updated["llm_category_provider"] == "ollama"
    assert updated["voice_volume"] == 1.15
    assert updated["watermark_position"] == "top_right"
    assert updated["subtitle_font_size"] == 70
    assert updated["music_enabled"] is original_music_enabled
    assert updated["music_file"] == original_music_file
    assert updated["music_volume"] == original_music_volume
    assert updated["auto_audio_mix"] is original_auto_audio_mix
    assert updated["default_script_agent"] == default_script_agent
    assert updated["script_agents"][0]["name"] == script_agents[0]["name"]

    categories = requests.get(f"{BASE}/api/categories", timeout=20).json()
    assert "root" in categories
    assert isinstance(categories.get("categories"), dict)
    assert all("customer_interaction" not in name for name in categories["categories"])
    music = requests.get(f"{BASE}/api/music", timeout=20).json()
    assert "root" in music
    assert isinstance(music.get("files"), list)

    voices = requests.get(f"{BASE}/api/voices", timeout=20).json()
    assert isinstance(voices, list)
    assert all(not voice["name"].startswith(("test_", "verify_")) for voice in voices)

    credits_before_audio = requests.get(f"{BASE}/api/credits", timeout=20).json()
    if credits_before_audio.get("enabled") and int(credits_before_audio["account"].get("balance") or 0) < 200:
        requests.post(
            f"{BASE}/api/credits/top-up",
            json={"amount": 500, "reason": "UI/API 本地回归验证补充测试积分"},
            timeout=20,
        ).raise_for_status()

    current_default = settings.get("default_voice_profile", "")
    if current_default and any(voice["name"] == current_default for voice in voices):
        default_voice = requests.post(
            f"{BASE}/api/settings",
            json={"default_voice_profile": current_default},
            timeout=20,
        ).json()
        assert default_voice["default_voice_profile"] == current_default

    audio = requests.post(
        f"{BASE}/api/audio",
        data={
            "script": "Yunyu audio export test.",
            "voice_engine": "windows",
            "voice_profile": "",
            "voice_clone_mode": "voice",
            "voice_volume": "1.1",
            "account_id": account_id,
        },
        timeout=60,
    ).json()
    assert audio["download_url"].split("?", 1)[0].endswith(".wav")
    assert audio["filename"].startswith("yunyu_voice_")
    assert audio["size"] > 1024
    mix = requests.post(
        f"{BASE}/api/audio/mix-preview",
        data={
            "audio_filename": audio["filename"],
            "music_enabled": "false",
            "voice_volume": "1.0",
            "music_volume": "0.16",
            "auto_audio_mix": "true",
            "account_id": account_id,
        },
        timeout=60,
    ).json()
    assert mix["filename"].startswith("yunyu_mix_preview_")
    assert mix["download_url"].split("?", 1)[0].endswith(".m4a")
    try:
        verify_api_video_background_music(account_id, audio["filename"], Path(str(categories["root"])), Path(str(music["root"])))
    except PermissionError as exc:
        print(f"SKIP shared-library BGM fixture: {exc}")

    home = requests.get(f"{BASE}/", timeout=20).text
    html = requests.get(f"{BASE}/app", timeout=20).text
    local_model = requests.get(f"{BASE}/api/local-model", timeout=20).json()
    assert "running" in local_model
    ping = requests.get(f"{BASE}/api/ping", timeout=5).json()
    assert ping["ok"] is True
    cache = requests.get(f"{BASE}/api/cache", timeout=20).json()
    assert "runtime_tmp" in cache["scopes"]
    assert "test_audio" in cache["scopes"]
    credits = requests.get(f"{BASE}/api/credits", timeout=20).json()
    assert "account" in credits
    assert "balance" in credits["account"]
    assert "pricing" in credits
    if credits.get("enabled") and int(credits["account"].get("balance") or 0) < 200:
        requests.post(
            f"{BASE}/api/credits/top-up",
            json={"amount": 500, "reason": "UI/API 本地回归验证补充测试积分"},
            timeout=20,
        ).raise_for_status()
        credits = requests.get(f"{BASE}/api/credits", timeout=20).json()
        assert int(credits["account"].get("balance") or 0) >= 200
    quote = requests.post(
        f"{BASE}/api/credits/quote",
        json={"operation": "video", "script": "Yunyu quote test.", "voice_engine": "voxcpm"},
        timeout=20,
    ).json()
    assert quote["quote"]["amount"] > 0
    history = requests.get(f"{BASE}/api/history", params={"account_id": account_id}, timeout=20).json()
    assert isinstance(history.get("records"), list)
    if history["records"]:
        assert "music" in history["records"][0]
        assert "music_file" in history["records"][0]
        assert "music_mix_status" in history["records"][0]

    # v1.0.0 has one React/Vite business frontend for both browser and Electron.
    # Validate the built shell and bundle contracts instead of legacy DOM ids from
    # the removed monolithic page.
    assert "云屿短视频工厂" in home and "产品能力" in home
    assert '<div id="root"></div>' not in home
    assert '<div id="root"></div>' in html
    assert "/web/assets/app.js" in html
    assert "/web/assets/app.css" in html
    assert "云屿内容运营 Agent" in html
    bundle = requests.get(f"{BASE}/web/assets/app.js", timeout=20).text
    stylesheet = requests.get(f"{BASE}/web/assets/app.css", timeout=20).text
    for required_text in (
        "智能创作",
        "生产工作台",
        "模板",
        "运营数据",
        "账号发布",
        "设置",
        "写一条文案",
        "分析运营数据",
        "进入配音",
        "/api/agent/threads",
        "/api/agent/runs",
        "/api/agent/knowledge",
        "/api/content/items",
    ):
        assert required_text in bundle, required_text
    for forbidden_dialog in ("window.alert(", "window.confirm(", "window.prompt("):
        assert forbidden_dialog not in bundle, forbidden_dialog
    assert "overflow:hidden" in stylesheet.replace(" ", "")

    capabilities = requests.get(f"{BASE}/api/agent/capabilities", timeout=20).json()
    assert capabilities.get("streaming_requested") is True
    assert capabilities.get("details_collapsed_by_default") is True
    assert capabilities.get("actions")
    skills = requests.get(f"{BASE}/api/agent/skills", timeout=20).json()
    assert skills.get("items")

    loading_html = requests.get(f"{BASE}/web/loading.html", timeout=20).text
    assert "正在启动云屿短视频工厂" in loading_html
    assert "__TARGET_URL__" in loading_html
    assert "__STATUS_URL__" in loading_html

    print("OK")
    print(categories["root"])
    print(list(categories["categories"].keys())[:8])


def _read_lan_admin_config() -> dict:
    root = Path(__file__).resolve().parents[1]
    path = root / "data" / "lan_startup.env.json"
    if not path.exists():
        return {}
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
        if config.get("admin_password_encrypted") and not config.get("admin_password"):
            result = subprocess.run(
                [sys.executable, str(root / "scripts" / "launcher.py"), "--show-lan-password", "--json"],
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            if result.returncode == 0:
                secure = json.loads(result.stdout or "{}")
                config.update(secure)
        return config
    except Exception:
        return {}


def verify_api_video_background_music(account_id: str, audio_filename: str, video_root: Path | None = None, music_root: Path | None = None) -> None:
    video_root = video_root or VIDEO_LIBRARY_DIR
    music_root = music_root or MUSIC_LIBRARY_DIR
    music_root.mkdir(parents=True, exist_ok=True)
    category_dir = video_root / "_verify_api_bgm"
    category_dir.mkdir(parents=True, exist_ok=True)
    music = music_root / "_verify_api_bgm.wav"
    clips: list[Path] = []
    output_path: Path | None = None
    metadata_path: Path | None = None
    try:
        run_ffmpeg([
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:sample_rate=48000:duration=8",
            "-filter:a",
            "volume=0.6",
            str(music),
        ])
        for index in range(8):
            clip = category_dir / f"_verify_api_bgm_{index}.mp4"
            clips.append(clip)
            run_ffmpeg([
                "-f",
                "lavfi",
                "-i",
                f"color=c=0x0f766e:s=1080x1920:d=4:r=30",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(clip),
            ])
        response = requests.post(
            f"{BASE}/api/generate",
            data={
                "script": "Yunyu API background music test.",
                "title": "Yunyu BGM API Verify",
                "brand": "Yunyu",
                "voice_engine": "windows",
                "voice_profile": "",
                "voice_clone_mode": "voice",
                "audio_filename": audio_filename,
                "account_id": account_id,
                "hook_duration": "1.0",
                "hook_clip_duration": "0.5",
                "body_clip_min_duration": "1.0",
                "body_clip_max_duration": "1.2",
                "asr_engine": "disabled",
                "voice_volume": "1.0",
                "music_enabled": "true",
                "music_file": music.name,
                "music_volume": "0.45",
                "auto_audio_mix": "true",
                "outro_padding": "0.2",
                "watermark_text": "Yunyu",
                "watermark_position": "top_right",
                "subtitle_font_size": "68",
                "subtitle_margin_v": "260",
            },
            timeout=180,
        )
        response.raise_for_status()
        data = response.json()
        assert data["music_mix_status"] == "mixed"
        assert data["background_music"]["mix_status"] == "mixed"
        assert data["background_music"]["file"] == music.name
        output_path = Path(str(data["output"]))
        metadata_path = OUTPUT_DIR / f"{output_path.stem}.json"
    finally:
        for clip in clips:
            clip.unlink(missing_ok=True)
        music.unlink(missing_ok=True)
        if category_dir.exists() and not any(category_dir.iterdir()):
            category_dir.rmdir()
        for path in (output_path, metadata_path):
            if path:
                path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
