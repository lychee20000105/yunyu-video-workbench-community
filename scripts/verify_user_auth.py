from __future__ import annotations

import json
import os
import shutil
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_user_auth"
ADMIN_PASSWORD = "verify-owner-password"
EMPLOYEE_PHONE = "13800000001"
SHARED_EMPLOYEE_PHONE = "13800000002"
NEW_USER_PASSWORD = "verify-user-password-updated"
NEXT_USER_PASSWORD = "verify-user-password-rotated"
NEW_SHARED_USER_PASSWORD = "verify-shared-password-updated"
CSRF_HEADER = "X-Yunyu-CSRF"
ORIGIN = "http://testserver"


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    os.environ.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_SESSION_SECRET": "verify-user-auth-session-secret-32-chars",
            "YUNYU_ADMIN_PASSWORD": ADMIN_PASSWORD,
            "YUNYU_ADMIN_USERNAME": "admin",
            "YUNYU_TRUSTED_HOSTS": "testserver,127.0.0.1,localhost",
            "YUNYU_SESSION_COOKIE_SECURE": "0",
            "YUNYU_LOGIN_MAX_FAILURES": "3",
            "YUNYU_LOGIN_IP_MAX_FAILURES": "4",
            "YUNYU_LOGIN_WINDOW_SECONDS": "60",
            "YUNYU_USERS_PATH": str(TMP / "users.json"),
            "YUNYU_CREDITS_PATH": str(TMP / "credits.json"),
            "YUNYU_REVOKED_SESSIONS_PATH": str(TMP / "revoked_sessions.json"),
            "YUNYU_PROJECTS_PATH": str(TMP / "projects.json"),
            "YUNYU_PUBLISHING_PATH": str(TMP / "publishing.json"),
            "YUNYU_AGENT_DB_PATH": str(TMP / "agent.db"),
            "YUNYU_LIBRARY_ROOT": str(TMP / "library"),
            "YUNYU_ALLOW_LOCAL_SERVER_OPEN": "1",
        }
    )
    created_paths: list[Path] = []
    try:
        from yunyu_shortvideo_factory.app import app

        admin = TestClient(app)
        user = TestClient(app)
        verify_multi_user_auth(admin, user, created_paths)
        print("OK")
        print(f"users={TMP / 'users.json'}")
        print(f"credits={TMP / 'credits.json'}")
    finally:
        for path in created_paths:
            try:
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
            except OSError:
                pass
        shutil.rmtree(TMP, ignore_errors=True)


def verify_multi_user_auth(admin: TestClient, user: TestClient, created_paths: list[Path]) -> None:
    response = user.get("/api/users")
    assert response.status_code == 401, response.text

    response = admin.post(
        "/api/auth/login",
        data={"username": "admin", "password": "wrong"},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 401, response.text

    response = admin.post(
        "/api/auth/login",
        data={"username": "admin", "password": ADMIN_PASSWORD},
        headers={"Origin": "http://evil.example"},
    )
    assert response.status_code == 403, response.text

    rate_limited = TestClient(admin.app)
    for _ in range(3):
        response = rate_limited.post(
            "/api/auth/login",
            data={"username": "rateprobe", "password": "wrong"},
            headers={"Origin": ORIGIN},
        )
        assert response.status_code == 401, response.text
    response = rate_limited.post(
        "/api/auth/login",
        data={"username": "rateprobe", "password": "wrong"},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 429, response.text
    response = rate_limited.post(
        "/api/auth/login",
        data={"username": "rateprobe2", "password": "wrong"},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 429, response.text
    response = rate_limited.post(
        "/api/auth/login",
        data={"username": "rateprobe3", "password": "wrong"},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 429, response.text
    clear_login_rate_limit_state()

    admin_csrf = login(admin, "admin", ADMIN_PASSWORD)
    status = admin.get("/api/auth/status").json()
    assert status["authenticated"] is True
    assert status["user"]["role"] == "admin"
    assert status["user"]["credit_account_id"] == "local_user"
    bootstrap = admin.get("/api/workbench-bootstrap")
    assert bootstrap.status_code == 200, bootstrap.text
    bootstrap_data = bootstrap.json()
    assert bootstrap_data["auth"]["authenticated"] is True
    assert bootstrap_data["auth"]["csrf_token"] == admin_csrf
    assert "preferences" in bootstrap_data
    assert "items" in bootstrap_data["accounts"]

    response = admin.post(
        "/api/users",
        json={
            "username": EMPLOYEE_PHONE,
            "phone": EMPLOYEE_PHONE,
            "display_name": "剪辑同事",
            "role": "user",
            "initial_credits": 123,
        },
        headers={CSRF_HEADER: admin_csrf},
    )
    assert response.status_code == 200, response.text
    created = response.json()["user"]
    assert created["username"] == EMPLOYEE_PHONE
    assert created["phone"] == EMPLOYEE_PHONE
    assert created["role"] == "user"
    assert created["credit_account_id"] == f"user_{EMPLOYEE_PHONE}"
    assert created["must_change_password"] is True
    assert "password_hash" not in created
    employee_temporary_password = str(response.json().get("temporary_password") or "")
    assert len(employee_temporary_password) >= 20
    assert employee_temporary_password != EMPLOYEE_PHONE[-4:]
    response = admin.post(
        "/api/users",
        json={
            "username": SHARED_EMPLOYEE_PHONE,
            "phone": SHARED_EMPLOYEE_PHONE,
            "display_name": "共享账户同事",
            "role": "user",
            "credit_account_id": created["credit_account_id"],
        },
        headers={CSRF_HEADER: admin_csrf},
    )
    assert response.status_code == 200, response.text
    shared_temporary_password = str(response.json().get("temporary_password") or "")
    assert len(shared_temporary_password) >= 20
    assert shared_temporary_password != SHARED_EMPLOYEE_PHONE[-4:]

    users = admin.get("/api/users").json()["users"]
    assert any(row["username"] == EMPLOYEE_PHONE and "password_hash" not in row for row in users)
    assert any(row["username"] == SHARED_EMPLOYEE_PHONE and "password_hash" not in row for row in users)
    overview = admin.get("/api/admin/users-overview")
    assert overview.status_code == 200, overview.text
    employee_overview = next(row for row in overview.json()["users"] if row["username"] == EMPLOYEE_PHONE)
    assert employee_overview["credit_balance"] == 123
    assert "recent_transactions" in employee_overview

    user_csrf = login(user, EMPLOYEE_PHONE, employee_temporary_password)
    shared_user = TestClient(admin.app)
    shared_user_csrf = login(shared_user, SHARED_EMPLOYEE_PHONE, shared_temporary_password)
    user_status = user.get("/api/auth/status").json()
    assert user_status["user"]["username"] == EMPLOYEE_PHONE
    assert user_status["user"]["role"] == "user"
    assert user_status["user"]["must_change_password"] is True

    # A one-time temporary password must never grant workspace access.
    response = user.get("/api/workbench-bootstrap")
    assert response.status_code == 403, response.text
    response = user.get("/api/preferences")
    assert response.status_code == 403, response.text
    assert response.json().get("code") == "password_change_required"
    response = user.get("/api/accounts")
    assert response.status_code == 403, response.text
    response = user.post(
        "/api/preferences",
        json={"preferences": {"layout_density": "compact", "default_platform": "xiaohongshu", "unknown": "blocked"}},
        headers={CSRF_HEADER: user_csrf},
    )
    assert response.status_code == 403, response.text
    assert response.json().get("code") == "password_change_required"
    response = user.post(
        "/api/auth/change-password",
        json={"current_password": employee_temporary_password, "new_password": NEW_USER_PASSWORD},
        headers={CSRF_HEADER: user_csrf},
    )
    assert response.status_code == 200, response.text
    assert user.get("/api/credits").status_code == 401
    user = TestClient(admin.app)
    user_csrf = login(user, EMPLOYEE_PHONE, NEW_USER_PASSWORD)
    assert user.get("/api/auth/status").json()["user"]["must_change_password"] is False

    response = shared_user.post(
        "/api/auth/change-password",
        json={"current_password": shared_temporary_password, "new_password": NEW_SHARED_USER_PASSWORD},
        headers={CSRF_HEADER: shared_user_csrf},
    )
    assert response.status_code == 200, response.text
    shared_user = TestClient(admin.app)
    shared_user_csrf = login(shared_user, SHARED_EMPLOYEE_PHONE, NEW_SHARED_USER_PASSWORD)

    response = user.post(
        "/api/preferences",
        json={"preferences": {"layout_density": "compact", "default_platform": "xiaohongshu", "unknown": "blocked"}},
        headers={CSRF_HEADER: user_csrf},
    )
    assert response.status_code == 200, response.text
    assert response.json()["preferences"]["layout_density"] == "compact"
    assert "unknown" not in response.json()["preferences"]
    assert shared_user.get("/api/preferences").json()["preferences"] == {}

    own_credits = user.get("/api/credits").json()
    assert own_credits["account"]["id"] == f"user_{EMPLOYEE_PHONE}"
    assert own_credits["account"]["balance"] == 123

    response = user.get("/api/credits", params={"account_id": "local_user"})
    assert response.status_code == 403, response.text

    response = admin.get("/api/credits", params={"account_id": f"user_{EMPLOYEE_PHONE}"})
    assert response.status_code == 200, response.text
    assert response.json()["account"]["id"] == f"user_{EMPLOYEE_PHONE}"

    response = user.get("/api/users")
    assert response.status_code == 403, response.text

    response = user.post("/api/settings", json={"title": "blocked"}, headers={CSRF_HEADER: user_csrf})
    assert response.status_code == 403, response.text

    response = user.get("/api/startup-check")
    assert response.status_code == 200, response.text
    startup = response.json()
    assert startup["required_ok"] is True
    assert any(item["key"] == "accounts" and item["status"] == "pass" for item in startup["checks"])
    assert_no_repo_path(startup)

    response = user.post(
        "/api/voices/transcribe",
        files={"file": ("voice.wav", BytesIO(b"0" * 2048), "audio/wav")},
        headers={CSRF_HEADER: user_csrf},
    )
    assert response.status_code == 403, response.text

    response = user.post("/api/credits/top-up", json={"amount": 1}, headers={CSRF_HEADER: user_csrf})
    assert response.status_code == 403, response.text

    response = user.post("/api/credits/quote", json={"operation": "mix_preview"})
    assert response.status_code == 403, response.text

    response = user.post(
        "/api/credits/quote",
        json={"operation": "mix_preview"},
        headers={CSRF_HEADER: user_csrf},
    )
    assert response.status_code == 200, response.text
    employee_operating_account_id = verify_public_response_minimization(user, user_csrf)
    create_public_minimization_fixtures(
        created_paths,
        employee_operating_account_id=employee_operating_account_id,
    )
    verify_public_project_media_is_scoped(
        user,
        user_csrf,
        employee_operating_account_id,
        shared_user,
        shared_user_csrf,
    )
    verify_public_error_minimization(f"user_{EMPLOYEE_PHONE}", EMPLOYEE_PHONE)
    verify_script_and_model_public_minimization(user, user_csrf, EMPLOYEE_PHONE)
    verify_employee_can_open_project_library(user, user_csrf)
    verify_unique_generated_audio_path(f"user_{EMPLOYEE_PHONE}", EMPLOYEE_PHONE)
    verify_employee_publishing_is_scoped(user, user_csrf, shared_user, shared_user_csrf)

    response = user.post("/api/auth/logout")
    assert response.status_code == 403, response.text

    logout_probe = TestClient(admin.app)
    logout_probe_csrf = login(logout_probe, EMPLOYEE_PHONE, NEW_USER_PASSWORD)
    copied_cookies = dict(logout_probe.cookies)
    response = logout_probe.post("/api/auth/logout", headers={CSRF_HEADER: logout_probe_csrf})
    assert response.status_code == 200, response.text
    assert logout_probe.get("/api/credits").status_code == 401
    clear_revoked_session_memory()
    assert (TMP / "revoked_sessions.json").exists()
    copied_cookie_client = TestClient(admin.app)
    for name, value in copied_cookies.items():
        copied_cookie_client.cookies.set(name, value, domain="testserver.local")
    assert copied_cookie_client.get("/api/credits").status_code == 401

    create_history_record(
        "verify_editor_history",
        f"user_{EMPLOYEE_PHONE}",
        EMPLOYEE_PHONE,
        created_paths,
        operating_account_id=employee_operating_account_id,
    )
    create_history_record("verify_other_history", "other_account", "other", created_paths)
    user_history = user.get(
        "/api/history",
        params={"account_id": employee_operating_account_id},
    ).json()["records"]
    summaries = {row["summary"] for row in user_history}
    assert "verify_editor_history" in summaries
    assert "verify_other_history" not in summaries
    assert all(not looks_like_absolute_path(row.get("output", "")) for row in user_history)
    assert all("metadata" not in row for row in user_history)
    shared_history = shared_user.get("/api/history").json()["records"]
    shared_summaries = {row["summary"] for row in shared_history}
    assert "verify_editor_history" not in shared_summaries
    admin_history = admin.get("/api/history").json()["records"]
    admin_summaries = {row["summary"] for row in admin_history}
    assert "verify_other_history" in admin_summaries

    create_download_file(
        "yunyu_voice_editor.wav",
        f"user_{EMPLOYEE_PHONE}",
        EMPLOYEE_PHONE,
        created_paths,
        operating_account_id=employee_operating_account_id,
    )
    create_download_file("yunyu_voice_other.wav", "other_account", "other", created_paths)
    response = user.get("/api/download/yunyu_voice_editor.wav", params={"account_id": employee_operating_account_id})
    assert response.status_code == 200, response.text
    response = shared_user.get("/api/download/yunyu_voice_editor.wav")
    assert response.status_code == 404, response.text
    response = user.get("/api/download/yunyu_voice_other.wav", params={"account_id": employee_operating_account_id})
    assert response.status_code == 404, response.text
    response = admin.get("/api/download/yunyu_voice_other.wav")
    assert response.status_code == 200, response.text
    response = user.get("/api/download/yunyu_voice_editor.wav.json", params={"account_id": employee_operating_account_id})
    assert response.status_code == 404, response.text
    response = user.get("/api/download/not_media.txt")
    assert response.status_code == 404, response.text
    response = user.get("/output/yunyu_voice_editor.wav")
    assert response.status_code == 404, response.text
    response = user.post(
        "/api/audio/mix-preview",
        data={
            "audio_filename": "yunyu_voice_other.wav",
            "music_enabled": "false",
            "account_id": employee_operating_account_id,
        },
        headers={CSRF_HEADER: user_csrf},
    )
    assert response.status_code == 400, response.text
    response = shared_user.post(
        "/api/audio/mix-preview",
        data={
            "audio_filename": "yunyu_voice_editor.wav",
            "music_enabled": "false",
            "account_id": employee_operating_account_id,
        },
        headers={CSRF_HEADER: shared_user_csrf},
    )
    assert response.status_code in {403, 404}, response.text

    response = user.post(
        "/api/auth/change-password",
        json={"current_password": NEW_USER_PASSWORD, "new_password": NEXT_USER_PASSWORD},
        headers={CSRF_HEADER: user_csrf},
    )
    assert response.status_code == 200, response.text
    assert user.get("/api/credits").status_code == 401
    assert TestClient(admin.app).post(
        "/api/auth/login",
        data={"username": EMPLOYEE_PHONE, "password": employee_temporary_password},
        headers={"Origin": ORIGIN},
    ).status_code == 401
    user = TestClient(admin.app)
    user_csrf = login(user, EMPLOYEE_PHONE, NEXT_USER_PASSWORD)
    assert user.get("/api/auth/status").json()["user"]["must_change_password"] is False

    response = admin.post(
        "/api/users/reset-password",
        json={"username": EMPLOYEE_PHONE},
        headers={CSRF_HEADER: admin_csrf},
    )
    assert response.status_code == 200, response.text
    assert response.json()["user"]["must_change_password"] is True
    reset_temporary_password = str(response.json().get("temporary_password") or "")
    assert len(reset_temporary_password) >= 20
    assert reset_temporary_password != employee_temporary_password
    assert user.get("/api/credits").status_code == 401
    assert TestClient(admin.app).post(
        "/api/auth/login",
        data={"username": EMPLOYEE_PHONE, "password": NEXT_USER_PASSWORD},
        headers={"Origin": ORIGIN},
    ).status_code == 401
    user = TestClient(admin.app)
    user_csrf = login(user, EMPLOYEE_PHONE, reset_temporary_password)

    response = admin.post(
        "/api/users/disable",
        json={"username": EMPLOYEE_PHONE, "disabled": True},
        headers={CSRF_HEADER: admin_csrf},
    )
    assert response.status_code == 200, response.text

    response = user.get("/api/credits")
    assert response.status_code == 401, response.text

    disabled_login = TestClient(admin.app).post(
        "/api/auth/login",
        data={"username": EMPLOYEE_PHONE, "password": reset_temporary_password},
        headers={"Origin": ORIGIN},
    )
    assert disabled_login.status_code == 401, disabled_login.text


def verify_unique_generated_audio_path(account_id: str, username: str) -> None:
    import yunyu_shortvideo_factory.app as app_module

    captured: dict[str, Path] = {}
    originals = {
        "_spend_credits": app_module._spend_credits,
        "synthesize": app_module.synthesize,
        "_assert_valid_audio": app_module._assert_valid_audio,
        "audio_duration": app_module.audio_duration,
        "build_audio_timeline": app_module.build_audio_timeline,
        "scan_categories": app_module.scan_categories,
        "classify_segments_with_api": app_module.classify_segments_with_api,
        "summarize_script_with_local_ai": app_module.summarize_script_with_local_ai,
        "_resolve_music_options": app_module._resolve_music_options,
        "render_video": app_module.render_video,
    }
    try:
        app_module._spend_credits = lambda *args, **kwargs: None
        app_module.synthesize = lambda script, path, *args, **kwargs: captured.setdefault("audio_path", Path(path))
        app_module._assert_valid_audio = lambda *args, **kwargs: None
        app_module.audio_duration = lambda path: 3.0
        app_module.build_audio_timeline = lambda *args, **kwargs: SimpleNamespace(segments=[], source="verify", message="")
        app_module.scan_categories = lambda: {"verify_category": ["D:/verify/source.mp4"]}
        app_module.classify_segments_with_api = lambda *args, **kwargs: ({}, "verify", "verify")
        app_module.summarize_script_with_local_ai = lambda script: ("verify", "test")
        app_module._resolve_music_options = lambda *args, **kwargs: (False, "", 0.0, True)

        def fake_render_video(script, audio_path, **kwargs):
            path = Path(audio_path)
            assert path.name == "voice.wav"
            assert path.parent.name != "audio"
            assert path.parent.parent.name == "audio"
            assert "latest_voice" not in str(path)
            return {
                "output": str(ROOT / "tmp" / "verify_unique_audio.mp4"),
                "timeline_source": kwargs.get("timeline_source", "verify"),
                "category_source": kwargs.get("category_source", "verify"),
                "music_mix_status": "disabled",
                "background_music": {},
            }

        app_module.render_video = fake_render_video
        meta = app_module._generate_video_meta(
            script="verify unique generated audio path",
            title="verify",
            brand="verify",
            voice_engine="windows",
            voice_profile="",
            voice_clone_mode="voice",
            audio_filename="",
            hook_duration=1.0,
            hook_clip_duration=0.5,
            body_clip_min_duration=1.0,
            body_clip_max_duration=1.0,
            asr_engine="disabled",
            credit_account_id=account_id,
            user_context={
                "sub": username,
                "username": username,
                "role": "user",
                "credit_account_id": account_id,
            },
        )
        assert meta["audio_source"] == "generated"
        assert captured["audio_path"].name == "voice.wav"
    finally:
        for name, value in originals.items():
            setattr(app_module, name, value)


def verify_employee_publishing_is_scoped(
    client: TestClient,
    csrf: str,
    other_client: TestClient,
    other_csrf: str,
) -> None:
    response = client.get("/api/publishing")
    assert response.status_code == 200, response.text
    response = client.post(
        "/api/publishing/accounts",
        json={"platform": "douyin", "name": "employee personal", "scope": "team"},
        headers={CSRF_HEADER: csrf},
    )
    assert response.status_code == 200, response.text
    assert response.json()["account"]["scope"] == "personal"
    own_account = response.json()["account"]
    create_ready_operating_account(other_client, other_csrf, "另一员工验证账号", "xiaohongshu")
    other_account_response = other_client.post(
        "/api/publishing/accounts",
        json={"platform": "xiaohongshu", "name": "other employee personal"},
        headers={CSRF_HEADER: other_csrf},
    )
    assert other_account_response.status_code == 200, other_account_response.text
    other_account = other_account_response.json()["account"]
    response = client.get("/api/publishing")
    assert len(response.json()["accounts"]) == 1
    assert response.json()["accounts"][0]["id"] == own_account["id"]

    other_post_response = other_client.post(
        "/api/publishing/posts",
        json={"title": "other employee post", "account_ids": [other_account["id"]]},
        headers={CSRF_HEADER: other_csrf},
    )
    assert other_post_response.status_code == 200, other_post_response.text
    other_post = other_post_response.json()["post"]
    response = client.post(
        "/api/publishing/posts",
        json={"id": other_post["id"], "title": "blocked overwrite", "account_ids": []},
        headers={CSRF_HEADER: csrf},
    )
    assert response.status_code == 400, response.text
    response = client.post(
        "/api/publishing/posts",
        json={"title": "blocked account binding", "account_ids": [other_account["id"]]},
        headers={CSRF_HEADER: csrf},
    )
    assert response.status_code == 400, response.text
    response = client.post(
        "/api/publishing/posts",
        json={"title": "own publishing task", "account_ids": [own_account["id"]]},
        headers={CSRF_HEADER: csrf},
    )
    assert response.status_code == 200, response.text
    response = client.post(
        "/api/batch/generate",
        json={"scripts": ["verify blocked batch"], "options": {"voice_engine": "windows"}},
        headers={CSRF_HEADER: csrf},
    )
    assert response.status_code == 403, response.text


def create_ready_operating_account(client: TestClient, csrf: str, name: str, platform: str = "douyin") -> str:
    response = client.post(
        "/api/accounts",
        json={"project_id": "yunyu", "name": name, "platform": platform},
        headers={CSRF_HEADER: csrf},
    )
    assert response.status_code == 200, response.text
    account_id = str(response.json()["id"])
    response = client.post(
        f"/api/accounts/{account_id}/intake",
        json={
            "completed_step": 5,
            "payload": {
                "identity": {"business": "local photography", "offer": "short-video content"},
                "positioning": {"positioning": "local practical account", "style": "spoken and concrete"},
                "audience": {"audience": "local families", "conversion_path": "comment to consult"},
                "history": {"history": "new account", "baseline": "new account"},
                "benchmarks": {"benchmarks": "none", "constraints": "do not fabricate cases"},
            },
        },
        headers={CSRF_HEADER: csrf},
    )
    assert response.status_code == 200, response.text
    assert response.json()["intake"]["status"] == "completed"
    return account_id


def verify_employee_can_open_project_library(client: TestClient, csrf: str) -> None:
    import yunyu_shortvideo_factory.app as app_module

    opened: list[Path] = []
    original_open_folder = app_module._open_folder
    try:
        app_module._open_folder = lambda path: opened.append(Path(path))
        response = client.post("/api/projects/open", headers={CSRF_HEADER: csrf})
        assert response.status_code == 200, response.text
        payload = response.json()
        opened_path = Path(payload["opened"])
        assert opened_path.is_relative_to(Path(os.environ["YUNYU_LIBRARY_ROOT"]))
        assert "运营账号" in opened_path.parts, payload
        assert opened and opened[0] == opened_path
    finally:
        app_module._open_folder = original_open_folder


def create_public_minimization_fixtures(
    created_paths: list[Path],
    *,
    employee_operating_account_id: str,
) -> None:
    from yunyu_shortvideo_factory.paths import VOICE_DIR
    from yunyu_shortvideo_factory.projects import project_paths

    project = project_paths()
    scoped_library = project.video_library_dir / "运营账号" / employee_operating_account_id
    category_dir = scoped_library / "authcheck_category"
    category_dir.mkdir(parents=True, exist_ok=True)
    video_path = category_dir / "authcheck_clip.mp4"
    video_path.write_bytes(b"verify-video")

    music_path = project.music_library_dir / "authcheck_music.mp3"
    music_path.parent.mkdir(parents=True, exist_ok=True)
    music_path.write_bytes(b"verify-music")

    voice_dir = VOICE_DIR / "authcheck_voice_public"
    voice_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = voice_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "name": "authcheck_voice_public",
                "reference_audio": str(voice_dir / "reference.wav"),
                "source_audio": str(voice_dir / "source.wav"),
                "transcript": "verify transcript",
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    created_paths.extend([video_path, category_dir, music_path, manifest_path, voice_dir])


def verify_public_response_minimization(client: TestClient, csrf: str) -> str:
    account_id = create_ready_operating_account(client, csrf, "响应脱敏验证账号")
    return account_id


def verify_public_project_media_is_scoped(
    client: TestClient,
    csrf: str,
    account_id: str,
    other_client: TestClient,
    other_csrf: str,
) -> None:
    categories = client.get("/api/categories").json()
    assert categories["root"] == ""
    assert categories["server_paths_visible"] is False
    assert categories["categories"]["authcheck_category"] == ["clip_1"]
    assert_no_repo_path(categories)
    other_account = create_ready_operating_account(other_client, other_csrf, "另一员工素材隔离账号")
    other_categories = other_client.get("/api/categories", params={"account_id": other_account}).json()
    assert "authcheck_category" not in other_categories["categories"], other_categories
    assert_no_repo_path(other_categories)

    music = client.get("/api/music").json()
    assert music["root"] == ""
    assert music["server_paths_visible"] is False
    assert all("path" not in item for item in music["files"])
    assert_no_repo_path(music)

    voices = client.get("/api/voices").json()
    voice = next((item for item in voices if item["name"] == "authcheck_voice_public"), None)
    if voice is not None:
        assert "reference_audio" not in voice
        assert "source_audio" not in voice
        assert voice["audio_label"] == "saved reference"
        assert voice["available"] is True
    else:
        # Pending voices are intentionally isolated from ordinary employees.
        assert all(item.get("available") for item in voices)
    assert_no_repo_path(voices)

    settings = client.get("/api/settings").json()
    assert settings["material_library_dir"] == ""
    assert settings["music_library_dir"] == ""
    assert settings["server_paths_visible"] is False
    assert_no_repo_path(settings)

    response = client.get("/api/cache")
    assert response.status_code == 403, response.text

    import yunyu_shortvideo_factory.app as app_module

    original_generate = app_module._generate_video_meta
    try:
        def fake_generate_video_meta(**kwargs):
            return {
                "output": str(ROOT / "output" / "finished_videos" / "private_final.mp4"),
                "audio": str(ROOT / "tmp" / "private_voice.wav"),
                "download_url": "/api/download/private_final.mp4",
                "segments": [],
                "timeline_source": "verify",
                "category_source": "verify",
                "timeline_message": "verify",
                "category_message": "verify",
                "summary": "verify",
                "music": str(ROOT / "assets" / "music_library" / "authcheck_music.mp3"),
                "music_mix_status": "mixed",
                "background_music": {
                    "enabled": True,
                    "path": str(ROOT / "assets" / "music_library" / "authcheck_music.mp3"),
                    "file": "authcheck_music.mp3",
                    "mix_status": "mixed",
                },
                "source_videos": [str(ROOT / "assets" / "video_library" / "authcheck_category" / "authcheck_clip.mp4")],
                "credits": {"charged": 0},
            }

        app_module._generate_video_meta = fake_generate_video_meta
        response = client.post(
            "/api/generate",
            data={"script": "verify public minimization", "voice_engine": "windows", "account_id": account_id},
            headers={CSRF_HEADER: csrf},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["output"] == "private_final.mp4"
        assert payload["output_file"] == "private_final.mp4"
        assert payload["audio"] == "private_voice.wav"
        assert payload["music"] == "authcheck_music.mp3"
        assert "source_videos" not in payload
        assert "path" not in payload["background_music"]
        assert_no_repo_path(payload)
    finally:
        app_module._generate_video_meta = original_generate
    return account_id


def verify_public_error_minimization(account_id: str, username: str) -> None:
    from fastapi import HTTPException
    import yunyu_shortvideo_factory.app as app_module

    originals = {
        "_spend_credits": app_module._spend_credits,
        "synthesize": app_module.synthesize,
        "_assert_valid_audio": app_module._assert_valid_audio,
        "audio_duration": app_module.audio_duration,
        "build_audio_timeline": app_module.build_audio_timeline,
        "scan_categories": app_module.scan_categories,
        "classify_segments_with_api": app_module.classify_segments_with_api,
        "summarize_script_with_local_ai": app_module.summarize_script_with_local_ai,
        "_resolve_music_options": app_module._resolve_music_options,
        "render_video": app_module.render_video,
    }
    try:
        app_module._spend_credits = lambda *args, **kwargs: None
        app_module.synthesize = lambda *args, **kwargs: None
        app_module._assert_valid_audio = lambda *args, **kwargs: None
        app_module.audio_duration = lambda *args, **kwargs: 3.0
        app_module.build_audio_timeline = lambda *args, **kwargs: SimpleNamespace(segments=[], source="verify", message="")
        app_module.scan_categories = lambda: {"verify_category": [str(ROOT / "assets" / "video_library" / "secret.mp4")]}
        app_module.classify_segments_with_api = lambda *args, **kwargs: ({}, "verify", "verify")
        app_module.summarize_script_with_local_ai = lambda script: ("verify", "test")
        app_module._resolve_music_options = lambda *args, **kwargs: (False, "", 0.0, True)

        def fake_render_video(*args, **kwargs):
            raise RuntimeError(f"ffmpeg failed for {ROOT / 'assets' / 'video_library' / 'secret.mp4'}")

        app_module.render_video = fake_render_video
        try:
            app_module._generate_video_meta(
                script="verify public error minimization",
                title="verify",
                brand="verify",
                voice_engine="windows",
                voice_profile="",
                voice_clone_mode="voice",
                audio_filename="",
                hook_duration=1.0,
                hook_clip_duration=0.5,
                body_clip_min_duration=1.0,
                body_clip_max_duration=1.0,
                asr_engine="disabled",
                credit_account_id=account_id,
                user_context={
                    "sub": username,
                    "username": username,
                    "role": "user",
                    "credit_account_id": account_id,
                },
            )
            raise AssertionError("expected sanitized HTTPException")
        except HTTPException as exc:
            assert exc.status_code == 500
            assert "Video generation failed" in str(exc.detail), exc.detail
            assert_no_repo_path({"detail": exc.detail})
    finally:
        for name, value in originals.items():
            setattr(app_module, name, value)


def verify_script_and_model_public_minimization(client: TestClient, csrf: str, username: str) -> None:
    import yunyu_shortvideo_factory.app as app_module

    originals = {
        "generate_script_with_api": app_module.generate_script_with_api,
        "ollama_status": app_module.ollama_status,
    }
    try:
        def fail_script(*args, **kwargs):
            raise RuntimeError(f"request failed for http://127.0.0.1:11434/api/chat at {ROOT / 'secrets' / '.env'}")

        app_module.generate_script_with_api = fail_script
        response = client.post(
            "/api/script",
            data={"topic": "verify script public minimization"},
            headers={CSRF_HEADER: csrf},
        )
        assert response.status_code == 400, response.text
        detail = response.json()["detail"]
        assert "127.0.0.1" not in str(detail), detail
        assert_no_repo_path({"detail": detail})

        credits = client.get("/api/credits").json()
        assert_no_repo_path(credits)
        serialized_credits = json.dumps(credits, ensure_ascii=False)
        assert "127.0.0.1" not in serialized_credits, serialized_credits
        script_debits = [
            tx for tx in credits["transactions"]
            if tx.get("operation") == "script" and tx.get("type") == "debit"
        ]
        assert script_debits, credits["transactions"]
        metadata = script_debits[0].get("metadata") or {}
        assert metadata.get("username") == username, metadata
        assert metadata.get("user_role") == "user", metadata

        app_module.ollama_status = lambda: {
            "ok": False,
            "api_base": "http://127.0.0.1:11434",
            "model": "qwen2.5:3b",
            "running": False,
            "model_installed": False,
            "message": f"connect failed http://127.0.0.1:11434/api/version {ROOT}",
        }
        response = client.get("/api/local-model")
        assert response.status_code == 200, response.text
        status = response.json()
        assert status["api_base"] == ""
        assert "127.0.0.1" not in json.dumps(status, ensure_ascii=False), status
        assert_no_repo_path(status)

        safe_category_message = app_module._safe_category_message(
            f"failed http://127.0.0.1:11434/api/chat at {ROOT}",
            "keyword",
            {"role": "user", "username": username},
        )
        assert "127.0.0.1" not in safe_category_message, safe_category_message
        assert_no_repo_path({"message": safe_category_message})
    finally:
        for name, value in originals.items():
            setattr(app_module, name, value)


def looks_like_absolute_path(value: object) -> bool:
    text = str(value)
    normalized = text.replace("\\", "/")
    return ":/" in normalized or normalized.startswith("/")


def assert_no_repo_path(payload: object) -> None:
    text = json.dumps(payload, ensure_ascii=False).replace("\\", "/")
    root = str(ROOT).replace("\\", "/")
    assert root not in text, text
    assert "D:/" not in text and "C:/" not in text, text


def clear_login_rate_limit_state() -> None:
    import yunyu_shortvideo_factory.security as security_module

    with security_module._LOGIN_LOCK:
        security_module._LOGIN_FAILURES.clear()


def clear_revoked_session_memory() -> None:
    import yunyu_shortvideo_factory.security as security_module

    with security_module._SESSION_LOCK:
        security_module._REVOKED_SESSION_IDS.clear()


def login(client: TestClient, username: str, password: str) -> str:
    response = client.post("/api/auth/login", data={"username": username, "password": password}, headers={"Origin": ORIGIN})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["csrf_token"]
    return payload["csrf_token"]


def create_history_record(
    summary: str,
    account_id: str,
    username: str,
    created_paths: list[Path],
    *,
    operating_account_id: str = "",
) -> None:
    from yunyu_shortvideo_factory.projects import project_paths

    project = project_paths()
    if operating_account_id:
        project = type(project)(
            project_id=project.project_id,
            name=project.name,
            library_root=project.library_root / "运营账号" / operating_account_id,
            video_library_dir=project.video_library_dir / "运营账号" / operating_account_id,
            music_library_dir=project.music_library_dir / "运营账号" / operating_account_id,
            output_dir=project.output_dir / "运营账号" / operating_account_id,
            finished_video_dir=project.finished_video_dir / "运营账号" / operating_account_id,
        )
    project.finished_video_dir.mkdir(parents=True, exist_ok=True)
    project.output_dir.mkdir(parents=True, exist_ok=True)
    video_path = project.finished_video_dir / f"{summary}.mp4"
    meta_path = project.output_dir / f"{summary}.json"
    video_path.write_bytes(b"verify")
    meta = {
        "summary": summary,
        "output": str(video_path),
        "duration": 1,
        "credit_account_id": account_id,
        "operating_account_id": operating_account_id,
        "user_id": username,
        "username": username,
        "user": {
            "id": username,
            "username": username,
            "role": "user",
            "credit_account_id": account_id,
        },
        "segments": [],
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    created_paths.extend([meta_path, video_path])


def create_download_file(
    filename: str,
    account_id: str,
    username: str,
    created_paths: list[Path],
    *,
    operating_account_id: str = "",
) -> None:
    from yunyu_shortvideo_factory.projects import project_paths

    project = project_paths()
    if operating_account_id:
        project = type(project)(
            project_id=project.project_id,
            name=project.name,
            library_root=project.library_root / "运营账号" / operating_account_id,
            video_library_dir=project.video_library_dir / "运营账号" / operating_account_id,
            music_library_dir=project.music_library_dir / "运营账号" / operating_account_id,
            output_dir=project.output_dir / "运营账号" / operating_account_id,
            finished_video_dir=project.finished_video_dir / "运营账号" / operating_account_id,
        )
    project.output_dir.mkdir(parents=True, exist_ok=True)
    path = project.output_dir / filename
    meta_path = path.with_name(f"{path.name}.json")
    path.write_bytes(b"verify-download")
    meta = {
        "summary": filename,
        "output": str(path),
        "credit_account_id": account_id,
        "operating_account_id": operating_account_id,
        "user_id": username,
        "username": username,
        "user": {
            "id": username,
            "username": username,
            "role": "user",
            "credit_account_id": account_id,
        },
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    created_paths.extend([meta_path, path])


if __name__ == "__main__":
    main()
