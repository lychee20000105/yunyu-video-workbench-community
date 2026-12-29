import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from html import escape
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .asr import build_audio_timeline, transcribe_audio
from .agent_runtime import ACTION_LABELS, AgentRuntime, RuntimeBusyError as AgentRuntimeBusyError, sse_event_stream
from .agent_data import SUPPORTED_EXTENSIONS, analyze_uploaded_file, normalize_uploaded_rows
from .agent_store import AgentStore, MAX_AGENT_INPUT_BYTES, MAX_AGENT_INPUT_CHARS
from .credits import (
    DEFAULT_ACCOUNT_ID,
    CreditError,
    CreditLedger,
    InsufficientCreditsError,
    credit_receipt,
    normalize_account_id,
    quote_credits,
)
from .desktop_update import DESKTOP_DIST_DIR, desktop_client_version, desktop_update_payload, find_latest_installer, installer_download_filename
from .email_registration import (
    EmailRegistrationRejected,
    EmailRegistrationUnavailable,
    register_verified_email,
    send_verification,
)
from .hardware import collect_hardware_report
from .llm import (
    classify_segments_with_api,
    copy_agent_sources,
    generate_script_with_api,
    list_copy_agent_skills,
    ollama_status,
    summarize_script_with_local_ai,
)
from .paths import FINISHED_VIDEO_DIR, MUSIC_LIBRARY_DIR, OUTPUT_DIR, TMP_DIR, VIDEO_LIBRARY_DIR, VOICE_DIR, WEB_DIR, ensure_dirs
from .path_safety import safe_directory, safe_file
from .projects import (
    create_project,
    delete_project,
    ensure_project_dirs,
    list_projects,
    project_name,
    project_paths,
    registered_project_ids,
    rename_project,
    sanitize_project_id,
    set_active_project,
    ProjectPaths,
)
from .production_runtime import ProductionRuntime, RuntimeBusyError as ProductionRuntimeBusyError, production_sse_stream
from .publishing import (
    archive_account,
    archive_post,
    bind_account_ip,
    clone_account,
    clone_post,
    delete_account,
    get_publishing_job,
    list_publishing,
    list_publishing_audit,
    list_publishing_capabilities,
    list_publishing_events,
    list_publishing_jobs,
    migrate_publishing_json,
    pause_publishing_job,
    publishing_health,
    probe_publishing_account,
    queue_publishing_job,
    retry_publishing_job,
    save_account,
    stream_publishing_events,
    save_post,
    update_publishing_login_status,
    update_publishing_target,
    update_post_status,
)
from . import runtime_monitor
from .asr import transcribe_timeline
from .audio_effects import match_effects, scan_sound_effects
from .jianying import build_draft, zip_draft
from .llm import split_subtitles_with_api
from .material_match import list_library_files, plan_material_matches
from .media_backup import create_media_backup, list_media_backups, prune_media_backups, restore_media_backup, verify_media_backup
from .news_video import prepare_news_clips
from .pexels import PexelsError, download_to_library, pexels_status, search_videos
from .rough_cut import clips_from_keeps, plan_rough_cut
from .shortvideo_jobs import JobBusyError, ShortVideoJobStore
from .shortvideo_store import DraftReviewStore
from .visual_tags import rank_assets_by_tags, scan_visual_tags, suggest_tags_for_text, rebuild_visual_index
from .subtitles import assign_timeline, plan_from_lines, plan_subtitles, to_ass, to_srt
from .release import version_payload
from .security import (
    PublicSecurityMiddleware,
    auth_context,
    bootstrap_auth_store,
    check_login_rate_limit,
    clear_session_cookie,
    csrf_token_for_request,
    desktop_features_allowed,
    local_admin_context,
    login_ip_rate_limit_key,
    login_rate_limit_key,
    login_user,
    max_upload_bytes,
    public_docs_enabled,
    public_mode,
    require_admin_context,
    require_same_origin_request,
    record_login_failure,
    record_login_success,
    revoke_session,
    safe_next_path,
    set_session_cookie,
    trusted_proxy_headers_enabled,
    trusted_hosts,
    validate_public_security_config,
)
from .settings import ensure_default_material_dirs, load_settings, public_settings, save_settings
from .templates import (
    TEMPLATE_TYPES,
    export_template_bundle,
    import_template_bundle,
    attach_preview_media,
    clone_template,
    create_template,
    delete_template,
    get_template,
    list_templates,
    preview_media_path,
    validate_preview_media_upload,
    update_template,
)
from .tts import (
    delete_voice_profile,
    doubao_voice_status,
    list_voice_profiles,
    refresh_doubao_voice_profile,
    save_voice_profile,
    synthesize,
    train_doubao_voice_profile,
    update_voice_profile,
    voice_reference_path,
    voxcpm_model_status,
)
from .users import UserError, UserStore
from .video import AUDIO_EXTS, IMAGE_EXTS, VIDEO_EXTS, audio_duration, ffmpeg_exe, pick_category, prepare_final_audio, render_video, scan_categories, scan_image_categories, scan_music_library, split_script, video_duration


ensure_dirs()
ensure_project_dirs()
ensure_default_material_dirs()
validate_public_security_config()
bootstrap_auth_store()
app = FastAPI(
    title="云屿短视频工厂",
    docs_url="/docs" if public_docs_enabled() else None,
    redoc_url="/redoc" if public_docs_enabled() else None,
    openapi_url="/openapi.json" if public_docs_enabled() else None,
)


@app.exception_handler(JobBusyError)
async def shortvideo_job_busy_handler(_request: Request, exc: JobBusyError) -> JSONResponse:
    return JSONResponse({"detail": str(exc), "code": "shortvideo_busy"}, status_code=429)
allowed_hosts = trusted_hosts()
if allowed_hosts:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
app.add_middleware(PublicSecurityMiddleware)
app.mount("/web", StaticFiles(directory=str(WEB_DIR)), name="web")
# Legacy loading assets are kept for browser tabs opened before 1.4.73.
# The current workbench uses ./loading.css and ./loading.js emitted by Vite.
@app.get("/web/loading.html", include_in_schema=False)
def legacy_loading_page() -> HTMLResponse:
    return HTMLResponse((WEB_DIR / "loading.html").read_text(encoding="utf-8"))


if not public_mode():
    app.mount("/output", StaticFiles(directory=str(OUTPUT_DIR)), name="output")
    app.mount("/finished", StaticFiles(directory=str(FINISHED_VIDEO_DIR)), name="finished")
    app.mount("/music", StaticFiles(directory=str(MUSIC_LIBRARY_DIR)), name="music")

DOWNLOAD_EXTS = VIDEO_EXTS | AUDIO_EXTS
MAX_SCRIPT_INPUT_CHARS = 32_000
MAX_SCRIPT_INPUT_BYTES = 128 * 1024
MAX_BATCH_SCRIPTS = 50
MAX_SSE_CURSOR = 10_000_000
agent_store = AgentStore()
agent_runtime = AgentRuntime(agent_store)
production_runtime = ProductionRuntime(agent_store)


@app.middleware("http")
async def record_runtime_client(request: Request, call_next):
    context = auth_context(request)
    if not public_mode() and not context:
        context = local_admin_context()
    runtime_monitor.record_client(
        request.client.host if request.client else "",
        request.headers.get("user-agent", ""),
        request.url.path,
        _public_context(context) if context else {},
    )
    return await call_next(request)


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (WEB_DIR / "home.html").read_text(encoding="utf-8")


@app.get("/app", response_class=HTMLResponse)
def workbench_page() -> str:
    return (WEB_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/download", response_class=HTMLResponse)
def download_page() -> str:
    return (WEB_DIR / "download.html").read_text(encoding="utf-8")


@app.get("/api/health")
def health(request: Request) -> dict:
    hardware = collect_hardware_report().to_dict()
    if _is_public_non_admin(_current_context(request)):
        hardware = {
            "available": True,
            "python_ok": bool(hardware.get("python_ok")),
            "node_ok": bool(hardware.get("node_ok")),
            "git_ok": bool(hardware.get("git_ok")),
            "ffmpeg_on_path": bool(hardware.get("ffmpeg_on_path")),
        }
    return {"ok": True, "hardware": hardware}


@app.get("/api/startup-check")
def startup_check(request: Request) -> dict:
    context = _current_context(request)
    if public_mode() and not context:
        return {"ok": True, "authenticated": False}
    return _startup_environment_check(context)


@app.get("/api/monitor")
def runtime_status(request: Request) -> dict:
    if public_mode():
        require_admin_context(request)
    data = runtime_monitor.snapshot()
    data["hardware"] = collect_hardware_report().to_dict()
    data["public_mode"] = public_mode()
    data["version"] = version_payload()
    return data


@app.get("/api/ping")
def ping() -> dict:
    return {"ok": True}


@app.get("/api/version")
def app_version() -> dict:
    payload = version_payload()
    payload["update"] = runtime_monitor.update_state()
    return payload


@app.get("/api/desktop-client/update")
def desktop_client_update(current: str = "") -> dict:
    return desktop_update_payload(current)


@app.get("/api/desktop-client/download/latest")
def desktop_client_download_latest() -> FileResponse:
    latest = find_latest_installer()
    if not latest:
        raise HTTPException(404, "桌面客户端安装包不存在，请先在主电脑打包。")
    try:
        resolved = latest.resolve(strict=True)
    except OSError as exc:
        raise HTTPException(404, "桌面客户端安装包不存在，请先在主电脑打包。") from exc
    if latest.is_symlink() or not resolved.is_file() or resolved.parent != DESKTOP_DIST_DIR.resolve():
        raise HTTPException(404, "桌面客户端安装包不存在，请先在主电脑打包。")
    return FileResponse(str(resolved), filename=installer_download_filename(desktop_client_version()))


@app.get("/api/desktop-client/download/{filename}")
def desktop_client_download(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    latest = find_latest_installer()
    public_name = installer_download_filename(desktop_client_version())
    if safe_name != filename or not latest or safe_name not in {latest.name, public_name}:
        raise HTTPException(404, "桌面客户端安装包不存在，请先在主电脑打包。")
    try:
        resolved = latest.resolve(strict=True)
    except OSError as exc:
        raise HTTPException(404, "桌面客户端安装包不存在，请先在主电脑打包。") from exc
    if latest.is_symlink() or not resolved.is_file() or resolved.parent != DESKTOP_DIST_DIR.resolve():
        raise HTTPException(404, "桌面客户端安装包不存在，请先在主电脑打包。")
    return FileResponse(str(resolved), filename=public_name)


@app.post("/api/update/restart")
def update_restart(request: Request, payload: dict | None = None) -> dict:
    if public_mode():
        require_admin_context(request)
    payload = payload or {}
    target_version = str(payload.get("target_version") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    result = runtime_monitor.request_restart_when_idle(target_version=target_version, reason=reason)
    result["version"] = version_payload()
    return result


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/app") -> str:
    if public_mode() and auth_context(request):
        return RedirectResponse(safe_next_path(next))  # type: ignore[return-value]
    return _login_html(safe_next_path(next), request=request)


@app.get("/register", response_class=HTMLResponse)
def register_page() -> str:
    return (WEB_DIR / "register.html").read_text(encoding="utf-8")


@app.post("/api/auth/email-verification/send")
def auth_send_email_verification(request: Request, payload: dict) -> JSONResponse:
    require_same_origin_request(request)
    email = payload.get("email")
    client_ip = request.client.host if request.client else ""
    try:
        result = send_verification(email, client_ip)
    except EmailRegistrationUnavailable as exc:
        raise HTTPException(503, str(exc), headers={"Cache-Control": "no-store"}) from None
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/auth/register-email")
def auth_register_email(request: Request, payload: dict) -> JSONResponse:
    require_same_origin_request(request)
    password = payload.get("password")
    confirmation = payload.get("password_confirmation")
    if not isinstance(password, str) or not isinstance(confirmation, str) or password != confirmation:
        raise HTTPException(400, str(EmailRegistrationRejected()), headers={"Cache-Control": "no-store"})
    try:
        user = register_verified_email(
            payload.get("email"),
            payload.get("code"),
            password,
        )
    except EmailRegistrationRejected as exc:
        raise HTTPException(400, str(exc), headers={"Cache-Control": "no-store"}) from None
    except EmailRegistrationUnavailable as exc:
        raise HTTPException(503, str(exc), headers={"Cache-Control": "no-store"}) from None
    # Do not log in automatically: successful registration never grants a
    # session cookie until the user explicitly completes the normal login flow.
    return JSONResponse(
        {
            "ok": True,
            "username": str(user.get("username") or ""),
            "message": "邮箱验证通过，账号已创建。现在可以使用邮箱登录。",
        },
        headers={"Cache-Control": "no-store"},
    )


@app.post("/login")
async def login_form(request: Request) -> Response:
    require_same_origin_request(request)
    form = await request.form()
    username = str(form.get("username") or "admin")
    password = str(form.get("password") or "")
    next_path = safe_next_path(str(form.get("next") or "/app"))
    rate_key = login_rate_limit_key(request, username)
    ip_rate_key = login_ip_rate_limit_key(request)
    check_login_rate_limit(rate_key, ip_rate_key)
    remember = str(form.get("remember") or "").lower() in {"1", "true", "on", "yes"}
    login = login_user(username, password, remember=remember)
    if not login:
        record_login_failure(rate_key, ip_rate_key)
        return HTMLResponse(
            _login_html(
                next_path,
                username=username,
                error_message="用户名不存在或密码错误。请检查用户名和密码；如果确认输入无误，请联系管理员核实账号是否已开通。",
                request=request,
            ),
            status_code=401,
            headers={"Cache-Control": "no-store"},
        )
    record_login_success(rate_key, ip_rate_key)
    token, _payload = login
    response = RedirectResponse(next_path, status_code=303)
    set_session_cookie(response, token, remember=remember)
    return response


@app.post("/api/auth/login")
async def auth_login(request: Request) -> JSONResponse:
    require_same_origin_request(request)
    form = await request.form()
    username = str(form.get("username") or "admin")
    password = str(form.get("password") or "")
    rate_key = login_rate_limit_key(request, username)
    ip_rate_key = login_ip_rate_limit_key(request)
    check_login_rate_limit(rate_key, ip_rate_key)
    remember = str(form.get("remember") or "").lower() in {"1", "true", "on", "yes"}
    login = login_user(username, password, remember=remember)
    if not login:
        record_login_failure(rate_key, ip_rate_key)
        raise HTTPException(401, "用户名或密码不正确。")
    record_login_success(rate_key, ip_rate_key)
    token, payload = login
    response = JSONResponse({
        "ok": True,
        "csrf_token": payload["csrf"],
        "expires_at": payload["exp"],
        "user": _public_context(payload),
    })
    set_session_cookie(response, token, remember=remember)
    return response


@app.post("/api/auth/logout")
def auth_logout(request: Request) -> JSONResponse:
    revoke_session(_current_context(request))
    response = JSONResponse({"ok": True})
    clear_session_cookie(response)
    return response


@app.post("/api/auth/change-password")
def auth_change_password(request: Request, payload: dict) -> JSONResponse:
    context = _current_context(request)
    if bool(context.get("must_change_password")):
        expected = str(context.get("csrf") or "")
        provided = request.headers.get("X-Yunyu-CSRF", "")
        if not expected or not provided or not __import__("hmac").compare_digest(provided, expected):
            raise HTTPException(403, "CSRF 校验失败，请刷新页面后重试。")
    try:
        user = UserStore().change_password(
            str(context.get("sub") or context.get("username") or ""),
            str(payload.get("current_password") or ""),
            str(payload.get("new_password") or ""),
        )
        revoke_session(context)
        response = JSONResponse({"ok": True, "user": user, "relogin_required": True})
        clear_session_cookie(response)
        return response
    except UserError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/auth/status")
def auth_status(request: Request) -> dict:
    context = auth_context(request)
    if not public_mode() and not context:
        context = local_admin_context()
    return {
        "public_mode": public_mode(),
        "authenticated": True if not public_mode() else bool(context),
        "csrf_token": "" if not public_mode() else csrf_token_for_request(request),
        "expires_at": int((context or {}).get("exp") or 0),
        "user": _public_context(context) if context else None,
    }


@app.get("/api/workbench-bootstrap")
def workbench_bootstrap(request: Request) -> dict:
    """Return the authenticated first-paint state in one round trip."""
    auth = auth_status(request)
    if not auth.get("authenticated"):
        raise HTTPException(401, "请先登录后再打开工作台。")
    user = auth.get("user") or {}
    if user.get("must_change_password"):
        return {
            "version": 1,
            "auth": auth,
            "preferences": {"preferences": {}},
            "accounts": {"items": [], "active_account_id": ""},
        }
    return {
        "version": 1,
        "auth": auth,
        "preferences": user_preferences(request),
        "accounts": accounts_list(request, include_archived=True),
    }


@app.get("/api/users")
def users_list(request: Request) -> dict:
    require_admin_context(request)
    return {"users": UserStore().list_users()}


@app.get("/api/admin/users-overview")
def users_overview(request: Request) -> dict:
    """Return the user directory with real credit balances in one request."""
    require_admin_context(request)
    rows: list[dict] = []
    for user in UserStore().list_users():
        account_id = str(user.get("credit_account_id") or DEFAULT_ACCOUNT_ID)
        summary = CreditLedger().summary(account_id, limit=12)
        transactions = list(summary.get("transactions") or [])
        recent_spend = sum(
            abs(int(item.get("amount") or 0))
            for item in transactions
            if str(item.get("type") or "") == "debit"
        )
        rows.append(
            {
                **user,
                "credit_balance": int((summary.get("account") or {}).get("balance") or 0),
                "recent_spend": recent_spend,
                "recent_transactions": transactions[:5],
            }
        )
    return {"users": rows, "count": len(rows)}


@app.post("/api/users")
def users_create(request: Request, payload: dict) -> dict:
    require_admin_context(request)
    try:
        phone = str(payload.get("phone") or payload.get("username") or "")
        password = str(payload.get("password") or "")
        user = UserStore().create_user(
            str(payload.get("username") or phone),
            password,
            display_name=str(payload.get("display_name") or ""),
            role=str(payload.get("role") or "user"),
            credit_account_id=str(payload.get("credit_account_id") or ""),
            phone=phone,
            password_temporary=not bool(password),
        )
        CreditLedger().summary(user["credit_account_id"])
        initial_credits = int(payload.get("initial_credits") or 0)
        if initial_credits > 0:
            CreditLedger().top_up(
                initial_credits,
                reason="创建用户初始赠送积分",
                account_id=user["credit_account_id"],
                operator=_operator_name(request),
            )
        temporary_password = str(user.pop("temporary_password", ""))
        response = {"user": user, "credit_summary": CreditLedger().summary(user["credit_account_id"])}
        if temporary_password:
            response["temporary_password"] = temporary_password
        return response
    except (UserError, CreditError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/users/update")
def users_update(request: Request, payload: dict) -> dict:
    require_admin_context(request)
    try:
        user = UserStore().update_user(
            str(payload.get("username") or payload.get("id") or ""),
            display_name=str(payload.get("display_name")) if "display_name" in payload else None,
            role=str(payload.get("role")) if "role" in payload else None,
            status=str(payload.get("status")) if "status" in payload else None,
            credit_account_id=str(payload.get("credit_account_id")) if "credit_account_id" in payload else None,
        )
        CreditLedger().summary(user["credit_account_id"])
        return {"user": user}
    except (UserError, CreditError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/users/reset-password")
def users_reset_password(request: Request, payload: dict) -> dict:
    require_admin_context(request)
    try:
        username = str(payload.get("username") or payload.get("id") or "")
        password = str(payload.get("password") or "")
        user = UserStore().reset_password(username, password) if password else UserStore().reset_to_temporary_user_password(username)
        temporary_password = str(user.pop("temporary_password", ""))
        response = {"user": user}
        if temporary_password:
            response["temporary_password"] = temporary_password
        return response
    except UserError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/users/disable")
def users_disable(request: Request, payload: dict) -> dict:
    require_admin_context(request)
    try:
        user = UserStore().disable_user(
            str(payload.get("username") or payload.get("id") or ""),
            disabled=bool(payload.get("disabled", True)),
        )
        return {"user": user}
    except UserError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/settings")
def get_settings(request: Request) -> dict:
    context = _current_context(request)
    settings = public_settings()
    project = _project_paths()
    settings["material_library_dir"] = str(project.video_library_dir)
    settings["music_library_dir"] = str(project.music_library_dir)
    return _sanitize_settings_for_response(settings, context)


@app.post("/api/settings")
def update_settings(request: Request, payload: dict) -> dict:
    require_admin_context(request)
    try:
        settings = save_settings(payload)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    project = _project_paths()
    settings["material_library_dir"] = str(project.video_library_dir)
    settings["music_library_dir"] = str(project.music_library_dir)
    return settings


@app.get("/api/media-backups")
def media_backups_list(request: Request, account_id: str = "") -> dict:
    require_admin_context(request)
    project, operating_account_id = _shortvideo_project(request, account_id)
    scope = str(project.project_id)
    try:
        return list_media_backups(project.video_library_dir, 30, scope=scope)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/media-backups")
def media_backups_create(request: Request, payload: dict) -> dict:
    require_admin_context(request)
    project, operating_account_id = _shortvideo_project(request, str(payload.get("account_id") or ""))
    scope = str(project.project_id)
    try:
        result = create_media_backup(project.video_library_dir, label=str(payload.get("label") or "manual"), scope=scope)
        prune_media_backups(project.video_library_dir, int(payload.get("keep") or 3))
        return result
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/media-backups/{archive_name}/verify")
def media_backups_verify(request: Request, archive_name: str, payload: dict) -> dict:
    require_admin_context(request)
    project, operating_account_id = _shortvideo_project(request, str(payload.get("account_id") or ""))
    scope = str(project.project_id)
    try:
        return verify_media_backup(project.video_library_dir, archive_name, scope=scope)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/media-backups/{archive_name}/restore")
def media_backups_restore(request: Request, archive_name: str, payload: dict) -> dict:
    require_admin_context(request)
    if str(payload.get("confirm_text") or "") != "恢复":
        raise HTTPException(400, "恢复素材需要输入“恢复”确认。")
    project, operating_account_id = _shortvideo_project(request, str(payload.get("account_id") or ""))
    scope = str(project.project_id)
    try:
        return restore_media_backup(project.video_library_dir, archive_name, scope=scope)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/media-backups/{archive_name}/download")
def media_backups_download(request: Request, archive_name: str, account_id: str = "") -> FileResponse:
    require_admin_context(request)
    project, operating_account_id = _shortvideo_project(request, account_id)
    scope = str(project.project_id)
    listing = list_media_backups(project.video_library_dir, 100, scope=scope)
    row = next((item for item in listing.get("items", []) if item.get("name") == archive_name), None)
    if not row:
        raise HTTPException(404, "备份包不存在。")
    root = Path(str(listing.get("root") or ""))
    path = safe_file(root / Path(archive_name).name, root, {".zip"})
    if not path:
        raise HTTPException(404, "备份包不存在。")
    return FileResponse(str(path), media_type="application/zip", filename=path.name)


@app.get("/api/projects")
def projects(request: Request) -> dict:
    context = _current_context(request)
    return _sanitize_projects_for_response(_projects_with_usage(), context)


@app.post("/api/projects/active")
def projects_active(request: Request, payload: dict) -> dict:
    context = require_admin_context(request)
    try:
        set_active_project(str(payload.get("project_id") or ""))
        return _sanitize_projects_for_response(_projects_with_usage(), context)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/projects")
def projects_create(request: Request, payload: dict) -> dict:
    context = require_admin_context(request)
    try:
        result = create_project(str(payload.get("name") or ""), str(payload.get("library_root") or ""))
        response = _projects_with_usage()
        response["created_project"] = next(
            (item for item in response["projects"] if item["id"] == result["project"]["id"]),
            result["project"],
        )
        return _sanitize_projects_for_response(response, context)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.patch("/api/projects/{project_id}")
def projects_rename(request: Request, project_id: str, payload: dict) -> dict:
    context = require_admin_context(request)
    try:
        result = rename_project(project_id, str(payload.get("name") or ""))
        agent_store.sync_merchant_project_name(str(result["project"]["id"]), str(result["project"]["name"]))
        response = _projects_with_usage()
        response["updated_project"] = result["project"]
        return _sanitize_projects_for_response(response, context)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/projects/{project_id}")
def projects_delete(request: Request, project_id: str) -> dict:
    context = require_admin_context(request)
    clean_project_id = sanitize_project_id(project_id)
    if not clean_project_id:
        raise HTTPException(400, "项目不存在")
    account_count = agent_store.project_account_count(clean_project_id)
    if account_count:
        raise HTTPException(
            409,
            f"这个项目仍关联 {account_count} 个运营账号。请先归档并删除账号，或保留这个项目。",
        )
    try:
        agent_store.delete_unused_merchant_project(clean_project_id)
        result = delete_project(clean_project_id)
        response = _projects_with_usage()
        response["deleted_project"] = result["deleted_project"]
        return _sanitize_projects_for_response(response, context)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/projects/open")
def open_project_library(request: Request, account_id: str = "") -> dict:
    _ensure_desktop_feature_allowed(request)
    if public_mode() and account_id:
        project, _ = _project_for_account_request(request, account_id)
    elif public_mode():
        project, _ = _project_for_account_request(request)
    else:
        project = ensure_project_dirs()
    _open_folder(project.library_root)
    return {"opened": str(project.library_root)}


@app.get("/api/voices")
def voices(request: Request, include_pending: bool = False) -> list[dict]:
    context = _current_context(request)
    if include_pending:
        require_admin_context(request)
    profiles = _voice_profile_catalog(include_pending=include_pending)
    return _sanitize_voice_profiles_for_response(profiles, context)


@app.get("/api/voices/{name}/preview")
def voice_reference_preview(request: Request, name: str) -> FileResponse:
    context = _current_context(request)
    # Preview authorization must match the catalog: a non-admin must never
    # retrieve a pending profile merely by guessing its directory name.
    profile = next(
        (
            item
            for item in _voice_profile_catalog(include_pending=not _is_public_non_admin(context))
            if str(item.get("name") or "") == name
        ),
        None,
    )
    if not profile:
        raise HTTPException(404, "声音配置不存在。")
    path = voice_reference_path(name) or Path("__invalid_voice_profile__")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise HTTPException(404, "参考音频不存在。") from exc
    if not resolved.is_file() or VOICE_DIR.resolve() not in resolved.parents or resolved.suffix.lower() not in AUDIO_EXTS:
        raise HTTPException(404, "参考音频不存在。")
    return FileResponse(str(resolved), filename=f"{name}{resolved.suffix.lower()}")


@app.get("/api/templates")
def templates_list(request: Request, type: str = "", include_pending: bool = False) -> list[dict]:
    template_type = str(type or "").strip()
    if template_type and template_type not in TEMPLATE_TYPES:
        raise HTTPException(400, "模板类型不正确。")
    context = _current_context(request)
    if include_pending:
        require_admin_context(request)
    return list_templates(context, template_type, include_pending=include_pending)


@app.post("/api/templates")
def templates_create(request: Request, payload: dict) -> dict:
    try:
        return create_template(payload, _current_context(request))
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/templates/{template_id}/bundle")
def templates_export_bundle(request: Request, template_id: str) -> dict:
    try:
        return export_template_bundle(template_id, _current_context(request))
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/templates/bundle/import")
async def templates_import_bundle(request: Request, payload: dict | None = None) -> dict:
    require_same_origin_request(request)
    context = _current_context(request)
    if payload is None:
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(400, "模板包不是有效的 JSON。") from exc
    try:
        return import_template_bundle(payload, context)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/templates/{template_id}/update")
def templates_update(request: Request, template_id: str, payload: dict) -> dict:
    try:
        return update_template(template_id, payload, _current_context(request))
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/templates/{template_id}/clone")
def templates_clone(request: Request, template_id: str) -> dict:
    try:
        return clone_template(template_id, _current_context(request))
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/templates/{template_id}/delete")
def templates_delete(request: Request, template_id: str, payload: dict) -> dict:
    try:
        return delete_template(template_id, str(payload.get("confirm_text") or ""), _current_context(request))
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/templates/{template_id}/media")
async def templates_upload_media(request: Request, template_id: str, file: UploadFile = File(...)) -> dict:
    # Authorize before reading an attacker-controlled request body. This keeps
    # a large upload to another user's template from becoming a memory cost.
    suffix = Path(file.filename or "").suffix
    try:
        validate_preview_media_upload(template_id, suffix, _current_context(request))
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    content = await _read_upload_bytes(
        file,
        VIDEO_EXTS | AUDIO_EXTS,
        "模板预览媒体",
        max_upload_bytes("template"),
    )
    try:
        return attach_preview_media(template_id, Path(file.filename or "").suffix, content, _current_context(request))
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/templates/{template_id}/media")
def templates_preview_media(request: Request, template_id: str) -> FileResponse:
    try:
        path = preview_media_path(template_id, _current_context(request))
    except Exception as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(str(path), filename=path.name)


@app.post("/api/voices")
async def upload_voice(
    request: Request,
    name: str = Form(...),
    transcript: str = Form(""),
    file: UploadFile = File(...),
) -> dict:
    require_admin_context(request)
    content = await _read_upload_bytes(file, AUDIO_EXTS, "声音文件", max_upload_bytes("voice"))
    return save_voice_profile(name, content, file.filename or "reference.wav", transcript)


@app.post("/api/voices/update")
async def update_voice(
    request: Request,
    name: str = Form(...),
    new_name: str = Form(...),
    transcript: str = Form(""),
    file: UploadFile | None = File(None),
) -> dict:
    require_admin_context(request)
    audio_bytes = await _read_upload_bytes(file, AUDIO_EXTS, "声音文件", max_upload_bytes("voice")) if file else None
    try:
        return update_voice_profile(name, new_name, transcript, audio_bytes, file.filename if file else "")
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/voices/delete")
def delete_voice(request: Request, payload: dict) -> dict:
    require_admin_context(request)
    name = str(payload.get("name") or "").strip()
    confirm_text = str(payload.get("confirm_text") or "").strip()
    if not name:
        raise HTTPException(400, "声音配置名称不能为空。")
    try:
        result = delete_voice_profile(name, confirm_text)
        settings = load_settings()
        if settings.get("default_voice_profile") == name:
            save_settings({"default_voice_profile": ""})
        return result
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/voices/transcribe")
async def transcribe_voice(request: Request, file: UploadFile = File(...)) -> dict:
    require_admin_context(request)
    content = await _read_upload_bytes(file, AUDIO_EXTS, "音频文件", max_upload_bytes("voice"))
    suffix = Path(file.filename or "").suffix.lower() or ".wav"
    transcribe_dir = safe_directory(TMP_DIR / "voice_transcribe", TMP_DIR)
    if not transcribe_dir:
        raise HTTPException(500, "音频转写临时目录不可用，请联系管理员。")
    transcribe_dir.mkdir(parents=True, exist_ok=True)
    source_path = transcribe_dir / f"{uuid4().hex[:10]}{suffix}"
    source_path.write_bytes(content)
    try:
        transcript = runtime_monitor.run_heavy_task(
            "asr",
            "识别参考音频文字稿",
            _client_label(request),
            _current_context(request),
            lambda: transcribe_audio(source_path),
            lambda text: str(text)[:80],
        )
        return {"transcript": transcript}
    except Exception as exc:
        raise HTTPException(500, f"音频文字稿识别失败：{exc}") from exc
    finally:
        source_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Short-video factory: subtitle QA, material matching, Jianying drafts,
# talking-head rough cuts, sound effects and optional Pexels search.
# ---------------------------------------------------------------------------

shortvideo_jobs = ShortVideoJobStore(limit=60)
SHORTVIDEO_WORKSPACE = "短视频工厂"
SHORTVIDEO_SUBTITLE_PRESETS = {
    "balanced": {"label": "均衡字幕", "min_chars": 5, "max_chars": 15, "emphasis_ratio": 30},
    "large": {"label": "大字快读", "min_chars": 4, "max_chars": 11, "emphasis_ratio": 40},
    "dense": {"label": "信息流", "min_chars": 6, "max_chars": 18, "emphasis_ratio": 20},
}


def _shortvideo_root(project) -> Path:
    root = project.output_dir / SHORTVIDEO_WORKSPACE
    root.mkdir(parents=True, exist_ok=True)
    return root


def _shortvideo_drafts_root(project) -> Path:
    root = _shortvideo_root(project) / "drafts"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _shortvideo_uploads_root(project) -> Path:
    root = _shortvideo_root(project) / "uploads"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _shortvideo_draft_dir(project, draft_id: str) -> Path | None:
    safe_id = "".join(ch for ch in str(draft_id or "") if ch.isalnum() or ch in {"-", "_"})
    if not safe_id or safe_id != str(draft_id or ""):
        return None
    root = _shortvideo_drafts_root(project)
    return safe_directory(root / safe_id, root)


def _stamp_draft_access(draft_dir: Path, request: Request, operating_account_id: str = "") -> None:
    owner_id, _, _ = _agent_identity(request)
    (Path(draft_dir) / "draft_access.json").write_text(
        json.dumps({"owner_id": owner_id, "operating_account_id": str(operating_account_id or "")}, ensure_ascii=False),
        encoding="utf-8",
    )


def _authorize_draft_access(request: Request, draft_dir: Path, operating_account_id: str = "") -> None:
    owner_id, context, _ = _agent_identity(request)
    access_path = Path(draft_dir) / "draft_access.json"
    if not access_path.is_file():
        raise HTTPException(403, "这个草稿没有访问记录，不能打开。")
    try:
        access = json.loads(access_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(403, "草稿访问记录损坏。") from exc
    recorded_account = str(access.get("operating_account_id") or "")
    # Operating-account isolation applies to every caller, including admins.
    # An admin may inspect another owner's draft only by selecting its exact
    # account; an account mismatch is never a valid fallback.
    if recorded_account and operating_account_id and recorded_account != operating_account_id:
        raise HTTPException(403, "这个草稿属于其他运营账号。")
    if str(context.get("role") or "") == "admin":
        return
    if str(access.get("owner_id") or "") != owner_id:
        raise HTTPException(403, "没有权限打开这个草稿。")


def _shortvideo_int(payload: dict, key: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(payload.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _shortvideo_owner(request: Request) -> tuple[str, dict, bool]:
    return _agent_identity(request)


def _shortvideo_project(request: Request, account_id: str = ""):
    project, operating_account_id = _project_for_account_request(request, account_id)
    # Shared project paths (categories, settings and project admin routes) must
    # not walk into the per-account subtree. Short-video routes use this project
    # view, whose roots are already scoped for a public non-admin member.
    return project, operating_account_id


def _review_store(project) -> DraftReviewStore:
    return DraftReviewStore(_shortvideo_drafts_root(project))


def _shortvideo_audio_candidate(project, payload: dict) -> Path | None:
    raw = str(payload.get("audio_path") or "").strip()
    if raw:
        candidate = safe_file(Path(raw), project.output_dir, AUDIO_EXTS)
        if not candidate:
            candidate = safe_file(Path(raw), project.music_library_dir, AUDIO_EXTS)
        return candidate
    name = Path(str(payload.get("audio_name") or "")).name
    source = str(payload.get("audio_source") or "auto").lower()
    roots = [project.output_dir, project.music_library_dir] if source == "auto" else (
        [project.music_library_dir] if source == "music" else [project.output_dir]
    )
    for root in roots:
        candidate = safe_file(root / name, root, AUDIO_EXTS) if name else None
        if candidate:
            return candidate
    return None


def _shortvideo_overlay_candidate(project, value: object) -> Path | None:
    """Resolve an overlay asset by path, exact filename or visual-index ID.

    Paths are always rebound to the current project's video library.  Asset IDs
    avoid exposing absolute server paths to public users.
    """
    raw = str(value or "").strip()
    if not raw:
        return None
    allowed = VIDEO_EXTS | IMAGE_EXTS
    direct = safe_file(Path(raw), project.video_library_dir, allowed)
    if direct:
        return direct
    token = Path(raw).name
    if re.fullmatch(r"[0-9a-f]{24}", token):
        try:
            assets = scan_visual_tags(
                project.video_library_dir,
                temp_dir=_shortvideo_root(project) / "frames",
            ).get("assets", [])
        except Exception:
            assets = []
        for asset in assets:
            if str(asset.get("asset_id") or "") == token:
                return safe_file(Path(str(asset.get("path") or "")), project.video_library_dir, allowed)
    matches: list[Path] = []
    seen: set[Path] = set()
    if token and not any(char in token for char in ("/", "\\", ":", "\0")):
        for candidate in project.video_library_dir.rglob(token):
            safe = safe_file(candidate, project.video_library_dir, allowed)
            if safe and safe not in seen:
                seen.add(safe)
                matches.append(safe)
                if len(matches) > 1:
                    break
    return matches[0] if len(matches) == 1 else None


def _shortvideo_overlay_clips(project, rows: object, *, field: str, limit: int) -> list[dict]:
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise HTTPException(400, f"{field} 必须是列表。")
    clips: list[dict] = []
    for row in rows[:limit]:
        if not isinstance(row, dict):
            raise HTTPException(400, f"{field} 包含无效项目。")
        candidate = _shortvideo_overlay_candidate(
            project,
            row.get("asset_id") or row.get("path") or row.get("name"),
        )
        if not candidate:
            raise HTTPException(400, f"{field} 素材不在当前项目素材库，或文件不存在。")
        try:
            start = max(0.0, min(86_400.0, float(row.get("start") or 0.0)))
            source_start = max(0.0, min(86_400.0, float(row.get("source_start") or 0.0)))
            duration = max(0.3, min(1_800.0, float(row.get("duration") or 3.0)))
            x = max(-1.5, min(1.5, float(row.get("x") if row.get("x") is not None else 0.0)))
            y = max(-1.5, min(1.5, float(row.get("y") if row.get("y") is not None else 0.0)))
            scale = max(0.08, min(3.0, float(row.get("scale") if row.get("scale") is not None else 1.0)))
            alpha = max(0.0, min(1.0, float(row.get("alpha") if row.get("alpha") is not None else 1.0)))
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, f"{field} 时间或画面参数无效。") from exc
        clips.append({
            "path": str(candidate),
            "asset_id": str(row.get("asset_id") or ""),
            "start": round(start, 3),
            "source_start": round(source_start, 3),
            "duration": round(duration, 3),
            "x": round(x, 3),
            "y": round(y, 3),
            "scale": round(scale, 3),
            "alpha": round(alpha, 3),
        })
    return clips


def _shortvideo_public_visual_rows(rows: list[dict], context: dict) -> list[dict]:
    if not _is_public_non_admin(context):
        return rows
    public = []
    for row in rows:
        item = {key: value for key, value in row.items() if key not in {"path", "hint"}}
        item["path"] = ""
        public.append(item)
    return public


def _shortvideo_bool(payload: dict, key: str, default: bool = False) -> bool:
    value = payload.get(key, default)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _shortvideo_bilingual_plan(lines: list[dict], translations: list[str]) -> list[dict]:
    result=[]
    for index,line in enumerate(lines):
        row=dict(line)
        row["translation"]=str(translations[index]).strip() if index < len(translations) else ""
        result.append(row)
    return result


def _shortvideo_lines(payload: dict, *, required: bool = True) -> list[str]:
    raw = payload.get("lines")
    if raw is None and payload.get("text"):
        raw = plan_subtitles(str(payload.get("text") or ""), min_chars=5, max_chars=15).lines
        raw = [line.text for line in raw]
    if not isinstance(raw, list):
        raise HTTPException(400, "lines 必须是字符串数组。")
    lines = [str(item).strip() for item in raw if str(item).strip()]
    if required and not lines:
        raise HTTPException(400, "字幕内容不能为空。")
    if len(lines) > 800:
        raise HTTPException(413, "一次最多处理 800 行字幕。")
    total = sum(len(item) for item in lines)
    if total > MAX_SCRIPT_INPUT_CHARS:
        raise HTTPException(413, "字幕内容过长。")
    return lines


def _shortvideo_public_lines(lines: list[dict], context: dict) -> list[dict]:
    if not _is_public_non_admin(context):
        return lines
    sanitized = []
    for item in lines:
        row = dict(item)
        row["files"] = [Path(str(path)).name for path in (item.get("files") or [])]
        sanitized.append(row)
    return sanitized


@app.get("/api/shortvideo/overview")
def shortvideo_overview(request: Request, account_id: str = "") -> dict:
    owner_id, context, _ = _shortvideo_owner(request)
    project, operating_account_id = _shortvideo_project(request, account_id)
    categories = _scan_project_categories(project)
    drafts = []
    root = _shortvideo_drafts_root(project)
    for item in sorted(root.iterdir(), key=lambda path: path.stat().st_mtime, reverse=True):
        manifest = item / "draft_manifest.json"
        if not item.is_dir() or not manifest.is_file():
            continue
        if _is_public_non_admin(context):
            access_path = item / "draft_access.json"
            try:
                access = json.loads(access_path.read_text(encoding="utf-8")) if access_path.is_file() else {}
            except Exception:
                access = {}
            if str(access.get("owner_id") or "") != owner_id:
                continue
            recorded_account = str(access.get("operating_account_id") or "")
            if recorded_account and operating_account_id and recorded_account != operating_account_id:
                continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except Exception:
            continue
        drafts.append(
            {
                "draft_id": item.name,
                "name": str(data.get("name") or item.name),
                "created_at": str(data.get("created_at") or ""),
                "duration": data.get("duration"),
                "subtitle_count": data.get("subtitle_count"),
                "video_segment_count": data.get("video_segment_count"),
            }
        )
        if len(drafts) >= 12:
            break
    effects = scan_sound_effects(project.music_library_dir)
    return {
        "project_id": project.project_id,
        "project_name": project.name,
        "categories": [
            {"name": name, "count": len(files), "kind": "video"}
            for name, files in sorted(categories.items())
        ],
        "image_categories": [
            {"name": name, "count": len(files), "kind": "image"}
            for name, files in sorted(_scan_project_images(project).items())
        ],
        "material_total": sum(len(files) for files in categories.values()),
        "sound_effects": {"total": effects.get("total", 0), "configured": bool(effects.get("root"))},
        "pexels": pexels_status(),
        "subtitle_presets": SHORTVIDEO_SUBTITLE_PRESETS,
        "drafts": drafts,
    }


@app.post("/api/shortvideo/subtitles/plan")
def shortvideo_subtitles_plan(request: Request, payload: dict) -> dict:
    _shortvideo_owner(request)
    text = _bounded_text(payload.get("text") or "", "文案", required=True)
    min_chars = _shortvideo_int(payload, "min_chars", 5, 2, 30)
    max_chars = _shortvideo_int(payload, "max_chars", 15, 4, 40)
    if min_chars >= max_chars:
        raise HTTPException(400, "单行最少字数必须小于最多字数。")
    emphasis_ratio = _shortvideo_int(payload, "emphasis_ratio", 30, 0, 80)
    plan = plan_subtitles(text, min_chars=min_chars, max_chars=max_chars, emphasis_ratio=emphasis_ratio)
    duration = max(0.0, float(payload.get("duration_seconds") or 0.0))
    if duration > 0:
        assign_timeline(plan, duration)
    font_size = _shortvideo_int(payload, "font_size", 68, 40, 120)
    return {
        "mode": "local",
        "plan": plan.to_dict(),
        "srt": to_srt(plan),
        "ass": to_ass(plan, font_size=font_size),
        "suggested_duration": round(sum(max(line.end - line.start, 0.35) for line in plan.lines), 2),
    }


@app.post("/api/shortvideo/subtitles/ai-plan")
def shortvideo_subtitles_ai_plan(request: Request, payload: dict) -> dict:
    _shortvideo_owner(request)
    text = _bounded_text(payload.get("text") or "", "文案", required=True)
    min_chars = _shortvideo_int(payload, "min_chars", 5, 2, 30)
    max_chars = _shortvideo_int(payload, "max_chars", 15, 4, 40)
    if min_chars >= max_chars:
        raise HTTPException(400, "单行最少字数必须小于最多字数。")
    style_hint = str(payload.get("style_hint") or "")
    attempts: list[dict] = []
    plan = None
    best_plan = None
    lines: list[str] = []
    feedback = ""
    for attempt in range(1, 3):
        try:
            lines = split_subtitles_with_api(
                text,
                min_chars=min_chars,
                max_chars=max_chars,
                style_hint=style_hint,
                feedback=feedback,
            )
        except Exception as exc:
            if attempt == 1:
                raise HTTPException(400, str(exc)) from exc
            break
        candidate = plan_from_lines(text, lines, min_chars=min_chars, max_chars=max_chars)
        attempts.append(
            {
                "attempt": attempt,
                "coverage": round(candidate.coverage, 4),
                "line_count": len(candidate.lines),
                "warnings": list(candidate.warnings),
            }
        )
        if best_plan is None or candidate.coverage >= best_plan.coverage:
            best_plan = candidate
        plan = best_plan
        if candidate.coverage >= 0.98:
            break
        feedback = (
            f"原文覆盖率只有 {candidate.coverage:.0%}。必须逐字保留原文，只能断句和删标点；"
            "不要改写、不要总结、不要替换同义词、不要调整顺序。"
        )
    if plan is None:
        raise HTTPException(400, "AI 分行失败，请检查模型配置或改用本地拆分。")
    duration = max(0.0, float(payload.get("duration_seconds") or 0.0))
    if duration > 0:
        assign_timeline(plan, duration)
    font_size = _shortvideo_int(payload, "font_size", 68, 40, 120)
    coverage_ok = plan.coverage >= 0.98
    return {
        "mode": "ai",
        "plan": plan.to_dict(),
        "srt": to_srt(plan),
        "ass": to_ass(plan, font_size=font_size),
        "coverage_ok": coverage_ok,
        "attempts": attempts,
        "auto_retried": len(attempts) > 1,
        "retry_hint": "" if coverage_ok else "AI 连续两次改写了原文，已保留覆盖率最高的一版；建议改用本地拆分或人工校对。",
    }


@app.get("/api/shortvideo/materials")
def shortvideo_materials(request: Request, account_id: str = "") -> dict:
    context = _current_context(request)
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    data = list_library_files(_scan_project_categories(project))
    if _is_public_non_admin(context):
        for item in data.get("categories", []):
            item["files"] = [f"素材 {index + 1}" for index in range(len(item.get("files") or []))]
    return data


@app.post("/api/shortvideo/materials/match")
def shortvideo_material_match(request: Request, payload: dict) -> dict:
    context = _current_context(request)
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    lines = _shortvideo_lines(payload)
    result = plan_material_matches(lines, _scan_project_categories(project))
    result["matches"] = _shortvideo_public_lines(result.get("matches", []), context)
    return result


@app.get("/api/shortvideo/effects")
def shortvideo_effects(request: Request, account_id: str = "") -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    data = scan_sound_effects(project.music_library_dir)
    return {"total": data.get("total", 0), "configured": bool(data.get("root")), "files": [item["name"] for item in data.get("files", [])[:40]]}


@app.post("/api/shortvideo/effects/match")
def shortvideo_effect_match(request: Request, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    lines = _shortvideo_lines(payload)
    library = scan_sound_effects(project.music_library_dir)
    times = payload.get("line_times") if isinstance(payload.get("line_times"), list) else []
    matches = match_effects(lines, library, duration=float(payload.get("duration") or 0.0), line_times=times)
    return {"total": len(matches), "matches": [item.to_dict() for item in matches], "library_total": library.get("total", 0)}


@app.post("/api/shortvideo/pexels/search")
def shortvideo_pexels_search(request: Request, payload: dict) -> dict:
    _shortvideo_owner(request)
    try:
        return search_videos(str(payload.get("query") or ""), per_page=_shortvideo_int(payload, "per_page", 12, 1, 30))
    except PexelsError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/shortvideo/pexels/download")
def shortvideo_pexels_download(request: Request, payload: dict) -> dict:
    require_admin_context(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    item = payload.get("item") if isinstance(payload.get("item"), dict) else payload
    try:
        saved = download_to_library(item, str(payload.get("category") or "Pexels素材"), project.video_library_dir)
    except PexelsError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"saved": saved, "categories": [{"name": name, "count": len(files)} for name, files in sorted(_scan_project_categories(project).items())]}


@app.get("/api/shortvideo/audio")
def shortvideo_audio_library(request: Request, account_id: str = "") -> dict:
    context = _current_context(request)
    _shortvideo_owner(request)
    project, operating_account_id = _shortvideo_project(request, account_id)
    items: list[dict] = []
    seen: set[str] = set()
    output_files = sorted(
        (path for path in project.output_dir.glob("*") if path.suffix.lower() in AUDIO_EXTS and path.is_file()),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for path in output_files[:40]:
        if path.name in seen:
            continue
        if _is_public_non_admin(context) and not _can_access_download_path(context, path, operating_account_id=operating_account_id, project=project):
            continue
        seen.add(path.name)
        items.append(
            {
                "name": path.name,
                "source": "output",
                "label": f"生成音频 · {path.name}",
                "download_url": f"/api/download/{path.name}" + (f"?account_id={account_id}" if account_id else ""),
                "updated_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime)),
            }
        )
    for path in sorted(project.music_library_dir.rglob("*")):
        if path.suffix.lower() not in AUDIO_EXTS or not path.is_file():
            continue
        if path.name in seen:
            continue
        seen.add(path.name)
        items.append(
            {
                "name": path.name,
                "source": "music",
                "label": f"音乐库 · {path.name}",
                "download_url": f"/api/music/file/{path.name}" + (f"?account_id={account_id}" if account_id else ""),
                "updated_at": "",
            }
        )
        if len(items) >= 80:
            break
    if _is_public_non_admin(context):
        for item in items:
            item["label"] = item["label"].split(" · ")[0]
    return {"items": items}


@app.post("/api/shortvideo/jianying/draft")
def shortvideo_jianying_draft(request: Request, payload: dict) -> dict:
    context = _current_context(request)
    _shortvideo_owner(request)
    project, operating_account_id = _shortvideo_project(request, str(payload.get("account_id") or ""))
    name = str(payload.get("name") or "").strip() or "云屿短视频草稿"
    name = "".join(ch for ch in name if ch not in '\\/:*?"<>|').strip()[:60] or "云屿短视频草稿"

    text = str(payload.get("text") or "").strip()
    explicit_lines = payload.get("lines")
    if explicit_lines is not None:
        lines = _shortvideo_lines(payload)
        plan = plan_from_lines(text or "".join(lines), lines, min_chars=4, max_chars=40)
    else:
        text = _bounded_text(text, "文案", required=True)
        plan = plan_subtitles(
            text,
            min_chars=_shortvideo_int(payload, "min_chars", 5, 2, 30),
            max_chars=_shortvideo_int(payload, "max_chars", 15, 4, 40),
        )
    audio_duration_value = max(0.0, float(payload.get("audio_duration") or 0.0))
    if audio_duration_value > 0:
        assign_timeline(plan, audio_duration_value)

    audio_path = _shortvideo_audio_candidate(project, payload)
    requested_audio = str(payload.get("audio_path") or payload.get("audio_name") or "").strip()
    if requested_audio and not audio_path:
        raise HTTPException(404, "找不到选择的音频文件。")
    if audio_path and audio_duration_value <= 0:
        audio_duration_value = audio_duration(audio_path)

    video_paths: list[Path] = []
    seen: set[Path] = set()
    categories = _scan_project_categories(project)
    selected_categories = payload.get("categories") if isinstance(payload.get("categories"), list) else []
    for category in selected_categories[:20]:
        for path in categories.get(str(category), [])[:20]:
            candidate = safe_file(Path(path), project.video_library_dir, VIDEO_EXTS)
            if candidate and candidate not in seen:
                seen.add(candidate)
                video_paths.append(candidate)
    if isinstance(payload.get("video_paths"), list):
        for item in payload.get("video_paths", [])[:80]:
            candidate = safe_file(Path(str(item)), project.video_library_dir, VIDEO_EXTS)
            if candidate and candidate not in seen:
                seen.add(candidate)
                video_paths.append(candidate)
    if not video_paths and bool(payload.get("auto_match", True)):
        categories = _scan_project_categories(project)
        for match in plan_material_matches([line.text for line in plan.lines], categories).get("matches", []):
            for path in match.get("files") or []:
                candidate = safe_file(Path(path), project.video_library_dir, VIDEO_EXTS)
                if candidate and candidate not in seen:
                    seen.add(candidate)
                    video_paths.append(candidate)
                    break
            if len(video_paths) >= 12:
                break

    effects = []
    if bool(payload.get("add_sound_effects", False)):
        library = scan_sound_effects(project.music_library_dir)
        matches = match_effects(
            [line.text for line in plan.lines],
            library,
            duration=audio_duration_value,
            line_times=[line.to_dict() for line in plan.lines],
        )
        effects = [item.to_dict() for item in matches]

    pip_clips = _shortvideo_overlay_clips(project, payload.get("pip_clips"), field="人物小窗", limit=3)
    packaging_clips = _shortvideo_overlay_clips(project, payload.get("packaging_clips"), field="包装层", limit=8)
    draft_id = uuid4().hex
    draft_dir = _shortvideo_drafts_root(project) / draft_id
    manifest = build_draft(
        name=name,
        subtitles=plan,
        audio_path=audio_path,
        audio_duration=audio_duration_value or max((line.end for line in plan.lines), default=0.0) or 15.0,
        video_paths=video_paths,
        output_dir=draft_dir,
        width=_shortvideo_int(payload, "width", 1080, 720, 2160),
        height=_shortvideo_int(payload, "height", 1920, 720, 3840),
        font_size=_shortvideo_int(payload, "font_size", 68, 40, 120),
        sound_effects=effects,
        theme=str(payload.get("theme") or "classic"),
        title_lines=[str(item).strip() for item in (payload.get("title_lines") or []) if str(item).strip()][:3],
        layout=str(payload.get("layout") or "full"),
        watermark_text=str(payload.get("watermark_text") or ""),
        background_music_path=_shortvideo_audio_candidate(project, {"audio_name": payload.get("background_music_name") or "", "audio_source": "music"}),
        background_music_volume=max(0.0, min(1.0, float(payload.get("background_music_volume") or 0.22))),
        pip_clips=pip_clips,
        packaging_clips=packaging_clips,
    )
    _stamp_draft_access(draft_dir, request, operating_account_id)
    download_url = f"/api/shortvideo/jianying/draft/{draft_id}/download"
    if operating_account_id:
        download_url += f"?account_id={operating_account_id}"
    return {
        "draft_id": draft_id,
        "manifest": manifest,
        "download_url": download_url,
        "install_note": "下载 ZIP 解压后运行 install_draft.ps1，脚本会把草稿安装到剪映草稿目录并修正素材路径。",
        "material_paths_visible": not _is_public_non_admin(context),
    }


@app.get("/api/shortvideo/jianying/drafts")
def shortvideo_jianying_drafts(request: Request, account_id: str = "") -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    return shortvideo_overview(request, account_id).get("drafts", [])


@app.get("/api/shortvideo/jianying/draft/{draft_id}/download")
def shortvideo_jianying_download(request: Request, draft_id: str, account_id: str = "") -> FileResponse:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    draft_dir = _shortvideo_draft_dir(project, draft_id)
    if not draft_dir or not (draft_dir / "draft_content.json").is_file():
        raise HTTPException(404, "草稿不存在或已清理。")
    _authorize_draft_access(request, draft_dir, account_id)
    zip_path = _shortvideo_drafts_root(project) / f"{draft_dir.name}.zip"
    if not zip_path.is_file():
        excludes = {"draft_access.json", "draft_plan.json", "draft_manifest.before-rematch.json"} if _is_public_non_admin(_current_context(request)) else None
        zip_draft(draft_dir, zip_path, exclude=excludes)
    filename = f"{draft_dir.name}.zip"
    manifest = draft_dir / "draft_manifest.json"
    if manifest.is_file():
        try:
            title = str(json.loads(manifest.read_text(encoding="utf-8")).get("name") or "").strip()
            if title:
                safe_title = "".join(ch for ch in title if ch not in '\\/:*?"<>|').strip()[:40]
                filename = f"{safe_title or draft_dir.name}.zip"
        except Exception:
            pass
    return FileResponse(str(zip_path), media_type="application/zip", filename=filename)


@app.post("/api/shortvideo/roughcut/transcribe")
async def shortvideo_roughcut_transcribe(
    request: Request,
    file: UploadFile = File(...),
    account_id: str = Form(""),
) -> dict:
    owner_id, _, _ = _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in VIDEO_EXTS | AUDIO_EXTS:
        raise HTTPException(400, "口播粗剪只支持视频或音频文件。")
    uploads = _shortvideo_uploads_root(project)
    target = uploads / _safe_upload_filename(file.filename or f"talking{suffix}", "talking", suffix)
    await _save_upload_file(file, target, VIDEO_EXTS | AUDIO_EXTS, "口播素材", max_upload_bytes("material"), uploads)

    def work(report) -> dict:
        report(15, "正在提取音频并识别语句")
        transcribed = transcribe_timeline(target)
        report(75, "正在生成粗剪时间轴")
        result = plan_rough_cut(
            transcribed.get("segments", []),
            duration=float(transcribed.get("duration") or 0.0),
            words=transcribed.get("words", []),
        )
        result["source_id"] = target.name
        result["source_name"] = target.name
        result["transcript_source"] = transcribed.get("source", "")
        result["message"] = transcribed.get("message", "")
        report(100, "识别完成")
        return result

    job = shortvideo_jobs.submit("roughcut_transcribe", f"口播识别 · {target.name}", work, owner=owner_id, account_id=str(project.project_id))
    return {"job": job, "source_id": target.name}


@app.post("/api/shortvideo/roughcut/plan")
def shortvideo_roughcut_plan(request: Request, payload: dict) -> dict:
    _shortvideo_owner(request)
    segments = payload.get("segments")
    if not isinstance(segments, list) or not segments:
        raise HTTPException(400, "缺少转录分段。")
    overrides_raw = payload.get("keep_overrides") if isinstance(payload.get("keep_overrides"), dict) else {}
    overrides: dict[int, bool] = {}
    for key, value in overrides_raw.items():
        try:
            overrides[int(key)] = bool(value)
        except (TypeError, ValueError):
            continue
    return plan_rough_cut(
        segments,
        duration=float(payload.get("duration") or 0.0),
        padding=float(payload.get("padding") or 0.08),
        max_gap=float(payload.get("max_gap") or 0.9),
        keep_overrides=overrides,
        words=payload.get("words") if isinstance(payload.get("words"), list) else [],
        delete_word_indices=payload.get("delete_word_indices") if isinstance(payload.get("delete_word_indices"), list) else [],
        keep_word_indices=payload.get("keep_word_indices") if isinstance(payload.get("keep_word_indices"), list) else [],
    )


@app.post("/api/shortvideo/roughcut/draft")
def shortvideo_roughcut_draft(request: Request, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, operating_account_id = _shortvideo_project(request, str(payload.get("account_id") or ""))
    source_id = str(payload.get("source_id") or "").strip()
    uploads = _shortvideo_uploads_root(project)
    source = safe_file(uploads / source_id, uploads, VIDEO_EXTS | AUDIO_EXTS)
    if not source:
        raise HTTPException(404, "找不到已上传的口播素材，请重新上传。")
    segments = payload.get("segments")
    if not isinstance(segments, list) or not segments:
        raise HTTPException(400, "缺少转录分段。")
    overrides_raw = payload.get("keep_overrides") if isinstance(payload.get("keep_overrides"), dict) else {}
    overrides: dict[int, bool] = {}
    for key, value in overrides_raw.items():
        try:
            overrides[int(key)] = bool(value)
        except (TypeError, ValueError):
            continue
    plan = plan_rough_cut(
        segments,
        duration=float(payload.get("duration") or 0.0),
        padding=float(payload.get("padding") or 0.08),
        max_gap=float(payload.get("max_gap") or 0.9),
        keep_overrides=overrides,
        words=payload.get("words") if isinstance(payload.get("words"), list) else [],
        delete_word_indices=payload.get("delete_word_indices") if isinstance(payload.get("delete_word_indices"), list) else [],
        keep_word_indices=payload.get("keep_word_indices") if isinstance(payload.get("keep_word_indices"), list) else [],
    )
    if not plan.get("keeps"):
        raise HTTPException(400, "所有片段都被删除了，请至少保留一句。")
    name = str(payload.get("name") or "").strip() or "云屿口播粗剪"
    name = "".join(ch for ch in name if ch not in '\\/:*?"<>|').strip()[:60] or "云屿口播粗剪"
    draft_id = uuid4().hex
    draft_dir = _shortvideo_drafts_root(project) / draft_id
    manifest = build_draft(
        name=name,
        subtitles=plan.get("subtitles", []),
        audio_path=None,
        audio_duration=float(plan.get("retained_seconds") or 0.0),
        video_paths=[],
        video_clips=clips_from_keeps(source, plan.get("keeps", [])),
        output_dir=draft_dir,
        font_size=_shortvideo_int(payload, "font_size", 68, 40, 120),
    )
    _stamp_draft_access(draft_dir, request, operating_account_id)
    download_url = f"/api/shortvideo/jianying/draft/{draft_id}/download"
    if operating_account_id:
        download_url += f"?account_id={operating_account_id}"
    return {"draft_id": draft_id, "plan": plan, "manifest": manifest, "download_url": download_url}


@app.get("/api/shortvideo/themes")
def shortvideo_themes(request: Request) -> dict:
    _shortvideo_owner(request)
    from .jianying import STYLE_THEMES

    return {"items": [{"key": key, "label": value["label"], "colors": {k: value[k] for k in ("01", "02", "03")}} for key, value in STYLE_THEMES.items()]}


@app.get("/api/shortvideo/jianying/draft/{draft_id}")
def shortvideo_jianying_detail(request: Request, draft_id: str, account_id: str = "") -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    draft_dir = _shortvideo_draft_dir(project, draft_id)
    if not draft_dir:
        raise HTTPException(404, "草稿不存在。")
    _authorize_draft_access(request, draft_dir, account_id)
    plan_path = draft_dir / "draft_plan.json"
    content_path = draft_dir / "draft_content.json"
    if not content_path.is_file():
        raise HTTPException(404, "草稿内容不存在。")
    plan = {}
    if plan_path.is_file():
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        except Exception:
            plan = {}
    manifest = {}
    if (draft_dir / "draft_manifest.json").is_file():
        try:
            manifest = json.loads((draft_dir / "draft_manifest.json").read_text(encoding="utf-8"))
        except Exception:
            manifest = {}
    if _is_public_non_admin(_current_context(request)) and isinstance(plan, dict):
        plan = dict(plan)
        plan.pop("audio_path", None)
        plan.pop("video_paths", None)
        plan.pop("video_clips", None)
    return {
        "draft_id": draft_id,
        "manifest": manifest,
        "plan": plan,
        "download_url": f"/api/shortvideo/jianying/draft/{draft_id}/download" + (f"?account_id={account_id}" if account_id else ""),
    }


@app.post("/api/shortvideo/jianying/draft/{draft_id}/subtitles")
def shortvideo_jianying_update_subtitles(request: Request, draft_id: str, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    draft_dir = _shortvideo_draft_dir(project, draft_id)
    if not draft_dir or not (draft_dir / "draft_content.json").is_file():
        raise HTTPException(404, "草稿不存在。")
    _authorize_draft_access(request, draft_dir, account_id)
    lines = _shortvideo_lines(payload)
    content_path = draft_dir / "draft_content.json"
    try:
        content = json.loads(content_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(500, "草稿内容损坏，无法编辑。") from exc
    materials = content.get("materials", {})
    texts = [item for item in materials.get("texts", []) if isinstance(item, dict)]
    text_track = next((track for track in content.get("tracks", []) if track.get("type") == "text" and len(track.get("segments", [])) == len(texts)), None)
    if len(lines) != len(texts) or not text_track:
        raise HTTPException(400, f"当前草稿有 {len(texts)} 行字幕，提交了 {len(lines)} 行。请在重新生成草稿时调整字幕数量。")
    for material, text_value in zip(texts, lines):
        try:
            inner = json.loads(material.get("content") or "{}")
        except Exception:
            inner = {}
        inner["text"] = text_value
        if isinstance(inner.get("styles"), list):
            for style in inner["styles"]:
                if isinstance(style, dict):
                    style["range"] = [0, len(text_value)]
        material["content"] = json.dumps(inner, ensure_ascii=False, separators=(",", ":"))
        material["translate_original_text"] = text_value
    content_path.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
    plan_path = draft_dir / "draft_plan.json"
    if plan_path.is_file():
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            plan["subtitles"] = [
                {**item, "text": text_value}
                for item, text_value in zip(plan.get("subtitles", []), lines)
            ]
            plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    zip_path = _shortvideo_drafts_root(project) / f"{draft_dir.name}.zip"
    zip_path.unlink(missing_ok=True)
    return {"ok": True, "draft_id": draft_id, "line_count": len(lines)}


@app.post("/api/shortvideo/jianying/draft/{draft_id}/rematch")
def shortvideo_jianying_rematch(request: Request, draft_id: str, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, operating_account_id = _shortvideo_project(request, str(payload.get("account_id") or ""))
    draft_dir = _shortvideo_draft_dir(project, draft_id)
    if not draft_dir or not (draft_dir / "draft_plan.json").is_file():
        raise HTTPException(404, "草稿不存在或缺少编辑计划。")
    _authorize_draft_access(request, draft_dir, account_id)
    try:
        plan = json.loads((draft_dir / "draft_plan.json").read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(500, "草稿编辑计划损坏。") from exc
    categories = _scan_project_categories(project)
    selected = payload.get("categories") if isinstance(payload.get("categories"), list) else []
    lines = [str(item.get("text") or "") for item in plan.get("subtitles", [])]
    video_paths: list[str] = []
    if selected:
        for category in selected[:20]:
            video_paths.extend(categories.get(str(category), [])[:12])
    else:
        for match in plan_material_matches(lines, categories).get("matches", []):
            for path in (match.get("files") or [])[:1]:
                video_paths.append(path)
    video_paths = video_paths[:24]
    backup = draft_dir / "draft_manifest.before-rematch.json"
    if (draft_dir / "draft_manifest.json").is_file() and not backup.exists():
        shutil.copy2(draft_dir / "draft_manifest.json", backup)
    build_draft(
        name=str(plan.get("name") or "云屿短视频草稿"),
        subtitles=plan.get("subtitles", []),
        audio_path=Path(plan.get("audio_path") or "") if plan.get("audio_path") else None,
        audio_duration=float(plan.get("duration") or 0.0),
        video_paths=[Path(path) for path in video_paths],
        output_dir=draft_dir,
        width=int(plan.get("width") or 1080),
        height=int(plan.get("height") or 1920),
        font_size=int(plan.get("font_size") or 68),
        theme=str(plan.get("theme") or "classic"),
        title_lines=plan.get("title_lines") or [],
    )
    zip_path = _shortvideo_drafts_root(project) / f"{draft_dir.name}.zip"
    zip_path.unlink(missing_ok=True)
    return {"ok": True, "draft_id": draft_id, "video_count": len(video_paths)}


@app.post("/api/shortvideo/news/draft")
def shortvideo_news_draft(request: Request, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, operating_account_id = _shortvideo_project(request, str(payload.get("account_id") or ""))
    title = str(payload.get("title") or "").strip()
    body = _bounded_text(payload.get("body") or "", "正文", required=True)
    if not title:
        raise HTTPException(400, "请填写新闻标题。")
    categories = _scan_project_images(project)
    selected = str(payload.get("category") or "").strip()
    images: list[Path] = []
    if selected:
        for path in categories.get(selected, [])[:24]:
            candidate = Path(path)
            if candidate.suffix.lower() in IMAGE_EXTS:
                images.append(candidate)
    if not images:
        raise HTTPException(400, "所选分类里没有图片素材。新闻视频需要 jpg/png/webp 图片。")
    duration_value = max(3.0, float(payload.get("duration") or 30.0))
    plan = plan_subtitles(
        body,
        min_chars=_shortvideo_int(payload, "min_chars", 5, 2, 30),
        max_chars=_shortvideo_int(payload, "max_chars", 15, 4, 40),
    )
    assign_timeline(plan, duration_value)
    job_id = uuid4().hex
    work_dir = _shortvideo_root(project) / "news" / job_id
    work_dir.mkdir(parents=True, exist_ok=True)

    def work(report) -> dict:
        report(10, "正在把图片处理成推镜画面")
        clips = prepare_news_clips(images, duration_value, work_dir / "clips")
        if not clips:
            raise RuntimeError("图片素材处理失败。")
        report(70, "正在生成剪映草稿")
        draft_id = uuid4().hex
        draft_dir = _shortvideo_drafts_root(project) / draft_id
        manifest = build_draft(
            name=str(payload.get("name") or f"新闻视频-{title[:20]}"),
            subtitles=plan,
            audio_path=None,
            audio_duration=duration_value,
            video_paths=[Path(item["path"]) for item in clips],
            video_clips=clips,
            output_dir=draft_dir,
            font_size=_shortvideo_int(payload, "font_size", 68, 40, 120),
            theme=str(payload.get("theme") or "classic"),
            title_lines=[title],
        )
        _stamp_draft_access(draft_dir, request, operating_account_id)
        report(100, "新闻视频草稿完成")
        return {
            "draft_id": draft_id,
            "manifest": manifest,
            "download_url": f"/api/shortvideo/jianying/draft/{draft_id}/download" + (f"?account_id={operating_account_id}" if operating_account_id else ""),
        }

    job = shortvideo_jobs.submit("news_draft", f"新闻视频 · {title[:30]}", work, owner=_agent_identity(request)[0], account_id=str(project.project_id))
    return {"job": job}


@app.post("/api/shortvideo/benchmark/analyze")
def shortvideo_benchmark_analyze(request: Request, payload: dict) -> dict:
    _shortvideo_owner(request)
    content = _bounded_text(payload.get("content") or "", "对标文案", required=True)
    from .llm import run_copy_agent

    try:
        result = run_copy_agent("competitor_breakdown", content, str(payload.get("extra_prompt") or ""))
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return result


@app.post("/api/shortvideo/cover/draft")
def shortvideo_cover_draft(request: Request, payload: dict) -> dict:
    """Create a standalone cover draft: one image + 1-3 headline lines."""
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    categories = _scan_project_images(project)
    category = str(payload.get("category") or "").strip()
    images = [
        Path(path)
        for path in categories.get(category, [])
        if Path(path).suffix.lower() in IMAGE_EXTS
    ]
    image_path = None
    raw = str(payload.get("image_path") or "").strip()
    if raw:
        image_path = safe_file(Path(raw), project.video_library_dir, IMAGE_EXTS)
    if not image_path and images:
        image_path = images[0]
    titles = [str(item).strip() for item in (payload.get("title_lines") or []) if str(item).strip()][:3]
    if not titles:
        titles = [str(payload.get("title") or "").strip()][:1]
    if not titles or not titles[0]:
        raise HTTPException(400, "请填写封面标题。")
    if not image_path:
        raise HTTPException(400, "请选择一张封面图片素材。")
    draft_id = uuid4().hex
    draft_dir = _shortvideo_drafts_root(project) / draft_id
    plan = plan_from_lines(str(payload.get("title") or "".join(titles)), titles, min_chars=1, max_chars=40)
    assign_timeline(plan, float(payload.get("duration") or 3.0))
    manifest = build_draft(
        name=str(payload.get("name") or f"封面-{titles[0][:20]}"),
        subtitles=[],
        audio_path=None,
        audio_duration=float(payload.get("duration") or 3.0),
        video_paths=[image_path],
        output_dir=draft_dir,
        width=_shortvideo_int(payload, "width", 1080, 720, 2160),
        height=_shortvideo_int(payload, "height", 1920, 720, 3840),
        theme=str(payload.get("theme") or "classic"),
        title_lines=titles,
        title_font_size=_shortvideo_int(payload, "title_font_size", 96, 60, 160),
    )
    _stamp_draft_access(draft_dir, request, operating_account_id)
    return {
        "draft_id": draft_id,
        "manifest": manifest,
        "download_url": f"/api/shortvideo/jianying/draft/{draft_id}/download",
    }


@app.post("/api/shortvideo/tts")
async def shortvideo_tts(request: Request, payload: dict) -> dict:
    """Generate voice audio for the selected operating account without blocking."""
    owner_id, context, _ = _shortvideo_owner(request)
    project, operating_account_id = _shortvideo_project(request, str(payload.get("account_id") or ""))
    script = _bounded_text(payload.get("text") or "", "配音文案", required=True)
    engine = str(payload.get("engine") or "windows").strip().lower()
    profile = str(payload.get("profile") or "").strip()
    mode = str(payload.get("clone_mode") or "voice").strip().lower()
    target = project.output_dir / f"yunyu_voice_{uuid4().hex[:10]}.wav"
    credit_account = _account_id(request)
    quote = quote_credits("audio", script, voice_engine=engine, voice_clone_mode=mode)
    charge = _spend_credits(credit_account, quote, context)

    def work(report) -> dict:
        try:
            report(10, "正在生成配音")
            synthesize(script, target, engine, profile, mode)
            if not target.is_file() or target.stat().st_size < 1024:
                raise RuntimeError("配音生成失败，没有得到有效音频。")
            _write_download_metadata(
                target,
                {
                    "kind": "audio",
                    "summary": script[:80],
                    "output": str(target),
                    "credit_account_id": credit_account,
                    "user": _public_context(context),
                    "user_id": str(context.get("sub") or ""),
                    "username": str(context.get("username") or ""),
                    "operating_account_id": operating_account_id,
                    "project_id": project.project_id,
                },
            )
            report(100, "配音完成")
            return {
                "name": target.name,
                "path": str(target),
                "download_url": f"/api/download/{target.name}" + (f"?account_id={operating_account_id}" if operating_account_id else ""),
                "engine": engine,
                "credits": credit_receipt(charge, quote),
            }
        except Exception as exc:
            _refund_credits(credit_account, charge, quote, exc, context)
            raise

    job = shortvideo_jobs.submit("tts", "短视频配音", work, owner=owner_id, account_id=str(project.project_id))
    return {"job": job, "credits": credit_receipt(charge, quote)}


@app.get("/api/shortvideo/jianying/draft/{draft_id}/bundle")
def shortvideo_jianying_bundle(request: Request, draft_id: str, account_id: str = "") -> FileResponse:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    draft_dir = _shortvideo_draft_dir(project, draft_id)
    if not draft_dir or not (draft_dir / "draft_content.json").is_file():
        raise HTTPException(404, "草稿不存在。")
    _authorize_draft_access(request, draft_dir, account_id)
    root = _shortvideo_drafts_root(project)
    bundle_dir = root / "bundles"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    bundle_path = bundle_dir / f"{draft_dir.name}-bundle.zip"
    import zipfile

    excludes = {"draft_access.json", "draft_plan.json", "draft_manifest.before-rematch.json"} if _is_public_non_admin(_current_context(request)) else set()
    with zipfile.ZipFile(bundle_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(draft_dir.rglob("*")):
            relative = path.relative_to(draft_dir).as_posix()
            if path.is_file() and relative not in excludes:
                archive.write(path, relative)
    return FileResponse(str(bundle_path), media_type="application/zip", filename=f"{draft_dir.name}-素材包.zip")


@app.get("/api/shortvideo/stats")
def shortvideo_stats(request: Request, account_id: str = "") -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    root = _shortvideo_root(project)
    draft_root = _shortvideo_drafts_root(project)
    drafts = [item for item in draft_root.iterdir() if item.is_dir()]
    total_bytes = sum(path.stat().st_size for item in drafts for path in item.rglob("*") if path.is_file())
    return {
        "drafts": len(drafts),
        "draft_bytes": total_bytes,
        "workspace": str(root),
        "material_total": sum(len(files) for files in _scan_project_categories(project).values()),
    }


@app.get("/api/shortvideo/jianying/draft/{draft_id}/segments")
def shortvideo_draft_segments(request: Request, draft_id: str, account_id: str = "") -> dict:
    context = _current_context(request)
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    draft_dir = _shortvideo_draft_dir(project, draft_id)
    if not draft_dir or not (draft_dir / "draft_content.json").is_file():
        raise HTTPException(404, "草稿不存在。")
    _authorize_draft_access(request, draft_dir, account_id)
    try:
        content = json.loads((draft_dir / "draft_content.json").read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(500, "草稿内容损坏。") from exc
    videos = {str(item.get("id")): item for item in content.get("materials", {}).get("videos", []) if isinstance(item, dict)}
    track = next((item for item in content.get("tracks", []) if item.get("type") == "video"), None)
    rows = []
    for segment in (track or {}).get("segments", []):
        material = videos.get(str(segment.get("material_id"))) or {}
        rows.append(
            {
                "segment_id": segment.get("id"),
                "material_id": segment.get("material_id"),
                "name": Path(str(material.get("path") or "")).name,
                "type": material.get("type"),
                "start": round(float((segment.get("target_timerange") or {}).get("start") or 0) / 1_000_000, 3),
                "duration": round(float((segment.get("target_timerange") or {}).get("duration") or 0) / 1_000_000, 3),
                "source_start": round(float((segment.get("source_timerange") or {}).get("start") or 0) / 1_000_000, 3),
            }
        )
    return {
        "draft_id": draft_id,
        "segments": rows,
        "server_paths_visible": not _is_public_non_admin(context),
        "categories": [{"name": name, "count": len(files)} for name, files in sorted(_scan_project_categories(project).items())],
    }


@app.post("/api/shortvideo/jianying/draft/{draft_id}/segments/{segment_id}/replace")
def shortvideo_draft_replace_segment(request: Request, draft_id: str, segment_id: str, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    draft_dir = _shortvideo_draft_dir(project, draft_id)
    if not draft_dir or not (draft_dir / "draft_content.json").is_file():
        raise HTTPException(404, "草稿不存在。")
    _authorize_draft_access(request, draft_dir, account_id)
    candidate = None
    raw_path = str(payload.get("video_path") or "").strip()
    if raw_path:
        candidate = safe_file(Path(raw_path), project.video_library_dir, VIDEO_EXTS)
    if not candidate:
        category = str(payload.get("category") or "").strip()
        for path in _scan_project_categories(project).get(category, []):
            candidate = safe_file(Path(path), project.video_library_dir, VIDEO_EXTS)
            if candidate:
                break
    if not candidate:
        raise HTTPException(400, "请选择素材库里的视频文件或分类。")
    content_path = draft_dir / "draft_content.json"
    try:
        content = json.loads(content_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(500, "草稿内容损坏。") from exc
    videos = content.setdefault("materials", {}).setdefault("videos", [])
    track = next((item for item in content.get("tracks", []) if item.get("type") == "video"), None)
    if not track:
        raise HTTPException(400, "草稿没有画面轨。")
    segment = next((item for item in track.get("segments", []) if item.get("id") == segment_id), None)
    if not segment:
        raise HTTPException(404, "片段不存在。")
    try:
        source_duration = float(video_duration(candidate) or 0.0)
    except Exception:
        source_duration = 0.0
    target = (segment.get("target_timerange") or {})
    span = max(float(target.get("duration") or 0) / 1_000_000, 0.3)
    material_dir = draft_dir / "materials"
    material_dir.mkdir(parents=True, exist_ok=True)
    target_name = f"replace_{uuid4().hex[:8]}{candidate.suffix.lower()}"
    shutil.copy2(candidate, material_dir / target_name)
    material = {
        "audio_fade": None,
        "category_id": "",
        "category_name": "local",
        "check_flag": 63487,
        "crop": {"upper_left_x": 0.0, "upper_left_y": 0.0, "upper_right_x": 1.0, "upper_right_y": 0.0, "lower_left_x": 0.0, "lower_left_y": 1.0, "lower_right_x": 1.0, "lower_right_y": 1.0},
        "crop_ratio": "free",
        "crop_scale": 1.0,
        "duration": int(max(source_duration, span) * 1_000_000),
        "height": 1920,
        "id": uuid4().hex,
        "local_material_id": "",
        "material_id": "",
        "material_name": candidate.name,
        "media_path": "",
        "path": f"materials/{target_name}",
        "type": "video",
        "width": 1080,
    }
    videos.append(material)
    segment["material_id"] = material["id"]
    segment["source_timerange"] = {"start": 0, "duration": int(span * 1_000_000)}
    content_path.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
    zip_path = _shortvideo_drafts_root(project) / f"{draft_dir.name}.zip"
    zip_path.unlink(missing_ok=True)
    return {"ok": True, "draft_id": draft_id, "segment_id": segment_id, "name": candidate.name}


@app.post("/api/shortvideo/benchmark/extract")
async def shortvideo_benchmark_extract(request: Request, file: UploadFile = File(...), account_id: str = Form("")) -> dict:
    owner_id, _, _ = _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in VIDEO_EXTS | AUDIO_EXTS:
        raise HTTPException(400, "对标提取支持视频或音频文件。")
    uploads = _shortvideo_uploads_root(project)
    target = uploads / _safe_upload_filename(file.filename or f"benchmark{suffix}", "benchmark", suffix)
    await _save_upload_file(file, target, VIDEO_EXTS | AUDIO_EXTS, "对标素材", max_upload_bytes("material"), uploads)

    def work(report) -> dict:
        report(20, "正在识别对标视频口播")
        transcribed = transcribe_timeline(target)
        report(80, "正在整理文案")
        text_value = "\n".join(item.get("text", "") for item in transcribed.get("segments", []) if item.get("text"))
        return {"text": text_value, "segments": transcribed.get("segments", []), "source": transcribed.get("source", ""), "message": transcribed.get("message", "")}

    job = shortvideo_jobs.submit("benchmark_extract", f"对标提取 · {target.name}", work, owner=owner_id, account_id=str(project.project_id))
    return {"job": job}


@app.post("/api/shortvideo/pipeline")
def shortvideo_pipeline(request: Request, payload: dict) -> dict:
    """One-click pipeline: TTS -> subtitle QA -> material match -> Jianying draft."""
    owner_id, context, _ = _shortvideo_owner(request)
    project, operating_account_id = _shortvideo_project(request, str(payload.get("account_id") or ""))
    text = _bounded_text(payload.get("text") or "", "口播文案", required=True)
    name = str(payload.get("name") or "").strip() or "云屿一键成片"
    name = "".join(ch for ch in name if ch not in '\\/:*?"<>|').strip()[:60] or "云屿一键成片"
    engine = str(payload.get("voice_engine") or "windows").strip().lower()
    profile = str(payload.get("voice_profile") or "").strip()
    clone_mode = str(payload.get("voice_clone_mode") or "voice").strip().lower()
    theme = str(payload.get("theme") or "classic")
    title_lines = [str(item).strip() for item in (payload.get("title_lines") or []) if str(item).strip()][:3]

    credit_account = _account_id(request)
    quote = quote_credits("audio", text, voice_engine=engine, voice_clone_mode=clone_mode)
    charge = _spend_credits(credit_account, quote, context)

    def worker(report) -> dict:
        audio_target = project.output_dir / f"yunyu_voice_{uuid4().hex[:10]}.wav"
        try:
            report(8, "正在生成配音")
            synthesize(text, audio_target, engine, profile, clone_mode)
            if not audio_target.is_file() or audio_target.stat().st_size < 1024:
                raise RuntimeError("配音生成失败，没有得到有效音频。")
            _write_download_metadata(
                audio_target,
                {
                    "kind": "audio",
                    "summary": text[:80],
                    "output": str(audio_target),
                    "credit_account_id": credit_account,
                    "user": _public_context(context),
                    "user_id": str(context.get("sub") or ""),
                    "username": str(context.get("username") or ""),
                    "operating_account_id": operating_account_id,
                    "project_id": project.project_id,
                },
            )
            total = max(audio_duration(audio_target), 1.0)
            report(35, "正在拆分字幕并质检")
            plan = plan_subtitles(
                text,
                min_chars=_shortvideo_int(payload, "min_chars", 5, 2, 30),
                max_chars=_shortvideo_int(payload, "max_chars", 15, 4, 40),
            )
            if plan.coverage < 0.98:
                raise RuntimeError(f"字幕覆盖率只有 {plan.coverage:.0%}，已停止生成。")
            assign_timeline(plan, total)
            report(55, "正在匹配素材")
            categories = _scan_project_categories(project)
            selected = payload.get("categories") if isinstance(payload.get("categories"), list) else []
            video_paths: list[Path] = []
            seen: set[Path] = set()
            if selected:
                for category in selected[:20]:
                    for path in categories.get(str(category), [])[:12]:
                        candidate = safe_file(Path(path), project.video_library_dir, VIDEO_EXTS)
                        if candidate and candidate not in seen:
                            seen.add(candidate)
                            video_paths.append(candidate)
            if not video_paths and bool(payload.get("auto_match", True)):
                for match in plan_material_matches([line.text for line in plan.lines], categories).get("matches", []):
                    for path in match.get("files") or []:
                        candidate = safe_file(Path(path), project.video_library_dir, VIDEO_EXTS)
                        if candidate and candidate not in seen:
                            seen.add(candidate)
                            video_paths.append(candidate)
                            break
                    if len(video_paths) >= 12:
                        break
            effects = []
            if bool(payload.get("add_sound_effects", False)):
                matches = match_effects(
                    [line.text for line in plan.lines],
                    scan_sound_effects(project.music_library_dir),
                    duration=total,
                    line_times=[line.to_dict() for line in plan.lines],
                )
                effects = [item.to_dict() for item in matches]
            report(78, "正在写入剪映草稿")
            draft_id = uuid4().hex
            draft_dir = _shortvideo_drafts_root(project) / draft_id
            manifest = build_draft(
                name=name,
                subtitles=plan,
                audio_path=audio_target,
                audio_duration=total,
                video_paths=video_paths,
                output_dir=draft_dir,
                font_size=_shortvideo_int(payload, "font_size", 68, 40, 120),
                theme=theme,
                title_lines=title_lines,
                sound_effects=effects,
            )
            _stamp_draft_access(draft_dir, request, operating_account_id)
            report(100, "一键成片草稿完成")
            return {
                "draft_id": draft_id,
                "manifest": manifest,
                "audio": audio_target.name,
                "subtitle_count": len(plan.lines),
                "download_url": f"/api/shortvideo/jianying/draft/{draft_id}/download" + (f"?account_id={operating_account_id}" if operating_account_id else ""),
                "credits": credit_receipt(charge, quote),
            }
        except Exception as exc:
            _refund_credits(credit_account, charge, quote, exc, context)
            raise

    job = shortvideo_jobs.submit("pipeline", f"一键成片 · {name}", worker, owner=owner_id, account_id=str(project.project_id))
    return {"job": job, "credits": credit_receipt(charge, quote)}




# ---------------------------------------------------------------------------
# Visual tags, review projects, versions, subtitle alignment and batch drafts
# ---------------------------------------------------------------------------

@app.post("/api/shortvideo/review/{draft_id}/apply")
def shortvideo_review_apply(request: Request, draft_id: str, payload: dict) -> dict:
    """Rebuild the Jianying draft from the saved review plan."""
    _shortvideo_owner(request)
    project, operating_account_id = _shortvideo_project(request, str(payload.get("account_id") or ""))
    draft_dir = _shortvideo_draft_dir(project, draft_id)
    if not draft_dir:
        raise HTTPException(404, "草稿不存在。")
    _authorize_draft_access(request, draft_dir, str(payload.get("account_id") or ""))
    plan_path = draft_dir / "draft_plan.json"
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(500, "草稿计划损坏。") from exc
    _review_store(project).snapshot(draft_id, "重建前备份")
    video_clips = plan.get("video_clips") if isinstance(plan.get("video_clips"), list) else []
    audio_path = plan.get("audio_path") or ""
    music_path = plan.get("background_music_path") or ""
    manifest = build_draft(
        name=str(plan.get("name") or "云屿短视频草稿"),
        subtitles=plan.get("subtitles", []),
        audio_path=Path(audio_path) if audio_path else None,
        audio_duration=float(plan.get("duration") or 0.0),
        video_paths=[Path(item.get("path")) for item in video_clips if item.get("path")],
        video_clips=video_clips,
        output_dir=draft_dir,
        width=int(plan.get("width") or 1080),
        height=int(plan.get("height") or 1920),
        font_size=int(plan.get("font_size") or 68),
        theme=str(plan.get("theme") or "classic"),
        layout=str(plan.get("layout") or "full"),
        title_lines=plan.get("title_lines") or [],
        watermark_text=str(plan.get("watermark_text") or ""),
        pip_clips=_shortvideo_overlay_clips(project, plan.get("pip_clips"), field="人物小窗", limit=3),
        packaging_clips=_shortvideo_overlay_clips(project, plan.get("packaging_clips"), field="包装层", limit=8),
        background_music_path=Path(music_path) if music_path else None,
    )
    _stamp_draft_access(draft_dir, request, operating_account_id)
    zip_path = _shortvideo_drafts_root(project) / f"{draft_dir.name}.zip"
    zip_path.unlink(missing_ok=True)
    return {"ok": True, "draft_id": draft_id, "manifest": manifest, "download_url": f"/api/shortvideo/jianying/draft/{draft_id}/download"}


@app.post("/api/shortvideo/review/{draft_id}/pip")
def shortvideo_review_pip(request: Request, draft_id: str, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    draft_dir = _shortvideo_draft_dir(project, draft_id)
    if not draft_dir or not (draft_dir / "draft_plan.json").is_file():
        raise HTTPException(404, "草稿不存在。")
    _authorize_draft_access(request, draft_dir, str(payload.get("account_id") or ""))
    candidate = _shortvideo_overlay_candidate(project, payload.get("asset_id") or payload.get("path") or payload.get("name"))
    if not candidate:
        raise HTTPException(400, "小窗素材必须位于当前项目素材库。")
    try:
        plan = json.loads((draft_dir / "draft_plan.json").read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(500, "草稿计划损坏。") from exc
    existing = plan.get("pip_clips") if isinstance(plan.get("pip_clips"), list) else []
    row = dict(payload)
    row["asset_id"] = str(payload.get("asset_id") or "")
    row["path"] = str(candidate)
    row["duration"] = max(0.3, min(float(payload.get("duration") or 3.0), float(plan.get("duration") or 3.0)))
    row["x"] = float(payload.get("x")) if payload.get("x") is not None else 0.34
    row["y"] = float(payload.get("y")) if payload.get("y") is not None else -0.34
    row["scale"] = max(0.12, min(0.8, float(payload.get("scale") or 0.34)))
    plan["pip_clips"] = _shortvideo_overlay_clips(project, [*existing, row], field="人物小窗", limit=3)
    (draft_dir / "draft_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "pip_clips": plan["pip_clips"]}


@app.post("/api/shortvideo/review/{draft_id}/packaging")
def shortvideo_review_packaging(request: Request, draft_id: str, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    draft_dir = _shortvideo_draft_dir(project, draft_id)
    if not draft_dir or not (draft_dir / "draft_plan.json").is_file():
        raise HTTPException(404, "草稿不存在。")
    _authorize_draft_access(request, draft_dir, str(payload.get("account_id") or ""))
    candidate = _shortvideo_overlay_candidate(project, payload.get("asset_id") or payload.get("path") or payload.get("name"))
    if not candidate:
        raise HTTPException(400, "包装层素材必须位于当前项目素材库。")
    try:
        plan = json.loads((draft_dir / "draft_plan.json").read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(500, "草稿计划损坏。") from exc
    row = {
        "asset_id": str(payload.get("asset_id") or ""),
        "path": str(candidate),
        "start": max(0.0, float(payload.get("start") or 0.0)),
        "duration": max(0.3, min(float(payload.get("duration") or float(plan.get("duration") or 3.0)), float(plan.get("duration") or 3.0))),
        "x": float(payload.get("x") if payload.get("x") is not None else 0.0),
        "y": float(payload.get("y") if payload.get("y") is not None else 0.0),
        "scale": max(0.08, min(3.0, float(payload.get("scale") or 1.0))),
        "alpha": max(0.0, min(1.0, float(payload.get("alpha") if payload.get("alpha") is not None else 1.0))),
        "source_start": max(0.0, float(payload.get("source_start") or 0.0)),
    }
    clips = _shortvideo_overlay_clips(project, [*(plan.get("packaging_clips") or []), row], field="包装层", limit=8)
    plan["packaging_clips"] = clips
    (draft_dir / "draft_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "packaging_clips": clips}


@app.get("/api/shortvideo/visual-tags")
def shortvideo_visual_tags(request: Request, account_id: str = "") -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    context = _current_context(request)
    data = scan_visual_tags(project.video_library_dir, temp_dir=_shortvideo_root(project) / "frames")
    return {
        "categories": data.get("categories", []),
        "total": data.get("total", 0),
        "assets": _shortvideo_public_visual_rows(data.get("assets", [])[:400], context),
    }


@app.post("/api/shortvideo/visual-tags/rebuild")
def shortvideo_visual_tags_rebuild(request: Request, payload: dict) -> dict:
    require_admin_context(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    return rebuild_visual_index(project.video_library_dir, temp_dir=_shortvideo_root(project) / "frames")


@app.post("/api/shortvideo/materials/tag-match")
def shortvideo_tag_match(request: Request, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    lines = _shortvideo_lines(payload)
    data = scan_visual_tags(project.video_library_dir, temp_dir=_shortvideo_root(project) / "frames")
    assets = data.get("assets", [])
    matches=[]
    for line in lines:
        ranked=rank_assets_by_tags(line, assets)[:3]
        matches.append({
            "line": line,
            "tags": suggest_tags_for_text(line),
            "asset_ids": [item["asset"].get("asset_id","") for item in ranked],
            "files": [item["asset"].get("path","") for item in ranked] if not _is_public_non_admin(_current_context(request)) else [],
            "names": [item["asset"].get("name","") for item in ranked],
            "scores": [item["score"] for item in ranked],
        })
    return {"matches": matches, "total_assets": len(assets)}


@app.get("/api/shortvideo/review/{draft_id}")
def shortvideo_review_get(request: Request, draft_id: str, account_id: str = "") -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    draft_dir=_shortvideo_draft_dir(project,draft_id)
    if not draft_dir:
        raise HTTPException(404,"草稿不存在。")
    _authorize_draft_access(request,draft_dir,account_id)
    return _review_store(project).get_project(draft_id)


@app.post("/api/shortvideo/review/{draft_id}")
def shortvideo_review_save(request: Request, draft_id: str, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    draft_dir=_shortvideo_draft_dir(project,draft_id)
    if not draft_dir:
        raise HTTPException(404,"草稿不存在。")
    _authorize_draft_access(request,draft_dir,str(payload.get("account_id") or ""))
    try:
        return _review_store(project).save_project(draft_id,payload,label=str(payload.get("snapshot_label") or ""))
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc


@app.post("/api/shortvideo/review/{draft_id}/snapshot")
def shortvideo_review_snapshot(request: Request, draft_id: str, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    draft_dir=_shortvideo_draft_dir(project,draft_id)
    if not draft_dir:
        raise HTTPException(404,"草稿不存在。")
    _authorize_draft_access(request,draft_dir,str(payload.get("account_id") or ""))
    try:
        return _review_store(project).snapshot(draft_id,str(payload.get("label") or "手动保存"))
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc


@app.post("/api/shortvideo/review/{draft_id}/restore")
def shortvideo_review_restore(request: Request, draft_id: str, payload: dict) -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, str(payload.get("account_id") or ""))
    draft_dir=_shortvideo_draft_dir(project,draft_id)
    if not draft_dir:
        raise HTTPException(404,"草稿不存在。")
    _authorize_draft_access(request,draft_dir,str(payload.get("account_id") or ""))
    try:
        version=int(payload.get("version") or 0)
        return _review_store(project).restore(draft_id,version)
    except (ValueError,TypeError) as exc:
        raise HTTPException(400,str(exc)) from exc


@app.get("/api/shortvideo/review/{draft_id}/diff")
def shortvideo_review_diff(request: Request, draft_id: str, left: int = 1, right: int = 2, account_id: str = "") -> dict:
    _shortvideo_owner(request)
    project, _ = _shortvideo_project(request, account_id)
    draft_dir=_shortvideo_draft_dir(project,draft_id)
    if not draft_dir:
        raise HTTPException(404,"草稿不存在。")
    _authorize_draft_access(request,draft_dir,account_id)
    try:
        return _review_store(project).diff(draft_id,left,right)
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc


@app.post("/api/shortvideo/subtitles/align")
def shortvideo_align(request: Request, payload: dict) -> dict:
    """Align manual subtitle lines to a known audio duration or an SRT."""
    lines=payload.get("lines")
    if not isinstance(lines,list) or not lines:
        raise HTTPException(400,"缺少字幕行。")
    rows=[]
    for index,item in enumerate(lines[:800]):
        if isinstance(item,dict):
            rows.append({"text":str(item.get("text") or ""),"start":float(item.get("start") or 0.0),"end":float(item.get("end") or 0.0)})
        else:
            rows.append({"text":str(item),"start":0.0,"end":0.0})
    duration=max(0.5,float(payload.get("duration") or 0.0))
    if any(row["end"]>row["start"] for row in rows):
        return {"mode":"manual","lines":rows,"warnings":[]}
    weights=[max(len("".join(str(row["text"]).split())),1) for row in rows]
    total=sum(weights)
    cursor=0.0
    for row,weight in zip(rows,weights):
        span=duration*weight/total
        row["start"]=round(cursor,3); row["end"]=round(cursor+span,3); cursor+=span
    return {"mode":"estimated","lines":rows,"duration":duration,"warnings":["没有提供逐行时间码，已按字数估算，建议人工微调。"]}


@app.post("/api/shortvideo/subtitles/bilingual")
def shortvideo_bilingual(request: Request, payload: dict) -> dict:
    lines=payload.get("lines") if isinstance(payload.get("lines"),list) else []
    translations=payload.get("translations") if isinstance(payload.get("translations"),list) else []
    if not lines:
        raise HTTPException(400,"缺少字幕行。")
    merged=_shortvideo_bilingual_plan(lines,translations)
    srt_lines=[]
    for index,row in enumerate(merged,start=1):
        text=str(row.get("text") or "").strip()
        translation=str(row.get("translation") or "").strip()
        body=text+(("\n"+translation) if translation else "")
        srt_lines.append(f"{index}\n{_format_srt_time(float(row.get('start') or 0))} --> {_format_srt_time(float(row.get('end') or 0))}\n{body}\n")
    return {"lines":merged,"srt":"\n".join(srt_lines)}


@app.post("/api/shortvideo/batch/drafts")
def shortvideo_batch_drafts(request: Request, payload: dict) -> dict:
    """Create one draft per script in a batch without making N HTTP calls."""
    owner_id,context,_=_shortvideo_owner(request)
    project,operating_account_id=_shortvideo_project(request,str(payload.get("account_id") or ""))
    scripts=payload.get("scripts") if isinstance(payload.get("scripts"),list) else []
    scripts=[str(item).strip() for item in scripts if str(item).strip()][:20]
    if not scripts:
        raise HTTPException(400,"批量文案不能为空。")
    base_name=str(payload.get("name") or "云屿批量视频").strip()[:40] or "云屿批量视频"
    results=[]
    for index,script in enumerate(scripts):
        try:
            text=_bounded_text(script,"批量文案",max_chars=8000,max_bytes=32*1024,required=True)
            plan=plan_subtitles(text,min_chars=_shortvideo_int(payload,"min_chars",5,2,30),max_chars=_shortvideo_int(payload,"max_chars",15,4,40))
            duration=max(3.0,float(payload.get("duration") or 20.0))
            assign_timeline(plan,duration)
            categories=_scan_project_categories(project)
            selected=payload.get("categories") if isinstance(payload.get("categories"),list) else []
            video_paths=[]
            seen=set()
            if selected:
                for category in selected[:20]:
                    for path in categories.get(str(category),[])[:12]:
                        candidate=safe_file(Path(path),project.video_library_dir,VIDEO_EXTS)
                        if candidate and candidate not in seen:
                            seen.add(candidate);video_paths.append(candidate)
            if not video_paths and _shortvideo_bool(payload,"auto_match",True):
                for match in plan_material_matches([line.text for line in plan.lines],categories).get("matches",[]):
                    for path in match.get("files") or []:
                        candidate=safe_file(Path(path),project.video_library_dir,VIDEO_EXTS)
                        if candidate and candidate not in seen:
                            seen.add(candidate);video_paths.append(candidate);break
                    if len(video_paths)>=12:break
            draft_id=uuid4().hex
            draft_dir=_shortvideo_drafts_root(project)/draft_id
            manifest=build_draft(
                name=f"{base_name}-{index+1:02d}",
                subtitles=plan,
                audio_path=_shortvideo_audio_candidate(project,payload),
                audio_duration=duration,
                video_paths=video_paths,
                output_dir=draft_dir,
                font_size=_shortvideo_int(payload,"font_size",68,40,120),
                theme=str(payload.get("theme") or "classic"),
                layout=str(payload.get("layout") or "full"),
                title_lines=[str(item).strip() for item in (payload.get("title_lines") or []) if str(item).strip()][:3],
                watermark_text=str(payload.get("watermark_text") or ""),
            )
            _stamp_draft_access(draft_dir,request,operating_account_id)
            results.append({"index":index+1,"ok":True,"draft_id":draft_id,"name":manifest.get("name"),"download_url":f"/api/shortvideo/jianying/draft/{draft_id}/download"+(f"?account_id={operating_account_id}" if operating_account_id else "")})
        except Exception as exc:
            results.append({"index":index+1,"ok":False,"error":str(exc)[:300]})
    return {"total":len(scripts),"completed":sum(1 for r in results if r["ok"]),"results":results}


def _format_srt_time(seconds: float) -> str:
    milliseconds=max(0,int(round(float(seconds)*1000)))
    hours,remainder=divmod(milliseconds,3_600_000)
    minutes,remainder=divmod(remainder,60_000)
    secs,millis=divmod(remainder,1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


@app.get("/api/shortvideo/jobs/{job_id}")
def shortvideo_job(request: Request, job_id: str, account_id: str = "") -> dict:
    owner_id, _, _ = _shortvideo_owner(request)
    job = shortvideo_jobs.get(job_id, owner=owner_id, account_id=account_id)
    if not job:
        raise HTTPException(404, "任务不存在或已过期。")
    return job


@app.get("/api/shortvideo/jobs/{job_id}/events")
def shortvideo_job_events(
    request: Request,
    job_id: str,
    after: int = Query(0, ge=0, le=MAX_SSE_CURSOR),
    account_id: str = "",
) -> StreamingResponse:
    owner_id, _, _ = _shortvideo_owner(request)
    cursor = _sse_cursor(after, request.headers.get("last-event-id", ""))
    job = shortvideo_jobs.get(job_id, owner=owner_id, account_id=account_id)
    if not job:
        raise HTTPException(404, "任务不存在或已过期。")
    return StreamingResponse(
        shortvideo_jobs.stream(job_id, owner=owner_id, account_id=account_id, after=cursor),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/shortvideo/jobs")
def shortvideo_job_list(request: Request, account_id: str = "") -> dict:
    owner_id, _, _ = _shortvideo_owner(request)
    return {"items": shortvideo_jobs.list(limit=20, owner=owner_id, account_id=account_id)}


@app.get("/api/categories")
def categories(request: Request, account_id: str = "") -> dict:
    context = _current_context(request)
    project, _ = _project_for_account_request(request, account_id)
    categories_now = _scan_project_categories(project)
    return {
        "root": "" if _is_public_non_admin(context) else str(project.video_library_dir),
        "project_id": project.project_id,
        "project_name": project.name,
        "server_paths_visible": not _is_public_non_admin(context),
        "categories": _sanitize_categories_for_response(categories_now, context),
    }


@app.get("/api/music")
def music_library(request: Request, account_id: str = "") -> dict:
    project, _ = _project_for_account_request(request, account_id)
    return _sanitize_music_library_for_response(_scan_project_music(project), _current_context(request))


@app.get("/api/music/file/{filename}")
def music_file(request: Request, filename: str, account_id: str = "") -> FileResponse:
    _current_context(request)
    safe_name = Path(filename).name
    if safe_name != filename:
        raise HTTPException(400, "文件名不合法。")
    project, _ = _project_for_account_request(request, account_id)
    files = _scan_project_music(project).get("files", [])
    match = next((Path(str(item.get("path") or "")) for item in files if item.get("name") == safe_name), None)
    path = safe_file(match or (project.music_library_dir / safe_name), project.music_library_dir, AUDIO_EXTS)
    if not path:
        raise HTTPException(404, "音乐文件不存在。")
    return FileResponse(str(path), filename=safe_name)


@app.post("/api/materials/open")
def open_material_library(request: Request) -> dict:
    _ensure_desktop_feature_allowed(request)
    project = ensure_project_dirs()
    _open_folder(project.video_library_dir)
    return {"opened": str(project.video_library_dir)}


@app.post("/api/music/open")
def open_music_library(request: Request) -> dict:
    _ensure_desktop_feature_allowed(request)
    project = ensure_project_dirs()
    _open_folder(project.music_library_dir)
    return {"opened": str(project.music_library_dir)}


@app.post("/api/finished/open")
def open_finished_video_library(request: Request) -> dict:
    _ensure_desktop_feature_allowed(request)
    project = ensure_project_dirs()
    _open_folder(project.finished_video_dir)
    return {"opened": str(project.finished_video_dir)}


@app.get("/api/history")
def history(request: Request, limit: int = 50, account_id: str = "") -> dict:
    context = _current_context(request)
    project, operating_account_id = _project_for_account_request(request, account_id, require_ready=True)
    records: list[dict] = []
    for path in sorted(project.output_dir.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not _can_view_history_record(context, data, operating_account_id):
            continue
        output = Path(str(data.get("output", "")))
        if not output.exists() or output.suffix.lower() != ".mp4":
            continue
        render_options = data.get("render_options") if isinstance(data.get("render_options"), dict) else {}
        background_music = data.get("background_music") if isinstance(data.get("background_music"), dict) else {}
        music_path = str(data.get("music") or "")
        music_mix_status = str(background_music.get("mix_status") or data.get("music_mix_status") or "unknown")
        record = {
            "summary": data.get("summary") or output.stem,
            "created_at": data.get("created_at") or "",
            "output": str(output),
            "output_file": output.name,
            "download_url": f"/api/download/{output.name}"
            + (f"?account_id={operating_account_id}" if operating_account_id else ""),
            "metadata": str(path),
            "duration": data.get("duration"),
            "timeline_source": data.get("timeline_source"),
            "category_source": data.get("category_source"),
            "music": music_path,
            "music_file": str(background_music.get("file") or (Path(music_path).name if music_path else render_options.get("music_file") or "")),
            "music_enabled": bool(background_music.get("enabled", render_options.get("music_enabled", False))),
            "music_volume": background_music.get("volume", render_options.get("music_volume")),
            "music_mix_status": music_mix_status,
            "user": data.get("user") if isinstance(data.get("user"), dict) else {},
            "credit_account_id": data.get("credit_account_id") or "",
            "background_music": background_music or {
                "enabled": bool(render_options.get("music_enabled", False)),
                "path": music_path,
                "file": Path(music_path).name if music_path else str(render_options.get("music_file") or ""),
                "volume": render_options.get("music_volume"),
                "auto_audio_mix": render_options.get("auto_audio_mix"),
                "mix_status": music_mix_status,
                "reason": "legacy metadata did not record background music status",
            },
            "segments": data.get("segments", []),
        }
        records.append(_sanitize_history_record_for_response(record, context))
        if len(records) >= max(1, min(limit, 200)):
            break
    return {"records": records}


def _publishing_identity(request: Request, selected_account_id: str = "") -> tuple[dict, bool, dict, str, str]:
    owner_id, context, is_admin, account = _account_identity(request, selected_account_id)
    if is_admin:
        publishing_role = "admin"
    elif str(account.get("owner_id") or "") == owner_id:
        publishing_role = "operator"
    else:
        publishing_role = str(account.get("member_role") or "viewer").strip().lower()
        if publishing_role not in {"operator", "editor", "viewer"}:
            publishing_role = "viewer"
    context = {**context, "publishing_role": publishing_role}
    project_id = _account_project(account)
    default_account = agent_store.default_account(owner_id, is_admin=is_admin, project_id=project_id)
    legacy_account_id = str((default_account or account).get("id") or "")
    return context, is_admin, account, project_id, legacy_account_id


def _publishing_data(request: Request, selected_account_id: str = "", *, include_archived: bool = False) -> tuple[dict, dict, bool, object]:
    context, is_admin, account, project_id, legacy_account_id = _publishing_identity(request, selected_account_id)
    project = ensure_project_dirs(project_id)
    data = list_publishing(
        project_id,
        context,
        is_admin,
        include_archived=include_archived,
        operating_account_id=str(account["id"]),
        legacy_operating_account_id=legacy_account_id,
    )
    data["video_options"] = _publishing_video_options(context, project, str(account["id"]))
    data["publishing_role"] = str(context.get("publishing_role") or "")
    return data, account, is_admin, project


@app.get("/api/publishing")
def publishing(request: Request, account_id: str = "") -> dict:
    data, _, _, _ = _publishing_data(request, account_id)
    return data


@app.get("/api/publishing/archived")
def publishing_archived(request: Request, account_id: str = "") -> dict:
    data, _, _, _ = _publishing_data(request, account_id, include_archived=True)
    data["accounts"] = [item for item in data["accounts"] if bool(item.get("archived"))]
    data["posts"] = [item for item in data["posts"] if bool(item.get("archived"))]
    return data


@app.post("/api/publishing/accounts")
def publishing_account_save(request: Request, payload: dict) -> dict:
    context, is_admin, account, project_id, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    payload = {**payload, "operating_account_id": str(account["id"]), "project_id": project_id}
    try:
        saved = save_account(payload, context, is_admin, str(account["id"]))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    data, _, _, _ = _publishing_data(request, str(account["id"]))
    data["account"] = saved
    return data


@app.post("/api/publishing/accounts/delete")
def publishing_account_delete(request: Request, payload: dict) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    if str(payload.get("confirm_text") or "").strip() != "永久删除":
        raise HTTPException(400, "请输入“永久删除”完成第二次确认。")
    try:
        result = delete_account(str(payload.get("id") or ""), context, is_admin, str(account["id"]))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    data, _, _, _ = _publishing_data(request, str(account["id"]))
    data["result"] = result
    return data


@app.post("/api/publishing/accounts/clone")
def publishing_account_clone(request: Request, payload: dict) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    try:
        saved = clone_account(str(payload.get("id") or ""), context, is_admin, str(account["id"]))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    data, _, _, _ = _publishing_data(request, str(account["id"]))
    data["account"] = saved
    return data


@app.post("/api/publishing/accounts/archive")
def publishing_account_archive(request: Request, payload: dict) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    try:
        saved = archive_account(str(payload.get("id") or ""), bool(payload.get("archived", True)), context, is_admin, str(account["id"]))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    data, _, _, _ = _publishing_data(request, str(account["id"]))
    data["account"] = saved
    return data


@app.post("/api/publishing/posts")
def publishing_post_save(request: Request, payload: dict) -> dict:
    context, is_admin, account, project_id, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    payload = {**payload, "operating_account_id": str(account["id"])}
    try:
        saved = save_post(payload, project_id, context, is_admin, str(account["id"]))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    data, _, _, _ = _publishing_data(request, str(account["id"]))
    data["post"] = saved
    return data


@app.post("/api/publishing/posts/clone")
def publishing_post_clone(request: Request, payload: dict) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    try:
        saved = clone_post(str(payload.get("id") or ""), context, is_admin, str(account["id"]))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    data, _, _, _ = _publishing_data(request, str(account["id"]))
    data["post"] = saved
    return data


@app.post("/api/publishing/posts/archive")
def publishing_post_archive(request: Request, payload: dict) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    try:
        saved = archive_post(str(payload.get("id") or ""), bool(payload.get("archived", True)), context, is_admin, str(account["id"]))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    data, _, _, _ = _publishing_data(request, str(account["id"]))
    data["post"] = saved
    return data


@app.post("/api/publishing/posts/status")
def publishing_post_status(request: Request, payload: dict) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    try:
        saved = update_post_status(
            str(payload.get("id") or ""),
            str(payload.get("status") or ""),
            str(payload.get("publish_url") or ""),
            str(payload.get("notes") or ""),
            context,
            is_admin,
            str(account["id"]),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    data, _, _, _ = _publishing_data(request, str(account["id"]))
    data["post"] = saved
    return data


@app.get("/api/publishing/platforms/capabilities")
def publishing_platform_capabilities(request: Request, account_id: str = "") -> dict:
    _publishing_identity(request, account_id)
    return list_publishing_capabilities()


@app.get("/api/publishing/accounts")
def publishing_accounts(request: Request, account_id: str = "", include_archived: bool = False) -> dict:
    data, _, _, _ = _publishing_data(request, account_id, include_archived=include_archived)
    return {"accounts": data["accounts"], "platforms": data["platforms"], "publishing_role": data["publishing_role"]}


@app.post("/api/publishing/jobs")
def publishing_job_save(request: Request, payload: dict) -> dict:
    context, is_admin, account, project_id, _ = _publishing_identity(
        request,
        str(payload.get("operating_account_id") or ""),
    )
    payload = {**payload, "operating_account_id": str(account["id"])}
    try:
        saved = save_post(payload, project_id, context, is_admin, str(account["id"]))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"job": get_publishing_job(saved["id"], str(account["id"]), context, is_admin)}


@app.get("/api/publishing/jobs")
def publishing_jobs(request: Request, account_id: str = "", include_archived: bool = False) -> dict:
    data, identity, is_admin, _ = _publishing_data(request, account_id, include_archived=include_archived)
    return {
        "jobs": list_publishing_jobs(
            str(identity["id"]),
            {**_current_context(request), "publishing_role": data.get("publishing_role", "")},
            is_admin,
            include_archived,
        ),
        "platforms": data["platforms"],
    }


@app.get("/api/publishing/jobs/{job_id}")
def publishing_job_detail(request: Request, job_id: str, account_id: str = "") -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, account_id)
    try:
        return {"job": get_publishing_job(job_id, str(account["id"]), context, is_admin)}
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/publishing/jobs/{job_id}/queue")
def publishing_job_queue(request: Request, job_id: str, payload: dict | None = None) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, str((payload or {}).get("account_id") or ""))
    try:
        return {"job": queue_publishing_job(job_id, str(account["id"]), context, is_admin)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/publishing/jobs/{job_id}/pause")
def publishing_job_pause(request: Request, job_id: str, payload: dict | None = None) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, str((payload or {}).get("account_id") or ""))
    try:
        return {"job": pause_publishing_job(job_id, str(account["id"]), context, is_admin)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/publishing/jobs/{job_id}/cancel")
def publishing_job_cancel(request: Request, job_id: str, payload: dict | None = None) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, str((payload or {}).get("account_id") or ""))
    try:
        return {"job": update_post_status(job_id, "cancelled", actor=context, is_admin=is_admin, operating_account_id=str(account["id"]))}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/publishing/jobs/{job_id}/retry")
def publishing_job_retry(request: Request, job_id: str, payload: dict | None = None) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, str((payload or {}).get("account_id") or ""))
    try:
        return {"job": retry_publishing_job(job_id, str(account["id"]), context, is_admin)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/publishing/jobs/{job_id}/events")
def publishing_job_events(request: Request, job_id: str, account_id: str = "", after: int = 0) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, account_id)
    try:
        return {"events": list_publishing_events(job_id, str(account["id"]), context, is_admin, after)}
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/api/publishing/events")
def publishing_events_stream(request: Request, job_id: str, account_id: str = "", after: int = 0) -> StreamingResponse:
    context, is_admin, account, _, _ = _publishing_identity(request, account_id)
    try:
        get_publishing_job(job_id, str(account["id"]), context, is_admin)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return StreamingResponse(
        stream_publishing_events(job_id, str(account["id"]), context, is_admin, after),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/publishing/accounts/{account_id}/probe")
def publishing_account_probe(request: Request, account_id: str, payload: dict) -> dict:
    context, is_admin, operating_account, _, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    try:
        account = probe_publishing_account(account_id, str(operating_account["id"]), payload, context, is_admin)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"account": account}


@app.post("/api/publishing/accounts/{account_id}/bind-ip")
def publishing_account_bind_ip(request: Request, account_id: str, payload: dict) -> dict:
    context, is_admin, operating_account, _, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    try:
        account = bind_account_ip(
            account_id,
            str(operating_account["id"]),
            str(payload.get("mode") or "none"),
            str(payload.get("ip") or ""),
            context,
            is_admin,
        )
    except ValueError as exc:
        raise HTTPException(409 if "已绑定" in str(exc) else 400, str(exc)) from exc
    return {"account": account}


@app.post("/api/publishing/accounts/{account_id}/login-check")
def publishing_account_login_check(request: Request, account_id: str, payload: dict) -> dict:
    context, is_admin, operating_account, _, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    try:
        account = update_publishing_login_status(
            account_id,
            str(operating_account["id"]),
            str(payload.get("status") or "unknown"),
            context,
            is_admin,
            str(payload.get("error") or ""),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"account": account}


@app.post("/api/publishing/targets/{target_id}/status")
def publishing_target_status(request: Request, target_id: str, payload: dict) -> dict:
    context, is_admin, operating_account, _, _ = _publishing_identity(request, str(payload.get("operating_account_id") or ""))
    try:
        job = update_publishing_target(
            target_id,
            str(operating_account["id"]),
            str(payload.get("status") or ""),
            context,
            is_admin,
            str(payload.get("publish_url") or ""),
            str(payload.get("error") or ""),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"job": job}


@app.get("/api/publishing/health")
def publishing_status(request: Request) -> dict:
    require_admin_context(request)
    return publishing_health()


@app.get("/api/publishing/audit")
def publishing_audit(request: Request, account_id: str = "", limit: int = Query(default=200, ge=1, le=500)) -> dict:
    context, is_admin, account, _, _ = _publishing_identity(request, account_id)
    if not is_admin:
        raise HTTPException(403, "需要管理员权限。")
    return {"items": list_publishing_audit(str(account["id"]), context, is_admin, limit)}


@app.post("/api/publishing/migrate-json")
def publishing_migrate(request: Request) -> dict:
    require_admin_context(request)
    try:
        return migrate_publishing_json()
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/local-model")
def local_model(request: Request) -> dict:
    return _sanitize_local_model_status_for_response(ollama_status(), _current_context(request))


@app.get("/api/voice-clone/status")
def voice_clone_status(request: Request) -> dict:
    context = _current_context(request)
    status = voxcpm_model_status()
    if _is_public_non_admin(context):
        status["cache_dir"] = ""
        status["model_cache_root"] = ""
        status["local_model_dir"] = ""
        status["import_error"] = ""
        if status.get("ok"):
            status["message"] = "声音克隆模型可用。"
        elif status.get("status") == "missing_package":
            status["message"] = "声音克隆依赖未安装，请联系管理员。"
        else:
            status["message"] = "声音克隆模型暂不可用，请联系管理员检查模型缓存。"
    return status


@app.get("/api/doubao/voice-clone/status")
def doubao_clone_status(request: Request, profile: str = "") -> dict:
    context = _current_context(request)
    status = doubao_voice_status(profile.strip())
    if _is_public_non_admin(context):
        status["speaker_id"] = ""
        status["billing_notice"] = "云端音色可能产生第三方费用，请联系管理员确认。"
    return status


@app.post("/api/doubao/voice-clone/train")
def doubao_clone_train(request: Request, payload: dict) -> dict:
    context = require_admin_context(request)
    profile = str(payload.get("profile") or "").strip()
    if not profile:
        raise HTTPException(400, "请先选择一个声音样本。")
    try:
        return runtime_monitor.run_heavy_task(
            "doubao_voice_clone",
            "提交豆包声音复刻",
            _client_label(request),
            context,
            lambda: train_doubao_voice_profile(
                profile,
                str(payload.get("speaker_id") or ""),
                str(payload.get("custom_speaker_id") or ""),
            ),
        )
    except Exception as exc:
        raise HTTPException(400, _safe_error_detail(exc, context, "豆包声音复刻提交失败，请检查 API Key、音色权限和参考音频。")) from exc


@app.post("/api/doubao/voice-clone/refresh")
def doubao_clone_refresh(request: Request, payload: dict) -> dict:
    context = require_admin_context(request)
    profile = str(payload.get("profile") or "").strip()
    if not profile:
        raise HTTPException(400, "请先选择一个声音样本。")
    try:
        return runtime_monitor.run_heavy_task(
            "doubao_voice_clone",
            "刷新豆包声音复刻状态",
            _client_label(request),
            context,
            lambda: refresh_doubao_voice_profile(profile),
        )
    except Exception as exc:
        raise HTTPException(400, _safe_error_detail(exc, context, "豆包声音复刻状态刷新失败，请检查 API Key 和音色权限。")) from exc


@app.get("/api/credits")
def credits(request: Request, account_id: str = "") -> dict:
    account = _account_id(request, account_id)
    data = CreditLedger().summary(account)
    data["enabled"] = _credits_enabled()
    return data


@app.post("/api/credits/quote")
def credits_quote(payload: dict) -> dict:
    try:
        quote = quote_credits(
            str(payload.get("operation") or ""),
            str(payload.get("script") or ""),
            count=int(payload.get("count") or 1),
            voice_engine=str(payload.get("voice_engine") or ""),
            voice_clone_mode=str(payload.get("voice_clone_mode") or ""),
            audio_cached=bool(payload.get("audio_cached")),
            duration_seconds=_optional_float(payload.get("duration_seconds"), 0.0),
        )
        return {"quote": quote.to_dict()}
    except CreditError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/credits/top-up")
def credits_top_up(request: Request, payload: dict) -> dict:
    _require_credits_admin(request)
    account = _account_id(request, str(payload.get("account_id") or ""))
    try:
        amount = int(payload.get("amount") or 0)
        result = CreditLedger().top_up(
            amount,
            reason=str(payload.get("reason") or "本地管理员充值"),
            account_id=account,
            operator=_operator_name(request),
        )
        result["summary"] = CreditLedger().summary(account)
        return result
    except (CreditError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/credits/accounts")
def credits_create_account(request: Request, payload: dict) -> dict:
    _require_credits_admin(request)
    try:
        account = CreditLedger().create_account(
            str(payload.get("account_id") or ""),
            name=str(payload.get("name") or ""),
            initial_balance=int(payload.get("initial_balance") or 0),
        )
        return {"account": account}
    except (CreditError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/materials")
async def upload_material(request: Request, category: str = Form(...), account_id: str = Form(""), files: list[UploadFile] = File(...)) -> dict:
    require_admin_context(request)
    project, _ = _project_for_account_request(request, account_id)
    safe_category = "".join(ch for ch in category.strip() if ch not in '\\/:*?"<>|').strip()
    if not safe_category:
        raise HTTPException(400, "分类名不能为空。")
    target_dir = project.video_library_dir / safe_category
    safe_target_dir = safe_directory(target_dir, project.video_library_dir)
    if not safe_target_dir:
        raise HTTPException(400, "素材分类目录不在当前项目资料库内。")
    safe_target_dir.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    allowed = VIDEO_EXTS | IMAGE_EXTS
    for file in files:
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in allowed:
            continue
        target = safe_target_dir / _safe_upload_filename(file.filename or f"media{suffix}", "media", suffix)
        await _save_upload_file(file, target, allowed, "素材", max_upload_bytes("material"), project.video_library_dir)
        saved.append(str(target))
    return {
        "saved": saved,
        "categories": _scan_project_categories(project),
        "image_categories": _scan_project_images(project),
    }


@app.post("/api/script")
def make_script(
    request: Request,
    topic: str = Form(...),
    prompt: str = Form(""),
    agent_name: str = Form(""),
    account_id: str = Form(""),
) -> dict:
    topic = _bounded_text(topic, "选题", max_chars=8_000, max_bytes=32 * 1024, required=True)
    prompt = _bounded_text(prompt, "补充要求", max_chars=16_000, max_bytes=64 * 1024)
    _bounded_text(f"{topic}\n{prompt}", "文案生成请求", required=True)
    # Non-administrator users must finish the selected operating-account intake before
    # the legacy synchronous writer can consume credits or model resources.
    if public_mode() or account_id.strip():
        _account_identity(request, account_id, require_ready=True)
    account = _account_id(request)
    context = _current_context(request)
    quote = quote_credits("script", topic)
    charge = _spend_credits(account, quote, context)
    try:
        script = generate_script_with_api(topic, prompt, agent_name)
        return {"script": script, "credits": credit_receipt(charge, quote)}
    except Exception as exc:
        _refund_credits(account, charge, quote, exc, context)
        raise HTTPException(
            400,
            _safe_error_detail(exc, context, "文案生成失败，请让管理员检查模型或第三方 API 配置。"),
        ) from exc


@app.get("/api/copy-agent/skills")
def copy_agent_skills(request: Request) -> dict:
    context = _current_context(request)
    if public_mode() and str(context.get("role") or "") != "admin":
        return {"skills": [], "sources": {"available": False}}
    return {"skills": list_copy_agent_skills(), "sources": copy_agent_sources()}


@app.post("/api/copy-agent")
def copy_agent_run(request: Request, payload: dict) -> dict:
    # Keep the legacy route usable for local/offline clients. LAN users still
    # pass through the same operating-account intake gate as the native Agent.
    selected_account_id = str(payload.get("account_id") or "").strip()
    if selected_account_id or public_mode():
        owner_id, context, is_admin, operating_account = _account_identity(request, selected_account_id, require_ready=True)
        project_id = _account_project(operating_account, str(payload.get("project_id") or ""))
        operating_account_id = str(operating_account["id"])
    else:
        owner_id, context, is_admin = _agent_identity(request)
        operating_account = agent_store.default_account(owner_id, is_admin=is_admin)
        project_id = _project_paths().project_id
        operating_account_id = ""
        if operating_account:
            try:
                project_id = _account_project(operating_account)
                operating_account_id = str(operating_account["id"])
            except HTTPException:
                operating_account = None
    action = str(payload.get("action") or "")
    content = str(payload.get("content") or "")
    content = _bounded_text(
        content,
        "Agent input",
        max_chars=MAX_AGENT_INPUT_CHARS,
        max_bytes=MAX_AGENT_INPUT_BYTES,
        required=True,
    )
    if len(content) > MAX_AGENT_INPUT_CHARS or len(content.encode("utf-8")) > MAX_AGENT_INPUT_BYTES:
        raise HTTPException(413, "Agent 输入内容过大，请控制在 32,000 字以内。")
    action_map = {
        "douyin_script_v2": "write",
        "rewrite_human": "write",
        "topic_matrix": "cheat-seed",
        "account_diagnosis": "account_analysis",
        "data_analysis": "data_analysis",
        "forbidden_check": "forbidden_check",
    }
    extra = str(payload.get("extra_prompt") or "").strip()
    extra = _bounded_text(extra, "Agent extra prompt", max_chars=16_000, max_bytes=64 * 1024)
    message = content if not extra else f"{content}\n\n补充要求：{extra}"

    _bounded_text(
        message,
        "Agent request",
        max_chars=MAX_AGENT_INPUT_CHARS,
        max_bytes=MAX_AGENT_INPUT_BYTES,
        required=True,
    )

    # Reject invalid or oversized prompts before charging legacy clients.
    account = _account_id(request)
    should_charge = action != "forbidden_check"
    quote = quote_credits("copy_agent", content) if should_charge else None
    charge = _spend_credits(account, quote, context) if quote else None

    def refund(exc: Exception) -> None:
        if quote:
            _refund_credits(account, charge, quote, exc, context)

    try:
        started = agent_runtime.start_run(
            owner_id,
            "",
            message,
            action=action_map.get(action, action),
            project_id=project_id,
            account_id=operating_account_id,
            is_admin=is_admin,
            completion_meta={"compatibility_api": True},
            on_failure=refund,
        )
        deadline = time.monotonic() + 190
        run = agent_store.get_run(started["id"], owner_id, operating_account_id)
        while run["status"] not in {"completed", "failed", "cancelled"} and time.monotonic() < deadline:
            time.sleep(0.05)
            run = agent_store.get_run(started["id"], owner_id, operating_account_id)
        if run["status"] not in {"completed", "failed", "cancelled"}:
            agent_runtime.cancel_run(started["id"], owner_id, operating_account_id)
            raise RuntimeError("智能创作等待超时，请重试。")
        if run["status"] != "completed":
            raise RuntimeError(run.get("error_text") or "智能创作没有完成。")
        artifact = next(
            (item for item in agent_store.list_artifacts(owner_id, started["thread_id"], operating_account_id) if item.get("run_id") == started["id"]),
            None,
        )
        if not artifact:
            raise RuntimeError("智能创作没有生成可用结果。")
        return {
            "result": artifact["content"],
            "meta": {
                "can_apply_to_script": artifact.get("kind") == "copy",
                "skill_version": "1.0.0",
                "thread_id": started["thread_id"],
                "run_id": started["id"],
                "streaming": bool((artifact.get("metadata") or {}).get("streaming")),
            },
            "credits": credit_receipt(charge, quote) if quote else {"enabled": _credits_enabled(), "charged": 0, "operation": "forbidden_check"},
        }
    except Exception as exc:
        if quote and "started" not in locals():
            _refund_credits(account, charge, quote, exc, context)
        if isinstance(exc, AgentRuntimeBusyError):
            raise HTTPException(429, str(exc)) from exc
        raise HTTPException(
            400,
            _safe_error_detail(exc, context, "文案 Agent 执行失败，请检查 API 配置或输入内容。"),
        ) from exc


@app.post("/api/audio")
def generate_audio(
    request: Request,
    script: str = Form(...),
    voice_engine: str = Form("windows"),
    voice_profile: str = Form(""),
    voice_clone_mode: str = Form("voice"),
    voice_volume: float = Form(1.0),
    account_id: str = Form(""),
) -> JSONResponse:
    _validate_script_text(script, "配音文案")
    context = _current_context(request)
    project, operating_account_id = _project_for_account_request(request, account_id, require_ready=True)
    result = _generate_audio_result(
        script=script,
        voice_engine=voice_engine,
        voice_profile=voice_profile,
        voice_clone_mode=voice_clone_mode,
        voice_volume=voice_volume,
        account=_account_id(request),
        context=context,
        client_label=_client_label(request),
        project=project,
        operating_account_id=operating_account_id,
    )
    return JSONResponse(result)


def _generate_audio_result(
    *,
    script: str,
    voice_engine: str,
    voice_profile: str,
    voice_clone_mode: str,
    voice_volume: float,
    account: str,
    context: dict,
    client_label: str,
    project=None,
    operating_account_id: str = "",
    emit: Callable[[str, str, dict | None], None] | None = None,
) -> dict:
    script = _validate_script_text(script, "配音文案")
    project = project or _project_paths()
    audio_path = project.output_dir / f"yunyu_voice_{uuid4().hex[:10]}.wav"
    quote = quote_credits("audio", script, voice_engine=voice_engine, voice_clone_mode=voice_clone_mode)
    charge = _spend_credits(account, quote, context)
    try:
        def work() -> Path:
            if emit:
                emit("voice", "正在生成配音", {"engine": voice_engine})
            current_audio_path = audio_path
            synthesize(script, current_audio_path, voice_engine, voice_profile, voice_clone_mode)
            _assert_valid_audio(current_audio_path, "配音生成失败：没有得到有效音频。")
            if abs(float(voice_volume) - 1.0) > 0.01:
                if emit:
                    emit("audio_adjust", "正在调整音量", None)
                adjusted = project.output_dir / f"yunyu_voice_{uuid4().hex[:10]}_vol.wav"
                subprocess.run(
                    [ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-i", str(current_audio_path), "-filter:a", f"volume={float(voice_volume):.3f}", str(adjusted)],
                    check=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=900,
                )
                _assert_valid_audio(adjusted, "配音音量处理失败：没有得到有效音频。")
                return adjusted
            return current_audio_path

        audio_path = runtime_monitor.run_heavy_task(
            "audio",
            "生成配音",
            client_label,
            context,
            work,
            lambda path: Path(path).name,
        )
    except HTTPException as exc:
        _refund_credits(account, charge, quote, exc, context)
        if _is_public_non_admin(context) and (int(exc.status_code or 500) >= 500 or _looks_like_server_path(exc.detail)):
            raise HTTPException(
                exc.status_code,
                _safe_error_detail(exc, context, "Audio generation failed. Please ask an administrator to check server logs."),
            ) from exc
        raise
    except Exception as exc:
        _refund_credits(account, charge, quote, exc, context)
        raise HTTPException(
            500,
            _safe_error_detail(exc, context, "配音生成失败，请让管理员检查声音克隆模型和服务器日志。"),
        ) from exc
    _write_download_metadata(
        audio_path,
        {
            "kind": "audio",
            "summary": script[:80],
            "output": str(audio_path),
            "credit_account_id": account,
            "user": _public_context(context),
            "user_id": str(context.get("sub") or ""),
            "username": str(context.get("username") or ""),
            "operating_account_id": operating_account_id,
            "project_id": project.project_id,
        },
    )
    download_url = f"/api/download/{audio_path.name}"
    if operating_account_id:
        download_url += f"?account_id={operating_account_id}"
    return {
        "audio": audio_path.name if _is_public_non_admin(context) else str(audio_path),
        "audio_file": audio_path.name,
        "download_url": download_url,
        "filename": audio_path.name,
        "engine": voice_engine,
        "voice_profile": voice_profile,
        "voice_clone_mode": voice_clone_mode,
        "voice_volume": voice_volume,
        "size": audio_path.stat().st_size,
        "credits": credit_receipt(charge, quote),
    }


@app.get("/api/workflow/draft")
def workflow_draft_get(request: Request, project_id: str = "", account_id: str = "") -> dict:
    owner_id, _, _, account = _account_identity(request, account_id)
    active_project = _account_project(account, project_id)
    return agent_store.get_workflow_draft(owner_id, active_project, str(account["id"]))


@app.patch("/api/workflow/draft")
@app.post("/api/workflow/draft")
def workflow_draft_save(request: Request, payload: dict) -> dict:
    owner_id, _, _, account = _account_identity(request, str(payload.get("account_id") or ""))
    project_id = _account_project(account, str(payload.get("project_id") or ""))
    updates = payload.get("draft") if isinstance(payload.get("draft"), dict) else payload
    return _agent_value(lambda: agent_store.save_workflow_draft(owner_id, project_id, updates, str(account["id"])))


@app.get("/api/production/runs")
def production_runs(request: Request, project_id: str = "", limit: int = 30) -> dict:
    owner_id, _, _, account = _account_identity(request, str(request.query_params.get("account_id") or ""))
    active_project = _account_project(account, project_id)
    return {"items": agent_store.list_production_runs(owner_id, active_project, limit, str(account["id"]))}


@app.post("/api/production/runs")
def production_run_create(request: Request, payload: dict) -> dict:
    owner_id, context, _, operating_account = _account_identity(request, str(payload.get("account_id") or ""), require_ready=True)
    kind = str(payload.get("kind") or "video")
    if kind not in {"audio", "video", "batch"}:
        raise HTTPException(400, "生产任务类型不受支持。")
    if kind == "batch":
        if payload.get("scripts"):
            _validate_script_items(payload.get("scripts"), "批量文案")
        else:
            _bounded_text(str(payload.get("topic") or ""), "批量主题", max_chars=8_000, max_bytes=32 * 1024, required=True)
            _bounded_text(str(payload.get("prompt") or ""), "批量补充要求", max_chars=16_000, max_bytes=64 * 1024)
    else:
        _validate_script_text(str(payload.get("script") or ""), "生产文案")
    project_id = str(operating_account.get("merchant_project_code") or _project_paths().project_id)
    normalized = _resolve_production_templates(payload, context)
    account = _account_id(request)
    operating_account_id = str(operating_account["id"])
    client = _client_label(request)
    try:
        run = production_runtime.start_run(
            owner_id,
            project_id,
            kind,
            normalized,
            lambda record, emit: _execute_production_run(record, emit, context, account, client),
            source_run_id=str(payload.get("source_run_id") or ""),
            account_id=operating_account_id,
            series_id=str(payload.get("series_id") or ""),
        )
    except ProductionRuntimeBusyError as exc:
        raise HTTPException(429, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    agent_store.save_workflow_draft(
        owner_id,
        project_id,
        {"latest_run_id": run["id"], "updated_from": "production_run"},
        operating_account_id,
    )
    return run


@app.get("/api/production/runs/{run_id}")
def production_run_get(request: Request, run_id: str) -> dict:
    owner_id, _, _, account = _account_identity(request, str(request.query_params.get("account_id") or ""))
    return _agent_value(lambda: agent_store.get_production_run(run_id, owner_id, str(account["id"])))


@app.post("/api/production/runs/{run_id}/retry")
def production_run_retry(request: Request, run_id: str) -> dict:
    owner_id, _, _, account = _account_identity(request, str(request.query_params.get("account_id") or ""), require_ready=True)
    previous = _agent_value(lambda: agent_store.get_production_run(run_id, owner_id, str(account["id"])))
    payload = dict(previous.get("payload") or {})
    payload["kind"] = previous["kind"]
    payload["source_run_id"] = run_id
    payload["account_id"] = str(account["id"])
    return production_run_create(request, payload)


@app.post("/api/production/runs/{run_id}/cancel")
def production_run_cancel(request: Request, run_id: str) -> dict:
    owner_id, _, _, account = _account_identity(request, str(request.query_params.get("account_id") or ""))
    return _agent_value(lambda: production_runtime.cancel_run(run_id, owner_id, str(account["id"])))


@app.get("/api/production/runs/{run_id}/events")
def production_run_events(
    request: Request,
    run_id: str,
    after: int = Query(0, ge=0, le=MAX_SSE_CURSOR),
) -> StreamingResponse:
    owner_id, _, _, account = _account_identity(request, str(request.query_params.get("account_id") or ""))
    after = _sse_cursor(after, request.headers.get("last-event-id", ""))
    _agent_value(lambda: agent_store.get_production_run(run_id, owner_id, str(account["id"])))
    return StreamingResponse(
        production_sse_stream(agent_store, run_id, owner_id, after=after, account_id=str(account["id"])),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _resolve_production_templates(payload: dict, context: dict) -> dict:
    result = dict(payload or {})
    template_specs = (
        ("voice_template_id", "voice"),
        ("editing_template_id", "editing"),
        ("video_template_id", "video"),
    )
    applied: list[dict] = []
    for field, expected_type in template_specs:
        template_id = str(result.get(field) or "").strip()
        if not template_id:
            continue
        item = get_template(template_id, context)
        if item.get("type") != expected_type:
            raise HTTPException(400, "模板类型与当前生产步骤不匹配。")
        template_payload = dict(item.get("payload") or {})
        if expected_type == "voice":
            result["voice_engine"] = template_payload.get("engine") or result.get("voice_engine") or "windows"
            result["voice_profile"] = template_payload.get("profile") or (
                f"preset:{template_payload.get('speaker_id')}" if template_payload.get("speaker_id") else result.get("voice_profile") or ""
            )
        else:
            for key in (
                "hook_duration", "hook_clip_duration", "body_clip_min_duration",
                "body_clip_max_duration", "outro_padding", "subtitle_font_size",
                "subtitle_margin_v",
            ):
                if key in template_payload:
                    result[key] = template_payload[key]
        applied.append({"id": item["id"], "name": item["name"], "type": item["type"]})
    result["applied_templates"] = applied
    return result


def _execute_production_run(
    run: dict,
    emit: Callable[[str, str, dict | None], None],
    context: dict,
    account: str,
    client: str,
) -> dict:
    payload = dict(run.get("payload") or {})
    kind = str(run.get("kind") or "")
    project = ensure_project_dirs(str(run.get("project_id") or ""))
    operating_account_id = str(run.get("account_id") or "")
    if kind == "audio":
        return _generate_audio_result(
            script=str(payload.get("script") or ""),
            voice_engine=str(payload.get("voice_engine") or "windows"),
            voice_profile=str(payload.get("voice_profile") or ""),
            voice_clone_mode=str(payload.get("voice_clone_mode") or "voice"),
            voice_volume=float(payload.get("voice_volume") or 1.0),
            account=account,
            context=context,
            client_label=client,
            project=project,
            operating_account_id=operating_account_id,
            emit=emit,
        )
    if kind == "batch":
        return _execute_batch_production(payload, context, account, client, emit, project=project, operating_account_id=operating_account_id)
    emit("queued", "等待进入视频生成队列", None)
    meta = runtime_monitor.run_heavy_task(
        "video",
        "生成单条成片",
        client,
        context,
        lambda: _generate_video_meta(
            script=str(payload.get("script") or ""),
            title=str(payload.get("title") or "云屿摄影"),
            brand=str(payload.get("brand") or "云屿摄影"),
            voice_engine=str(payload.get("voice_engine") or "windows"),
            voice_profile=str(payload.get("voice_profile") or ""),
            voice_clone_mode=str(payload.get("voice_clone_mode") or "voice"),
            audio_filename=str(payload.get("audio_filename") or ""),
            hook_duration=float(payload.get("hook_duration") or 4.0),
            hook_clip_duration=float(payload.get("hook_clip_duration") or 0.5),
            body_clip_min_duration=float(payload.get("body_clip_min_duration") or 1.8),
            body_clip_max_duration=float(payload.get("body_clip_max_duration") or 3.2),
            asr_engine=str(payload.get("asr_engine") or ""),
            voice_volume=float(payload.get("voice_volume") or 1.0),
            music_enabled=_optional_bool(payload.get("music_enabled")) if "music_enabled" in payload else None,
            music_file=str(payload.get("music_file") or "") if "music_file" in payload else None,
            music_volume=_optional_float(payload.get("music_volume")) if "music_volume" in payload else None,
            auto_audio_mix=_optional_bool(payload.get("auto_audio_mix")) if "auto_audio_mix" in payload else None,
            outro_padding=float(payload.get("outro_padding") or 0.35),
            watermark_text=str(payload.get("watermark_text") or "云屿摄影"),
            watermark_position=str(payload.get("watermark_position") or "top_right"),
            subtitle_font_size=int(payload.get("subtitle_font_size") or 68),
            subtitle_margin_v=int(payload.get("subtitle_margin_v") or 260),
            credit_account_id=account,
            user_context=context,
            project=project,
            operating_account_id=operating_account_id,
            progress_callback=emit,
        ),
        lambda item: Path(str(item.get("output") or "")).name,
    )
    return _sanitize_generation_meta_for_response(meta, context)


def _execute_batch_production(
    payload: dict,
    context: dict,
    account: str,
    client: str,
    emit: Callable[[str, str, dict | None], None],
    project=None,
    operating_account_id: str = "",
) -> dict:
    scripts = payload.get("scripts")
    if isinstance(scripts, str):
        scripts = [line.strip() for line in scripts.splitlines() if line.strip()]
    if not isinstance(scripts, list):
        scripts = []
    if not scripts and str(payload.get("topic") or "").strip():
        topic = _bounded_text(str(payload.get("topic") or ""), "批量主题", max_chars=8_000, max_bytes=32 * 1024, required=True)
        prompt = _bounded_text(str(payload.get("prompt") or ""), "批量补充要求", max_chars=16_000, max_bytes=64 * 1024)
        emit("batch_copy", "正在准备批量文案", None)
        scripts, _ = _generate_batch_scripts(
            topic,
            prompt,
            max(1, min(int(payload.get("count") or 3), 20)),
            str(payload.get("script_agent") or ""),
            account,
            context,
        )
    if not scripts:
        raise HTTPException(400, "请填写批量主题或至少一条文案。")
    _validate_script_items(scripts, "批量文案")
    results: list[dict] = []
    for index, item in enumerate(scripts[:20]):
        script = str(item.get("script") if isinstance(item, dict) else item or "").strip()
        if not script:
            continue
        emit("batch_item", f"正在生成第 {index + 1}/{len(scripts[:20])} 条", {"index": index + 1, "total": len(scripts[:20])})
        options = {**payload, "script": script, "kind": "video"}
        try:
            meta = runtime_monitor.run_heavy_task(
                "batch_video",
                f"批量生成第 {index + 1} 条成片",
                client,
                context,
                lambda options=options: _generate_video_meta(
                    script=script,
                    title=str(options.get("title") or f"批量视频 {index + 1}"),
                    brand=str(options.get("brand") or "云屿摄影"),
                    voice_engine=str(options.get("voice_engine") or "windows"),
                    voice_profile=str(options.get("voice_profile") or ""),
                    voice_clone_mode=str(options.get("voice_clone_mode") or "voice"),
                    audio_filename="",
                    hook_duration=float(options.get("hook_duration") or 4.0),
                    hook_clip_duration=float(options.get("hook_clip_duration") or 0.5),
                    body_clip_min_duration=float(options.get("body_clip_min_duration") or 1.8),
                    body_clip_max_duration=float(options.get("body_clip_max_duration") or 3.2),
                    asr_engine=str(options.get("asr_engine") or ""),
                    voice_volume=float(options.get("voice_volume") or 1.0),
                    music_enabled=_optional_bool(options.get("music_enabled")) if "music_enabled" in options else None,
                    music_file=str(options.get("music_file") or "") if "music_file" in options else None,
                    music_volume=_optional_float(options.get("music_volume")) if "music_volume" in options else None,
                    auto_audio_mix=_optional_bool(options.get("auto_audio_mix")) if "auto_audio_mix" in options else None,
                    outro_padding=float(options.get("outro_padding") or 0.35),
                    watermark_text=str(options.get("watermark_text") or "云屿摄影"),
                    watermark_position=str(options.get("watermark_position") or "top_right"),
                    subtitle_font_size=int(options.get("subtitle_font_size") or 68),
                    subtitle_margin_v=int(options.get("subtitle_margin_v") or 260),
                    credit_account_id=account,
                    user_context=context,
                    project=project,
                    operating_account_id=operating_account_id,
                ),
                lambda value: Path(str(value.get("output") or "")).name,
            )
            results.append({"index": index, "ok": True, "script": script, **_sanitize_generation_meta_for_response(meta, context)})
        except Exception as exc:
            results.append({"index": index, "ok": False, "script": script, "error": str(_safe_error_detail(exc, context, "成片生成失败。"))})
    return {"results": results, "completed": sum(1 for item in results if item.get("ok")), "total": len(results)}


# Multi-account content ownership API. The operating account is the isolation boundary.
@app.get("/api/accounts")
def accounts_list(request: Request, project_id: str = "", include_archived: bool = False) -> dict:
    owner_id, _, is_admin = _agent_identity(request)
    items = agent_store.list_accounts(owner_id, is_admin=is_admin, project_id=project_id, include_archived=include_archived)
    if is_admin:
        users = {str(user.get("id") or user.get("username") or ""): user for user in UserStore().list_users()}
        for item in items:
            owner = users.get(str(item.get("owner_id") or ""))
            if owner:
                display_name = str(owner.get("display_name") or owner.get("username") or owner.get("id") or "").strip()
                username = str(owner.get("username") or "").strip()
                item["owner_display_name"] = f"{display_name} · {username}" if username and username != display_name else display_name
            elif item.get("owner_id"):
                item["owner_display_name"] = str(item["owner_id"])
    active = next((item for item in items if item.get("status") != "archived"), None)
    return {"items": items, "active_account_id": str(active["id"]) if active else ""}


@app.post("/api/accounts")
def account_create(request: Request, payload: dict) -> dict:
    owner_id, _, is_admin = _agent_identity(request)
    project_id = sanitize_project_id(str(payload.get("project_id") or "yunyu"))
    if not project_id:
        raise HTTPException(400, "Please select a valid project before creating an operating account.")
    if project_id not in registered_project_ids():
        if not is_admin:
            raise HTTPException(403, "Only an administrator can add a new merchant project.")
        _agent_value(lambda: create_project(str(payload.get("project_name") or project_id)))
    normalized = {**payload, "project_id": project_id, "project_name": project_name(project_id)}
    return _agent_value(lambda: agent_store.create_account(owner_id, normalized, is_admin=is_admin))


@app.patch("/api/accounts/{account_id}")
def account_update(request: Request, account_id: str, payload: dict) -> dict:
    owner_id, _, is_admin = _agent_identity(request)
    try:
        agent_store.require_account_owner(account_id, owner_id, is_admin=is_admin)
    except ValueError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _agent_value(lambda: agent_store.update_account(account_id, owner_id, payload, is_admin=is_admin))


@app.post("/api/accounts/{account_id}/archive")
def account_archive(request: Request, account_id: str, payload: dict) -> dict:
    owner_id, _, is_admin = _agent_identity(request)
    try:
        agent_store.require_account_owner(account_id, owner_id, is_admin=is_admin)
    except ValueError as exc:
        raise HTTPException(403, str(exc)) from exc
    archived = bool(payload.get("archived", True))
    return _agent_value(lambda: agent_store.set_account_archived(account_id, owner_id, archived, is_admin=is_admin))


def _account_members_payload(account_id: str, rows: list[dict]) -> list[dict]:
    users = {str(user.get("id") or user.get("username") or ""): user for user in UserStore().list_users()}
    return [
        {
            **row,
            "user": users.get(str(row.get("owner_id") or ""), {
                "id": str(row.get("owner_id") or ""),
                "username": str(row.get("owner_id") or ""),
                "display_name": str(row.get("owner_id") or ""),
                "role": "user",
                "status": "unknown",
            }),
        }
        for row in rows
        if str(row.get("account_id") or "") == account_id
    ]


@app.get("/api/accounts/{account_id}/members")
def account_members_list(request: Request, account_id: str) -> dict:
    require_admin_context(request)
    owner_id, _, _ = _agent_identity(request)
    rows = _agent_value(lambda: agent_store.list_account_members(account_id, owner_id, is_admin=True))
    return {"items": _account_members_payload(account_id, rows)}


@app.post("/api/accounts/{account_id}/members")
def account_member_add(request: Request, account_id: str, payload: dict) -> dict:
    require_admin_context(request)
    operator_id, _, _ = _agent_identity(request)
    member_id = str(payload.get("user_id") or payload.get("username") or "").strip()
    user = UserStore().get_user(member_id)
    if not user:
        raise HTTPException(404, "用户账号不存在。")
    if str(user.get("status") or "active") != "active":
        raise HTTPException(409, "已停用的用户账号不能授权。")
    row = _agent_value(
        lambda: agent_store.add_account_member(
            account_id,
            str(user.get("id") or user.get("username") or member_id),
            operator_id,
            role=str(payload.get("role") or "operator"),
            is_admin=True,
        )
    )
    return {"member": _account_members_payload(account_id, [row])[0]}


@app.delete("/api/accounts/{account_id}/members/{member_id}")
def account_member_remove(request: Request, account_id: str, member_id: str) -> dict:
    require_admin_context(request)
    operator_id, _, _ = _agent_identity(request)
    row = _agent_value(lambda: agent_store.remove_account_member(account_id, member_id, operator_id, is_admin=True))
    return {"removed": _account_members_payload(account_id, [row])[0]}


@app.get("/api/accounts/{account_id}/context")
def account_context_get(request: Request, account_id: str) -> dict:
    owner_id, _, is_admin = _agent_identity(request)
    return _agent_value(lambda: agent_store.account_context(account_id, owner_id, is_admin=is_admin))


@app.get("/api/accounts/{account_id}/observations")
def account_observations_list(request: Request, account_id: str, include_closed: bool = True) -> dict:
    owner_id, _, is_admin = _agent_identity(request)
    return {"items": _agent_value(lambda: agent_store.list_observations(account_id, owner_id, is_admin=is_admin, include_closed=include_closed))}


@app.post("/api/accounts/{account_id}/observations")
def account_observation_create(request: Request, account_id: str, payload: dict) -> dict:
    owner_id, _, is_admin, _ = _account_write_identity(request, account_id)
    return _agent_value(lambda: agent_store.create_observation(account_id, owner_id, payload, is_admin=is_admin))


@app.patch("/api/accounts/{account_id}/observations/{observation_id}")
def account_observation_update(request: Request, account_id: str, observation_id: str, payload: dict) -> dict:
    owner_id, _, is_admin, _ = _account_write_identity(request, account_id)
    return _agent_value(lambda: agent_store.update_observation(observation_id, account_id, owner_id, payload, is_admin=is_admin))


@app.post("/api/accounts/{account_id}/intake")
def account_intake_save(request: Request, account_id: str, payload: dict) -> dict:
    owner_id, _, is_admin, _ = _account_write_identity(request, account_id)
    return _agent_value(lambda: agent_store.save_account_intake(account_id, owner_id, payload, is_admin=is_admin))


@app.get("/api/accounts/{account_id}/series")
def account_series_list(request: Request, account_id: str) -> dict:
    owner_id, _, is_admin = _agent_identity(request)
    return {"items": _agent_value(lambda: agent_store.list_series(account_id, owner_id, is_admin=is_admin))}


@app.post("/api/accounts/{account_id}/series")
def account_series_create(request: Request, account_id: str, payload: dict) -> dict:
    owner_id, _, is_admin, _ = _account_write_identity(request, account_id)
    return _agent_value(lambda: agent_store.create_series(account_id, owner_id, payload, is_admin=is_admin))


# Content Operations Agent v1 API. All ownership and account checks are performed again in
# AgentStore so a guessed id can never cross a user account boundary.
@app.get("/api/agent/capabilities")
def agent_capabilities(request: Request) -> dict:
    _, context, is_admin = _agent_identity(request)
    settings = load_settings()
    actions = ACTION_LABELS if is_admin else {
        key: value for key, value in ACTION_LABELS.items() if not key.startswith("cheat-")
    }
    return {
        "actions": [{"id": key, "label": value} for key, value in actions.items()],
        "streaming_requested": True,
        "model_configured": bool(settings.get("llm_api_key") and settings.get("llm_model")),
        "details_collapsed_by_default": True,
        "automatic_publishing": False,
    }


def _sanitize_agent_thread(thread: dict, is_admin: bool) -> dict:
    if is_admin:
        return thread
    safe = dict(thread or {})
    for key in ("owner_id", "account_id", "project_id", "series_id"):
        safe.pop(key, None)
    return safe


def _sanitize_agent_threads(threads: list[dict], is_admin: bool) -> list[dict]:
    return [_sanitize_agent_thread(item, is_admin) for item in threads]


def _sanitize_agent_messages(messages: list[dict], is_admin: bool) -> list[dict]:
    if is_admin:
        return messages
    safe_messages: list[dict] = []
    for message in messages:
        safe = dict(message or {})
        for key in ("owner_id", "metadata"):
            safe.pop(key, None)
        safe_messages.append(safe)
    return safe_messages


def _sanitize_agent_artifacts(artifacts: list[dict], is_admin: bool) -> list[dict]:
    if is_admin:
        return artifacts
    safe_artifacts: list[dict] = []
    for artifact in artifacts:
        safe = dict(artifact or {})
        for key in ("owner_id", "account_id", "series_id", "run_id"):
            safe.pop(key, None)
        metadata = safe.get("metadata") if isinstance(safe.get("metadata"), dict) else {}
        safe["metadata"] = {
            key: metadata[key]
            for key in ("locked", "prediction")
            if key in metadata
        }
        safe_artifacts.append(safe)
    return safe_artifacts


def _sanitize_agent_run(run: dict, is_admin: bool) -> dict:
    if is_admin:
        return run
    safe = dict(run or {})
    for key in (
        "owner_id",
        "account_id",
        "series_id",
        "action",
        "input_text",
        "template_id",
        "template_name",
        "skill_key",
        "error_text",
        "cancel_requested",
    ):
        safe.pop(key, None)
    return safe


@app.get("/api/agent/threads")
def agent_threads(request: Request, include_archived: bool = False, account_id: str = "") -> dict:
    owner_id, _, is_admin, account = _account_identity(request, account_id, allow_archived=include_archived)
    items = agent_store.list_threads(owner_id, include_archived, str(account["id"]))
    return {"items": _sanitize_agent_threads(items, is_admin)}


@app.post("/api/agent/threads")
def agent_thread_create(request: Request, payload: dict | None = None) -> dict:
    payload = payload or {}
    owner_id, _, is_admin, account = _account_identity(request, str(payload.get("account_id") or ""))
    project_id = _account_project(account, str(payload.get("project_id") or ""))
    created = _agent_value(
        lambda: agent_store.create_thread(
            owner_id,
            str(payload.get("title") or "新对话"),
            project_id,
            str(account["id"]),
            str(payload.get("series_id") or ""),
        )
    )
    return _sanitize_agent_thread(created, is_admin)


@app.get("/api/agent/threads/{thread_id}")
def agent_thread_get(request: Request, thread_id: str) -> dict:
    # A thread request can finish after the user archives or switches accounts.
    # Keep that in-flight history readable, while run creation still rejects archived accounts.
    owner_id, _, is_admin, account = _account_identity(
        request,
        str(request.query_params.get("account_id") or ""),
        allow_archived=True,
    )
    thread = _agent_value(lambda: agent_store.get_thread(thread_id, owner_id, str(account["id"])))
    return {
        "thread": _sanitize_agent_thread(thread, is_admin),
        "messages": _sanitize_agent_messages(agent_store.list_messages(thread_id, owner_id, account_id=str(account["id"])), is_admin),
        "artifacts": _sanitize_agent_artifacts(agent_store.list_artifacts(owner_id, thread_id, str(account["id"])), is_admin),
    }


@app.post("/api/agent/threads/{thread_id}")
def agent_thread_update(request: Request, thread_id: str, payload: dict) -> dict:
    owner_id, _, is_admin, account = _account_identity(request, str(payload.get("account_id") or ""))
    _agent_value(lambda: agent_store.get_thread(thread_id, owner_id, str(account["id"])))
    updated = _agent_value(
        lambda: agent_store.update_thread(
            thread_id,
            owner_id,
            title=str(payload.get("title")) if "title" in payload else None,
            archived=bool(payload.get("archived")) if "archived" in payload else None,
            account_id=str(account["id"]),
        )
    )
    return _sanitize_agent_thread(updated, is_admin)


@app.post("/api/agent/runs")
def agent_run_create(request: Request, payload: dict) -> dict:
    owner_id, context, is_admin, account = _account_identity(request, str(payload.get("account_id") or ""), require_ready=True)
    message = str(payload.get("message") or payload.get("content") or "").strip()
    message = _bounded_text(
        message,
        "Agent input",
        max_chars=MAX_AGENT_INPUT_CHARS,
        max_bytes=MAX_AGENT_INPUT_BYTES,
        required=True,
    )
    if len(message) > MAX_AGENT_INPUT_CHARS or len(message.encode("utf-8")) > MAX_AGENT_INPUT_BYTES:
        raise HTTPException(413, "Agent 输入内容过大，请控制在 32,000 字以内。")
    action = str(payload.get("action") or "")
    thread_id = str(payload.get("thread_id") or "")
    project_id = _account_project(account, str(payload.get("project_id") or ""))
    account_id = str(account["id"])
    series_id = str(payload.get("series_id") or "")
    template_id = str(payload.get("template_id") or "").strip()
    template: dict = {}
    if template_id:
        try:
            template = get_template(template_id, context)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if template.get("type") != "copy":
            raise HTTPException(400, "智能创作只能使用文案模板。")
        if not action:
            action = "write"
    should_charge = action != "forbidden_check"
    quote = quote_credits("copy_agent", message) if should_charge else None
    charge = _spend_credits(_account_id(request), quote, context) if quote else None
    completion_meta = {
        "credits": credit_receipt(charge, quote) if quote else {"enabled": _credits_enabled(), "charged": 0, "operation": "forbidden_check"}
    }

    def refund(exc: Exception) -> None:
        if quote:
            _refund_credits(credit_account, charge, quote, exc, context)

    try:
        result = agent_runtime.start_run(
            owner_id,
            thread_id,
            message,
            action=action,
            project_id=project_id,
            account_id=account_id,
            is_admin=is_admin,
            series_id=series_id,
            completion_meta=completion_meta,
            on_failure=refund,
            template=template,
        )
        return _sanitize_agent_run(result, is_admin)
    except AgentRuntimeBusyError as exc:
        refund(exc)
        raise HTTPException(429, str(exc)) from exc
    except Exception as exc:
        refund(exc)
        raise HTTPException(400, _safe_error_detail(exc, context, "智能创作未能开始，请检查输入或模型配置。")) from exc


@app.get("/api/agent/runs/{run_id}")
def agent_run_get(request: Request, run_id: str) -> dict:
    owner_id, _, is_admin, account = _account_identity(
        request,
        str(request.query_params.get("account_id") or ""),
        allow_archived=True,
    )
    run = _agent_value(lambda: agent_store.get_run(run_id, owner_id, str(account["id"])))
    return _sanitize_agent_run(run, is_admin)


@app.post("/api/agent/runs/{run_id}/retry")
def agent_run_retry(request: Request, run_id: str, payload: dict | None = None) -> dict:
    owner_id, _, _, account = _account_identity(request, str((payload or {}).get("account_id") or ""))
    previous = _agent_value(lambda: agent_store.get_run(run_id, owner_id, str(account["id"])))
    payload = payload or {}
    return agent_run_create(
        request,
        {
            "thread_id": previous["thread_id"],
            "message": str(payload.get("message") or previous.get("input_text") or ""),
            "action": str(payload.get("action") or previous.get("action") or ""),
            "project_id": str(payload.get("project_id") or ""),
            "account_id": str(account["id"]),
            "template_id": str(payload.get("template_id") or previous.get("template_id") or ""),
        },
    )


@app.get("/api/agent/runs/{run_id}/events")
def agent_run_events(
    request: Request,
    run_id: str,
    after: int = Query(0, ge=0, le=MAX_SSE_CURSOR),
) -> StreamingResponse:
    owner_id, _, is_admin, account = _account_identity(
        request,
        str(request.query_params.get("account_id") or ""),
        allow_archived=True,
    )
    after = _sse_cursor(after, request.headers.get("last-event-id", ""))
    _agent_value(lambda: agent_store.get_run(run_id, owner_id, str(account["id"])))
    return StreamingResponse(
        sse_event_stream(
            agent_store,
            run_id,
            owner_id,
            after=after,
            account_id=str(account["id"]),
            is_admin=is_admin,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/agent/runs/{run_id}/cancel")
def agent_run_cancel(request: Request, run_id: str) -> dict:
    owner_id, _, _, account = _account_identity(request, str(request.query_params.get("account_id") or ""))
    return _agent_value(lambda: agent_runtime.cancel_run(run_id, owner_id, str(account["id"])))


@app.get("/api/agent/artifacts")
def agent_artifacts(request: Request, thread_id: str = "") -> dict:
    owner_id, _, is_admin, account = _account_identity(
        request,
        str(request.query_params.get("account_id") or ""),
        allow_archived=True,
    )
    return {"items": _sanitize_agent_artifacts(agent_store.list_artifacts(owner_id, thread_id, str(account["id"])), is_admin)}


@app.get("/api/agent/memories")
def agent_memories(request: Request, query: str = "", project_id: str = "", account_id: str = "") -> dict:
    owner_id, _, _, account = _account_identity(request, account_id, allow_archived=True)
    active_project = _account_project(account, project_id)
    return {"items": agent_store.list_memories(owner_id, active_project, query, str(account["id"]))}


@app.post("/api/agent/memories")
def agent_memory_create(request: Request, payload: dict) -> dict:
    owner_id, _, is_admin, account = _account_identity(request, str(payload.get("account_id") or ""))
    project_id = _account_project(account, str(payload.get("project_id") or ""))
    scope = str(payload.get("scope") or "personal")
    if scope == "project" and not is_admin:
        raise HTTPException(403, "项目共享记忆只能由管理员创建。")
    return _agent_value(
        lambda: agent_store.add_memory(
            owner_id,
            str(payload.get("content") or ""),
            scope=scope,
            category=str(payload.get("category") or "manual"),
            project_id=project_id,
            source_type="manual",
            pinned=bool(payload.get("pinned")),
            confidence=1.0,
            account_id=str(account["id"]),
        )
    )


@app.post("/api/agent/memories/{memory_id}")
def agent_memory_update(request: Request, memory_id: str, payload: dict) -> dict:
    owner_id, _, is_admin, account = _account_identity(request, str(payload.get("account_id") or ""))
    project_id = _account_project(account, str(payload.get("project_id") or ""))
    return _agent_value(
        lambda: agent_store.update_memory(
            memory_id,
            owner_id,
            content=str(payload.get("content")) if "content" in payload else None,
            pinned=bool(payload.get("pinned")) if "pinned" in payload else None,
            project_id=project_id,
            is_admin=is_admin,
            account_id=str(account["id"]),
        )
    )


@app.post("/api/agent/memories/{memory_id}/delete")
def agent_memory_delete(request: Request, memory_id: str, payload: dict) -> dict:
    owner_id, _, is_admin, account = _account_identity(request, str(payload.get("account_id") or ""))
    project_id = _account_project(account, str(payload.get("project_id") or ""))
    if str(payload.get("confirm_text") or "") != "永久删除":
        raise HTTPException(400, "请输入“永久删除”完成第二次确认。")
    return _agent_value(
        lambda: agent_store.delete_memory(
            memory_id,
            owner_id,
            project_id,
            is_admin=is_admin,
            account_id=str(account["id"]),
        )
    )


@app.get("/api/agent/knowledge")
def agent_knowledge_status(request: Request) -> dict:
    require_admin_context(request) if public_mode() else _current_context(request)
    return agent_store.knowledge_status()


@app.post("/api/agent/knowledge/sync")
def agent_knowledge_sync(request: Request) -> dict:
    require_admin_context(request) if public_mode() else _current_context(request)
    return _agent_value(agent_store.sync_obsidian)


@app.get("/api/agent/knowledge/search")
def agent_knowledge_search(request: Request, query: str, limit: int = 8) -> dict:
    require_admin_context(request) if public_mode() else _current_context(request)
    return {"items": agent_store.search_knowledge(query, limit)}


@app.get("/api/agent/skills")
def agent_skills(request: Request) -> dict:
    if public_mode():
        require_admin_context(request)
    else:
        _current_context(request)
    return {"items": agent_store.list_skills()}


@app.get("/api/agent/presets")
def agent_presets(request: Request) -> dict:
    if public_mode():
        require_admin_context(request)
    else:
        _current_context(request)
    return {"items": agent_store.list_presets()}


@app.get("/api/preferences")
def user_preferences(request: Request) -> dict:
    owner_id, _, _ = _agent_identity(request)
    return agent_store.get_preferences(owner_id)


@app.post("/api/preferences")
def user_preferences_save(request: Request, payload: dict) -> dict:
    owner_id, _, _ = _agent_identity(request)
    preferences = payload.get("preferences") if isinstance(payload.get("preferences"), dict) else payload
    return agent_store.save_preferences(owner_id, preferences if isinstance(preferences, dict) else {})


@app.get("/api/content/items")
def content_items(request: Request, account_id: str = "") -> dict:
    owner_id, _, _, account = _account_identity(request, account_id, require_ready=True)
    return {"items": agent_store.list_content_items(owner_id, str(account["id"]))}


@app.get("/api/content/calibration/status")
def content_calibration_status(request: Request, account_id: str = "") -> dict:
    owner_id, _, is_admin, account = _account_identity(request, account_id, require_ready=True)
    result = agent_store.get_calibration_status(owner_id, str(account["id"]))
    if not is_admin:
        result.pop("skill_source_ref", None)
        rubric = result.get("rubric")
        if isinstance(rubric, dict):
            result["rubric"] = {key: rubric[key] for key in ("version", "status") if key in rubric}
    return result


@app.post("/api/content/import/analyze")
async def content_import_analyze(
    request: Request,
    file: UploadFile = File(...),
    mapping: str = Form(""),
    account_id: str = Form(""),
) -> dict:
    _account_identity(request, account_id, require_ready=True)
    data = await _read_upload_bytes(file, SUPPORTED_EXTENSIONS, "运营数据文件", min(max_upload_bytes("data"), 25 * 1024 * 1024))
    try:
        overrides = json.loads(mapping) if mapping else {}
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "字段映射格式不正确。") from exc
    return _agent_value(lambda: analyze_uploaded_file(file.filename or "upload", data, overrides if isinstance(overrides, dict) else {}))


@app.post("/api/content/import/commit")
async def content_import_commit(
    request: Request,
    file: UploadFile = File(...),
    mapping: str = Form(""),
    project_id: str = Form(""),
    account_id: str = Form(""),
) -> dict:
    owner_id, _, _, account = _account_identity(request, account_id, require_ready=True)
    active_project = _account_project(account, project_id)
    data = await _read_upload_bytes(file, SUPPORTED_EXTENSIONS, "运营数据文件", min(max_upload_bytes("data"), 25 * 1024 * 1024))
    try:
        overrides = json.loads(mapping) if mapping else {}
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "字段映射格式不正确。") from exc
    rows = _agent_value(
        lambda: normalize_uploaded_rows(
            file.filename or "upload",
            data,
            overrides if isinstance(overrides, dict) else {},
        )
    )
    result = _agent_value(
        lambda: agent_store.import_content_rows(
            owner_id,
            rows,
            file.filename or "数据导入",
            active_project,
            str(account["id"]),
        )
    )
    return {**result, "source_name": Path(file.filename or "数据导入").name}


@app.post("/api/content/items")
def content_item_create(request: Request, payload: dict) -> dict:
    owner_id, _, _, account = _account_identity(request, str(payload.get("account_id") or ""), require_ready=True)
    payload = {**payload, "account_id": str(account["id"]), "project_id": _account_project(account, str(payload.get("project_id") or ""))}
    return _agent_value(lambda: agent_store.create_content_item(owner_id, payload))


@app.get("/api/content/items/{item_id}")
def content_item_detail(request: Request, item_id: str) -> dict:
    owner_id, _, _, account = _account_identity(request, str(request.query_params.get("account_id") or ""), require_ready=True)
    return _agent_value(lambda: agent_store.get_content_item_detail(item_id, owner_id, str(account["id"])))


@app.patch("/api/content/items/{item_id}")
def content_item_update(request: Request, item_id: str, payload: dict) -> dict:
    owner_id, _, _, account = _account_identity(request, str(payload.get("account_id") or ""), require_ready=True)
    return _agent_value(lambda: agent_store.update_content_item(item_id, owner_id, payload, str(account["id"])))


@app.post("/api/content/items/{item_id}/status")
def content_item_status(request: Request, item_id: str, payload: dict) -> dict:
    owner_id, _, _, account = _account_identity(request, str(payload.get("account_id") or ""), require_ready=True)
    return _agent_value(
        lambda: agent_store.update_content_status(
            item_id,
            owner_id,
            str(payload.get("status") or "draft"),
            published_url=str(payload.get("published_url") or ""),
            published_at=str(payload.get("published_at") or ""),
            account_id=str(account["id"]),
        )
    )


@app.post("/api/content/items/{item_id}/predictions")
def content_prediction_create(request: Request, item_id: str, payload: dict) -> dict:
    owner_id, _, _, account = _account_identity(request, str(payload.get("account_id") or ""), require_ready=True)
    payload = {**payload, "account_id": str(account["id"])}
    return _agent_value(lambda: agent_store.create_prediction(item_id, owner_id, payload))


@app.get("/api/content/predictions")
def content_predictions(request: Request, content_id: str = "") -> dict:
    owner_id, _, _, account = _account_identity(request, str(request.query_params.get("account_id") or ""), require_ready=True)
    return {"items": _agent_value(lambda: agent_store.list_predictions(owner_id, content_id, str(account["id"]))) }


@app.post("/api/content/items/{item_id}/metrics")
def content_metrics_create(request: Request, item_id: str, payload: dict) -> dict:
    owner_id, _, _, account = _account_identity(request, str(payload.get("account_id") or ""), require_ready=True)
    metrics = dict(payload.get("metrics") or payload)
    metrics["account_id"] = str(account["id"])
    return _agent_value(lambda: agent_store.add_metrics(item_id, owner_id, metrics, str(payload.get("source") or "manual")))


@app.get("/api/content/metrics")
def content_metrics(request: Request, content_id: str = "") -> dict:
    owner_id, _, _, account = _account_identity(request, str(request.query_params.get("account_id") or ""), require_ready=True)
    return {"items": _agent_value(lambda: agent_store.list_metrics(owner_id, content_id, str(account["id"]))) }


@app.post("/api/content/items/{item_id}/retrospectives")
def content_retrospective_create(request: Request, item_id: str, payload: dict) -> dict:
    owner_id, _, _, account = _account_identity(request, str(payload.get("account_id") or ""), require_ready=True)
    return _agent_value(
        lambda: agent_store.create_retrospective(
            item_id,
            owner_id,
            str(payload.get("result_text") or ""),
            payload.get("learnings") if isinstance(payload.get("learnings"), list) else [],
            str(account["id"]),
        )
    )


@app.get("/api/content/retrospectives")
def content_retrospectives(request: Request, content_id: str = "") -> dict:
    owner_id, _, _, account = _account_identity(request, str(request.query_params.get("account_id") or ""), require_ready=True)
    return {"items": _agent_value(lambda: agent_store.list_retrospectives(owner_id, content_id, str(account["id"]))) }


@app.get("/api/content/rubrics")
def content_rubrics(request: Request) -> dict:
    if public_mode():
        require_admin_context(request)
    else:
        _current_context(request)
    return {"items": agent_store.list_rubrics()}


@app.post("/api/content/rubrics/{rubric_key}/versions")
def content_rubric_version_create(request: Request, rubric_key: str, payload: dict) -> dict:
    context = require_admin_context(request) if public_mode() else _current_context(request)
    settings = load_settings()
    reviewer_configured = bool(settings.get("review_model") or settings.get("review_model_name"))
    return _agent_value(lambda: agent_store.create_rubric_version(rubric_key, payload, reviewer_configured))


@app.get("/api/content/rubrics/{rubric_key}/versions/{version}/validation")
def content_rubric_validation(request: Request, rubric_key: str, version: int) -> dict:
    require_admin_context(request) if public_mode() else _current_context(request)
    return _agent_value(lambda: agent_store.get_rubric_validation(rubric_key, version))


@app.post("/api/audio/mix-preview")
def preview_audio_mix(
    request: Request,
    audio_filename: str = Form(...),
    music_enabled: bool = Form(False),
    music_file: str = Form(""),
    voice_volume: float = Form(1.0),
    music_volume: float = Form(0.45),
    auto_audio_mix: bool = Form(True),
    account_id: str = Form(""),
) -> JSONResponse:
    account = _account_id(request)
    context = _current_context(request)
    project, operating_account_id = _project_for_account_request(request, account_id, require_ready=True)
    quote = quote_credits("mix_preview")
    charge = _spend_credits(account, quote, context)
    try:
        def work() -> tuple[Path, Path, float]:
            audio_path = _cached_audio_path(audio_filename, request, project=project, operating_account_id=operating_account_id)
            music_path = _resolve_music_path(music_file, required=music_enabled, project=project) if music_enabled else None
            duration = min(max(audio_duration(audio_path), 3.0), 25.0)
            work_dir = TMP_DIR / "mix_preview" / uuid4().hex[:10]
            work_dir.mkdir(parents=True, exist_ok=True)
            mixed = prepare_final_audio(
                audio_path,
                work_dir,
                duration,
                voice_volume=voice_volume,
                music_path=music_path,
                music_volume=music_volume,
                auto_audio_mix=auto_audio_mix,
            )
            output = project.output_dir / f"yunyu_mix_preview_{uuid4().hex[:10]}.m4a"
            shutil.copy2(mixed, output)
            return output, audio_path, duration

        output, audio_path, duration = runtime_monitor.run_heavy_task(
            "mix_preview",
            "生成混音试听",
            _client_label(request),
            context,
            work,
            lambda result: result[0].name,
        )
    except HTTPException as exc:
        _refund_credits(account, charge, quote, exc, context)
        if _is_public_non_admin(context) and (int(exc.status_code or 500) >= 500 or _looks_like_server_path(exc.detail)):
            raise HTTPException(
                exc.status_code,
                _safe_error_detail(exc, context, "Audio mix preview failed. Please ask an administrator to check server logs."),
            ) from exc
        raise
    except Exception as exc:
        _refund_credits(account, charge, quote, exc, context)
        raise HTTPException(
            500,
            _safe_error_detail(exc, context, "Audio mix preview failed. Please ask an administrator to check server logs."),
        ) from exc
    _write_download_metadata(
        output,
        {
            "kind": "mix_preview",
            "summary": "混音试听",
            "output": str(output),
            "source_audio": str(audio_path),
            "credit_account_id": account,
            "user": _public_context(context),
            "user_id": str(context.get("sub") or ""),
            "username": str(context.get("username") or ""),
            "operating_account_id": operating_account_id,
            "project_id": project.project_id,
        },
    )
    download_url = f"/api/download/{output.name}" + (f"?account_id={operating_account_id}" if operating_account_id else "")
    return JSONResponse({
        "audio": output.name if _is_public_non_admin(context) else str(output),
        "audio_file": output.name,
        "download_url": download_url,
        "filename": output.name,
        "duration": duration,
        "size": output.stat().st_size,
        "credits": credit_receipt(charge, quote),
    })


@app.post("/api/generate")
def generate(
    request: Request,
    script: str = Form(...),
    account_id: str = Form(""),
    title: str = Form("云屿摄影"),
    brand: str = Form("云屿摄影"),
    voice_engine: str = Form("windows"),
    voice_profile: str = Form(""),
    voice_clone_mode: str = Form("voice"),
    audio_filename: str = Form(""),
    hook_duration: float = Form(4.0),
    hook_clip_duration: float = Form(0.5),
    body_clip_min_duration: float = Form(1.8),
    body_clip_max_duration: float = Form(3.2),
    asr_engine: str = Form(""),
    voice_volume: float = Form(1.0),
    music_enabled: bool | None = Form(None),
    music_file: str | None = Form(None),
    music_volume: float | None = Form(None),
    auto_audio_mix: bool | None = Form(None),
    outro_padding: float = Form(0.35),
    watermark_text: str = Form("云屿摄影"),
    watermark_position: str = Form("top_right"),
    subtitle_font_size: int = Form(68),
    subtitle_margin_v: int = Form(260),
) -> JSONResponse:
    _validate_script_text(script, "成片文案")
    context = _current_context(request)
    project, operating_account_id = _project_for_account_request(request, account_id, require_ready=True)
    meta = runtime_monitor.run_heavy_task(
        "video",
        "生成单条成片",
        _client_label(request),
        context,
        lambda: _generate_video_meta(
            script=script,
            title=title,
            brand=brand,
            voice_engine=voice_engine,
            voice_profile=voice_profile,
            voice_clone_mode=voice_clone_mode,
            audio_filename=audio_filename,
            hook_duration=hook_duration,
            hook_clip_duration=hook_clip_duration,
            body_clip_min_duration=body_clip_min_duration,
            body_clip_max_duration=body_clip_max_duration,
            asr_engine=asr_engine,
            voice_volume=voice_volume,
            music_enabled=music_enabled,
            music_file=music_file,
            music_volume=music_volume,
            auto_audio_mix=auto_audio_mix,
            outro_padding=outro_padding,
            watermark_text=watermark_text,
            watermark_position=watermark_position,
            subtitle_font_size=subtitle_font_size,
            subtitle_margin_v=subtitle_margin_v,
            credit_account_id=_account_id(request),
            user_context=context,
            project=project,
            operating_account_id=operating_account_id,
        ),
        lambda item: Path(str(item.get("output") or "")).name,
    )
    return JSONResponse(_sanitize_generation_meta_for_response(meta, context))


def _generate_video_meta(
    script: str,
    title: str,
    brand: str,
    voice_engine: str,
    voice_profile: str,
    voice_clone_mode: str,
    audio_filename: str,
    hook_duration: float,
    hook_clip_duration: float,
    body_clip_min_duration: float,
    body_clip_max_duration: float,
    asr_engine: str,
    voice_volume: float = 1.0,
    music_enabled: bool | None = None,
    music_file: str | None = None,
    music_volume: float | None = None,
    auto_audio_mix: bool | None = None,
    outro_padding: float = 0.35,
    watermark_text: str = "云屿摄影",
    watermark_position: str = "top_right",
    subtitle_font_size: int = 68,
    subtitle_margin_v: int = 260,
    credit_account_id: str = DEFAULT_ACCOUNT_ID,
    user_context: dict | None = None,
    project=None,
    operating_account_id: str = "",
    progress_callback: Callable[[str, str, dict | None], None] | None = None,
) -> dict:
    script = _validate_script_text(script, "成片文案")
    project = project or _project_paths()
    job_dir = TMP_DIR / "audio" / uuid4().hex[:10]
    job_dir.mkdir(parents=True, exist_ok=True)
    audio_path = _cached_audio_path(audio_filename, context=user_context, project=project, operating_account_id=operating_account_id) if audio_filename else job_dir / "voice.wav"
    audio_source = "cached" if audio_filename else "generated"
    quote_duration = audio_duration(audio_path) if audio_filename else 0.0
    quote = quote_credits(
        "video",
        script,
        voice_engine=voice_engine,
        voice_clone_mode=voice_clone_mode,
        audio_cached=bool(audio_filename),
        duration_seconds=quote_duration,
    )
    charge = _spend_credits(credit_account_id, quote, user_context)
    try:
        if progress_callback:
            progress_callback(
                "voice",
                "正在准备配音" if not audio_filename else "正在读取已选配音",
                {"source": audio_source, "engine": voice_engine},
            )
        if not audio_filename:
            synthesize(script, audio_path, voice_engine, voice_profile, voice_clone_mode)
            _assert_valid_audio(audio_path, "配音生成失败：没有得到有效音频。")
        settings = load_settings()
        selected_asr_engine = asr_engine or settings.get("asr_engine", "auto")
        if not settings.get("asr_enabled", True):
            selected_asr_engine = "disabled"
        categories_now = _scan_project_categories(project)
        available_categories = list(categories_now.keys())
        if progress_callback:
            progress_callback("timeline", "正在识别声音时间轴", {"asr_engine": selected_asr_engine})
        timeline = build_audio_timeline(audio_path, script, selected_asr_engine)
        if not timeline.segments:
            timeline.segments = split_script(script, max(audio_duration(audio_path), 3.0), available_categories)
        category_source = "keyword"
        category_message = "使用文件夹名称规则匹配素材分类。"
        if timeline.segments:
            if progress_callback:
                progress_callback("materials", "正在匹配素材与画面", {"categories": len(available_categories)})
            category_labels, category_message, category_source = classify_segments_with_api(
                [segment.__dict__ for segment in timeline.segments],
                available_categories,
            )
            if category_labels:
                for index, category_options in category_labels.items():
                    if 0 <= index < len(timeline.segments):
                        timeline.segments[index].category = category_options[0]
                        timeline.segments[index].fallback_categories = category_options[1:3]
            _constrain_segments_to_current_categories(timeline.segments, available_categories)
            category_message = _safe_category_message(category_message, category_source, user_context)
        summary, summary_source = summarize_script_with_local_ai(script)
        music_enabled_final, music_file_final, music_volume_final, auto_audio_mix_final = _resolve_music_options(
            settings,
            music_enabled,
            music_file,
            music_volume,
            auto_audio_mix,
        )
        music_path = _resolve_music_path(music_file_final, required=music_enabled_final, project=project) if music_enabled_final else None
        if progress_callback:
            progress_callback(
                "rendering",
                "正在渲染字幕、音乐和画面",
                {"segments": len(timeline.segments), "music_enabled": bool(music_path)},
            )
        meta = render_video(
            script,
            audio_path,
            title=title,
            brand=brand,
            hook_duration=hook_duration,
            hook_clip_duration=hook_clip_duration,
            body_clip_min_duration=body_clip_min_duration,
            body_clip_max_duration=body_clip_max_duration,
            timeline_segments=timeline.segments,
            timeline_source=timeline.source,
            timeline_message=timeline.message,
            category_source=category_source,
            category_message=category_message,
            output_summary=summary,
            summary_source=summary_source,
            voice_volume=voice_volume,
            music_path=music_path,
            music_volume=music_volume_final,
            auto_audio_mix=auto_audio_mix_final,
            outro_padding=outro_padding,
            watermark_text=watermark_text,
            watermark_position=watermark_position,
            subtitle_font_size=subtitle_font_size,
            subtitle_margin_v=subtitle_margin_v,
            material_categories=categories_now,
            output_dir=project.output_dir,
            finished_video_dir=project.finished_video_dir,
            metadata_extra={
                "project_id": project.project_id,
                "project_name": project.name,
                "project_library_root": str(project.library_root),
                "user": _public_context(user_context) if user_context else {},
                "user_id": str((user_context or {}).get("sub") or ""),
                "username": str((user_context or {}).get("username") or ""),
                "credit_account_id": credit_account_id,
                "operating_account_id": operating_account_id,
            },
        )
    except HTTPException as exc:
        _refund_credits(credit_account_id, charge, quote, exc, user_context)
        if _is_public_non_admin(user_context) and (int(exc.status_code or 500) >= 500 or _looks_like_server_path(exc.detail)):
            raise HTTPException(
                exc.status_code,
                _safe_error_detail(exc, user_context, "Video generation failed. Please ask an administrator to check server logs."),
            ) from exc
        raise
    except Exception as exc:
        _refund_credits(credit_account_id, charge, quote, exc, user_context)
        raise HTTPException(
            500,
            _safe_error_detail(exc, user_context, "Video generation failed. Please ask an administrator to check server logs."),
        ) from exc

    output_path = Path(meta["output"])
    meta["download_url"] = f"/api/download/{output_path.name}" + (f"?account_id={operating_account_id}" if operating_account_id else "")
    meta["audio_source"] = audio_source
    meta["credits"] = credit_receipt(charge, quote)
    meta["credit_account_id"] = credit_account_id
    return meta


def _account_id(request: Request | None = None, explicit: str = "") -> str:
    context = _current_context(request) if request is not None else None
    if request is not None and public_mode() and context and str(context.get("role") or "user") != "admin":
        own_account = normalize_account_id(str(context.get("credit_account_id") or "")) or DEFAULT_ACCOUNT_ID
        requested = normalize_account_id(str(explicit or request.headers.get("X-Yunyu-Account-Id") or ""))
        if requested and requested != own_account:
            raise HTTPException(403, "普通用户不能切换到其他积分账户。")
        return own_account
    raw = str(explicit or "").strip()
    if not raw and request is not None:
        raw = str(request.headers.get("X-Yunyu-Account-Id") or "").strip()
    if not raw and context:
        raw = str(context.get("credit_account_id") or "")
    account_id = normalize_account_id(raw) or DEFAULT_ACCOUNT_ID
    if request is not None and account_id != DEFAULT_ACCOUNT_ID and not (public_mode() and context and str(context.get("role") or "") == "admin"):
        api_key = str(request.headers.get("X-Yunyu-Api-Key") or "").strip()
        require_key = os.getenv("YUNYU_REQUIRE_ACCOUNT_API_KEY", "").strip().lower() in {"1", "true", "yes", "on"}
        if api_key and not CreditLedger().validate_api_key(account_id, api_key):
            raise HTTPException(403, "积分账户 API Key 不正确。")
        if require_key and not api_key:
            raise HTTPException(403, "当前服务要求提供积分账户 API Key。")
    return account_id


def _require_credits_admin(request: Request) -> None:
    context = require_admin_context(request)
    token = os.getenv("YUNYU_CREDITS_ADMIN_TOKEN", "").strip()
    if not token or context.get("type") in {"session", "bearer"}:
        return
    provided = str(request.headers.get("X-Yunyu-Admin-Token") or "").strip()
    if provided != token:
        raise HTTPException(403, "管理员积分 Token 不正确。")


def _bounded_text(
    value: str,
    label: str,
    *,
    max_chars: int = MAX_SCRIPT_INPUT_CHARS,
    max_bytes: int = MAX_SCRIPT_INPUT_BYTES,
    required: bool = False,
) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise HTTPException(400, f"{label}不能为空。")
    if len(text) > max_chars or len(text.encode("utf-8")) > max_bytes:
        raise HTTPException(413, f"{label}过大，请控制在 {max_chars:,} 字以内。")
    return text


def _sse_cursor(query_after: int, last_event_id: str) -> int:
    """Accept only a bounded numeric SSE cursor from an untrusted header."""
    header = str(last_event_id or "").strip()
    if not header:
        return query_after
    if len(header) > 8 or not header.isascii() or not header.isdigit():
        raise HTTPException(400, "Last-Event-ID 格式不正确。")
    cursor = int(header)
    if cursor > MAX_SSE_CURSOR:
        raise HTTPException(400, "Last-Event-ID 超出允许范围。")
    return max(query_after, cursor)


def _validate_script_text(value: str, label: str = "文案") -> str:
    return _bounded_text(value, label, required=True)


def _validate_script_items(value: object, label: str = "批量文案") -> list:
    items = [line.strip() for line in str(value).splitlines() if line.strip()] if isinstance(value, str) else value
    if not isinstance(items, list) or not items:
        raise HTTPException(400, f"{label}不能为空。")
    if len(items) > MAX_BATCH_SCRIPTS:
        raise HTTPException(413, f"{label}最多支持 {MAX_BATCH_SCRIPTS} 条。")
    non_empty = 0
    for index, item in enumerate(items):
        candidate = str(item.get("script") or "") if isinstance(item, dict) else str(item or "")
        if candidate.strip():
            non_empty += 1
            _validate_script_text(candidate, f"第 {index + 1} 条文案")
    if not non_empty:
        raise HTTPException(400, f"{label} must contain at least one non-empty script.")
    return items


def _current_context(request: Request | None) -> dict:
    if request is None:
        return local_admin_context()
    return auth_context(request) if public_mode() else local_admin_context()


def _agent_identity(request: Request) -> tuple[str, dict, bool]:
    context = _current_context(request)
    if not context:
        raise HTTPException(401, "请先登录。")
    owner_id = str(context.get("sub") or context.get("id") or context.get("username") or "local_admin").strip()
    is_admin = not public_mode() or str(context.get("role") or "") == "admin"
    return owner_id, context, is_admin


def _account_identity(
    request: Request,
    account_id: str = "",
    *,
    require_ready: bool = False,
    allow_archived: bool = False,
) -> tuple[str, dict, bool, dict]:
    owner_id, context, is_admin = _agent_identity(request)
    selected = str(account_id or "").strip()
    try:
        account = (
            agent_store.default_account(owner_id, is_admin=is_admin)
            if not selected
            else agent_store.get_account(selected, owner_id, is_admin=is_admin, include_archived=allow_archived)
        )
    except ValueError as exc:
        # Never turn an invalid, unauthorized, or archived account id into an
        # unhandled 500. The caller can decide whether archived reads are valid.
        raise HTTPException(404, "运营账号不存在、尚未授权或已归档。") from exc
    if not account:
        raise HTTPException(409, "请先创建一个运营账号，再开始使用内容运营功能。")
    if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
        try:
            account = agent_store.require_account_write(str(account["id"]), owner_id, is_admin=is_admin)
        except ValueError as exc:
            raise HTTPException(403, str(exc)) from exc
    if require_ready:
        try:
            agent_store.ensure_account_ready(str(account["id"]), owner_id, is_admin=is_admin)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    return owner_id, context, is_admin, account


def _account_write_identity(request: Request, account_id: str) -> tuple[str, dict, bool, dict]:
    """Resolve an operating account and reject read-only members before a write."""
    owner_id, context, is_admin = _agent_identity(request)
    try:
        account = agent_store.require_account_write(account_id, owner_id, is_admin=is_admin)
    except ValueError as exc:
        raise HTTPException(403, str(exc)) from exc
    return owner_id, context, is_admin, account


def _account_project(account: dict, requested: str = "") -> str:
    active = str(account.get("merchant_project_code") or _project_paths().project_id).strip()[:80] or "yunyu"
    if active not in registered_project_ids():
        raise HTTPException(409, "Operating account is bound to an unregistered project.")
    requested = str(requested or "").strip()
    if requested and requested != active:
        raise HTTPException(403, "当前运营账号不能访问其他商家项目的数据。")
    return active


def _project_for_account_request(
    request: Request,
    account_id: str = "",
    *,
    require_ready: bool = False,
) -> tuple[object, str]:
    selected = str(account_id or "").strip()
    if selected:
        _, _, _, account = _account_identity(request, selected, require_ready=require_ready)
    else:
        if not public_mode():
            return _project_paths(), ""
        # Never fall back to the default customer project for a user without a
        # bound operating account. The old compatibility branch exposed the
        # administrator's media library to every authenticated user.
        _, _, _, account = _account_identity(request, require_ready=require_ready)
    project_id = _account_project(account)
    _, _, is_admin = _agent_identity(request)
    # Materialize the per-account roots eagerly so every downstream upload
    # check and writer sees an existing, non-symlinked directory.
    project = ensure_project_dirs(project_id)
    scoped = _account_scoped_project(project, str(account["id"]), admin=is_admin)
    if scoped is not project:
        for path in (
            scoped.library_root,
            scoped.video_library_dir,
            scoped.music_library_dir,
            scoped.output_dir,
            scoped.finished_video_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
    return scoped, str(account["id"])


def _agent_value(operation):
    try:
        return operation()
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _project_paths():
    return ensure_project_dirs()


def _account_scoped_project(project, operating_account_id: str, *, admin: bool = False):
    """Return a per-account view of a shared project's writable media roots.

    Administrators keep the project-wide library. Public members can use one or
    more operating accounts inside the same merchant project, so a project-only
    directory would expose another member's uploads. The account id is a stable
    server-generated identifier and is used only after the membership check in
    ``_account_identity`` has succeeded.
    """
    if admin or not public_mode() or not operating_account_id:
        return project
    project_id = str(getattr(project, "project_id", ""))
    if not project_id:
        return project
    account_token = "".join(ch for ch in str(operating_account_id) if ch.isalnum() or ch in {"-", "_"})[:80]
    if not account_token or account_token != str(operating_account_id):
        raise HTTPException(403, "运营账号标识无效。")
    return ProjectPaths(
        project_id=project_id,
        name=str(project.name),
        library_root=Path(project.library_root) / "运营账号" / account_token,
        video_library_dir=Path(project.video_library_dir) / "运营账号" / account_token,
        music_library_dir=Path(project.music_library_dir) / "运营账号" / account_token,
        output_dir=Path(project.output_dir) / "运营账号" / account_token,
        finished_video_dir=Path(project.finished_video_dir) / "运营账号" / account_token,
    )


def _scan_project_categories(project=None) -> dict[str, list[str]]:
    project = project or _project_paths()
    try:
        return scan_categories(project.video_library_dir)
    except TypeError:
        return scan_categories()


def _scan_project_images(project=None) -> dict[str, list[str]]:
    project = project or _project_paths()
    return scan_image_categories(project.video_library_dir)


def _scan_project_music(project=None) -> dict:
    project = project or _project_paths()
    try:
        return scan_music_library(project.music_library_dir)
    except TypeError:
        return scan_music_library()


def _open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _client_label(request: Request) -> str:
    # When proxy headers are enabled, Uvicorn has already normalized
    # request.client only for configured --forwarded-allow-ips peers.
    return request.client.host if request.client else "unknown"


def _public_context(context: dict | None) -> dict:
    context = context or {}
    return {
        "id": str(context.get("sub") or context.get("id") or context.get("username") or ""),
        "username": str(context.get("username") or ""),
        "display_name": str(context.get("display_name") or context.get("username") or ""),
        "role": str(context.get("role") or "user"),
        "status": str(context.get("status") or "active"),
        "must_change_password": bool(context.get("must_change_password") or False),
        "credit_account_id": normalize_account_id(str(context.get("credit_account_id") or "")) or DEFAULT_ACCOUNT_ID,
    }


def _is_public_non_admin(context: dict | None) -> bool:
    return public_mode() and str((context or {}).get("role") or "") != "admin"


def _projects_with_usage() -> dict:
    data = list_projects()
    counts = agent_store.project_account_counts()
    for project in data.get("projects", []):
        if not isinstance(project, dict):
            continue
        account_count = int(counts.get(str(project.get("id") or ""), 0))
        project["account_count"] = account_count
        project["can_delete"] = account_count == 0 and len(data.get("projects", [])) > 1
    return data


def _sanitize_projects_for_response(data: dict, context: dict | None) -> dict:
    if not _is_public_non_admin(context):
        return data
    safe = dict(data or {})
    safe["paths"] = {
        "project_id": str((data.get("paths") or {}).get("project_id") or safe.get("active_project_id") or ""),
        "name": str((data.get("paths") or {}).get("name") or (data.get("active_project") or {}).get("name") or ""),
        "library_root": "",
        "video_library_dir": "",
        "music_library_dir": "",
        "output_dir": "",
        "finished_video_dir": "",
    }
    safe["projects"] = [
        {"id": str(project.get("id") or ""), "name": str(project.get("name") or "")}
        for project in data.get("projects", [])
    ]
    active = data.get("active_project") if isinstance(data.get("active_project"), dict) else {}
    safe["active_project"] = {"id": str(active.get("id") or ""), "name": str(active.get("name") or "")}
    safe["server_paths_visible"] = False
    return safe


def _safe_error_detail(exc: Exception, context: dict | None, public_message: str) -> str:
    if not _is_public_non_admin(context):
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        return str(detail)
    if isinstance(exc, HTTPException) and int(exc.status_code or 500) < 500:
        detail = str(exc.detail)
        return public_message if _looks_like_server_path(detail) else detail
    return public_message


def _safe_category_message(message: str, source: str, context: dict | None) -> str:
    text = str(message or "")
    if not _is_public_non_admin(context):
        return text
    if source in {"llm_local_fallback", "llm_api_fallback"} or _looks_like_internal_detail(text):
        return "AI 分类暂不可用，已使用文件夹名称规则补齐。"
    return text


def _sanitize_local_model_status_for_response(status: dict, context: dict | None) -> dict:
    safe = dict(status or {})
    if not _is_public_non_admin(context):
        return safe
    running = bool(safe.get("running"))
    reachable = bool(safe.get("reachable") or running)
    model_installed = bool(safe.get("model_installed"))
    ok = bool(safe.get("ok") and reachable)
    safe["ok"] = ok
    safe["api_base"] = ""
    if ok:
        safe["message"] = "本地模型可用。"
    elif running and not model_installed:
        safe["message"] = "本地模型服务已启动，但当前模型还不可用。"
    elif running:
        safe["message"] = "本地模型已启动，但模型列表读取失败，请让管理员检查配置。"
    else:
        safe["message"] = "本地模型暂不可用，请让管理员检查服务器配置。"
    return safe


def _looks_like_server_path(value: object) -> bool:
    text = str(value or "").replace("\\", "/")
    return ":/" in text or text.startswith("/") or str(Path.cwd()).replace("\\", "/") in text


def _looks_like_internal_detail(value: object) -> bool:
    text = str(value or "")
    lowered = text.lower()
    return (
        _looks_like_server_path(text)
        or "http://" in lowered
        or "https://" in lowered
        or "localhost" in lowered
        or "127.0.0.1" in lowered
        or "traceback" in lowered
        or "client error" in lowered
        or "connection" in lowered
        or "max retries" in lowered
    )


def _sanitize_settings_for_response(settings: dict, context: dict | None) -> dict:
    if not _is_public_non_admin(context):
        settings["server_paths_visible"] = True
        return settings
    safe = dict(settings)
    safe["material_library_dir"] = ""
    safe["music_library_dir"] = ""
    safe["server_paths_visible"] = False
    return safe


def _startup_environment_check(context: dict | None) -> dict:
    checks: list[dict] = []

    def add_check(key: str, label: str, ok: bool, message: str, *, required: bool = True) -> None:
        checks.append({
            "key": key,
            "label": label,
            "status": "pass" if ok else ("fail" if required else "warn"),
            "required": required,
            "message": message,
        })

    add_check("backend", "后端服务", True, "后端服务已响应。")

    users = UserStore().list_users()
    has_admin = any(user.get("role") == "admin" and user.get("status") == "active" for user in users)
    auth_ok = (not public_mode()) or has_admin
    add_check(
        "accounts",
        "账号体系",
        auth_ok,
        "管理员账号已就绪；用户账号可由管理员在用户管理里创建。" if auth_ok else "没有可用管理员账号，请先在主电脑启动局域网服务完成管理员账号初始化。",
    )

    project = _project_paths()
    expose_paths = not public_mode() or str((context or {}).get("role") or "") == "admin"
    path_checks = [
        ("project_root", "项目资料库", project.library_root),
        ("video_library", "素材库目录", project.video_library_dir),
        ("music_library", "音乐库目录", project.music_library_dir),
        ("output_dir", "过程输出目录", project.output_dir),
        ("finished_dir", "成片库目录", project.finished_video_dir),
    ]
    for key, label, path in path_checks:
        ok, message = _check_writable_dir(path, expose_path=expose_paths)
        add_check(key, label, ok, message)

    try:
        ffmpeg_path = ffmpeg_exe()
        add_check("ffmpeg", "FFmpeg", bool(ffmpeg_path), f"FFmpeg 可用：{Path(ffmpeg_path).name}")
    except Exception as exc:
        add_check("ffmpeg", "FFmpeg", False, f"FFmpeg 不可用：{exc}")

    hardware = collect_hardware_report().to_dict()
    add_check("python", "Python 运行环境", bool(hardware.get("python_ok")), "Python 可用。" if hardware.get("python_ok") else "未在 PATH 检测到 Python；主服务仍在运行，但建议管理员检查环境。", required=False)
    add_check("node", "Node / 打包工具", bool(hardware.get("node_ok")), "Node 可用。" if hardware.get("node_ok") else "未检测到 Node；不影响用户使用，打包更新时需要管理员处理。", required=False)
    add_check("git", "Git", bool(hardware.get("git_ok")), "Git 可用。" if hardware.get("git_ok") else "未检测到 Git；不影响用户使用，版本维护时需要管理员处理。", required=False)
    add_check(
        "gpu",
        "显卡与显存",
        bool(hardware.get("nvidia_smi")) or (float(hardware.get("vram_gb") or 0) >= 6),
        f"CPU：{hardware.get('cpu') or 'unknown'}；内存：{hardware.get('memory_gb') or 'unknown'}GB；GPU：{hardware.get('gpu') or 'unknown'}；显存：{hardware.get('vram_gb') or 'unknown'}GB。",
        required=False,
    )

    try:
        voice_status = voxcpm_model_status()
        add_check("voice_clone", "VoxCPM2 声音克隆", bool(voice_status.get("ok")), str(voice_status.get("message") or ""), required=False)
    except Exception as exc:
        add_check("voice_clone", "VoxCPM2 声音克隆", False, f"声音克隆检测失败：{exc}", required=False)

    try:
        cloud_voice = doubao_voice_status()
        add_check(
            "doubao_voice",
            "豆包云端声音复刻",
            bool(cloud_voice.get("configured")),
            str(cloud_voice.get("message") or ""),
            required=False,
        )
    except Exception as exc:
        add_check("doubao_voice", "豆包云端声音复刻", False, f"豆包语音配置检测失败：{exc}", required=False)

    required_ok = all(item["status"] != "fail" for item in checks if item["required"])
    detail_allowed = not _is_public_non_admin(context)
    if detail_allowed:
        visible_checks = checks
    else:
        visible_checks = [
            {
                "key": item["key"],
                "label": item["label"],
                "status": item["status"],
                "required": item["required"],
                "message": (
                    "可用"
                    if item["status"] == "pass"
                    else "需要管理员处理"
                    if item["status"] == "fail"
                    else "可选能力未启用"
                ),
            }
            for item in checks
        ]
    passed = sum(1 for item in visible_checks if item["status"] == "pass")
    attention = len(visible_checks) - passed
    return {
        "ok": required_ok,
        "required_ok": required_ok,
        "public_mode": public_mode(),
        "authenticated": True if not public_mode() else bool(context),
        "user": _public_context(context) if context else None,
        "checks": visible_checks,
        "check_count": len(visible_checks),
        "passed_count": passed,
        "attention_count": attention,
        "details_available": detail_allowed,
        "summary": "启动前检测通过，可以进入工作台。" if required_ok else "启动前检测未通过，请先处理失败项。",
    }


def _check_writable_dir(path: Path, *, expose_path: bool) -> tuple[bool, str]:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".yunyu_startup_check_{uuid4().hex}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True, f"可读写：{path}" if expose_path else "目录可读写。"
    except Exception as exc:
        if expose_path:
            return False, f"不可写：{path}；{exc}"
        return False, "目录不可写，请让管理员检查主电脑资料库和输出目录权限。"


def _sanitize_voice_profiles_for_response(profiles: list[dict], context: dict | None) -> list[dict]:
    if not _is_public_non_admin(context):
        return profiles
    safe_profiles: list[dict] = []
    for profile in profiles:
        safe_profiles.append(
            {
                "name": str(profile.get("name") or ""),
                "display_name": str(profile.get("display_name") or profile.get("name") or ""),
                "engine": str(profile.get("engine") or ""),
                "status": str(profile.get("status") or ""),
                "available": bool(profile.get("available")),
                "availability_reason": str(profile.get("availability_reason") or ""),
                "preview_url": str(profile.get("preview_url") or ""),
                "transcript": str(profile.get("transcript") or ""),
                "audio_label": "saved reference",
            }
        )
    return safe_profiles


def _voice_profile_catalog(*, include_pending: bool = False) -> list[dict]:
    voxcpm_ready = bool(voxcpm_model_status().get("ok"))
    catalog: list[dict] = []
    for raw in list_voice_profiles():
        profile = dict(raw)
        name = str(profile.get("name") or "").strip()
        reference = voice_reference_path(name) or Path("__invalid_voice_profile__")
        reference_ready = reference.is_file() and reference.suffix.lower() in AUDIO_EXTS
        doubao = doubao_voice_status(name)
        if reference_ready and doubao.get("ok"):
            engine, reason = "doubao", "豆包云端声音已就绪。"
        elif reference_ready and voxcpm_ready:
            engine, reason = "voxcpm", "本机 VoxCPM2 已就绪。"
        elif not reference_ready:
            engine, reason = "", "缺少真实参考音频。"
        else:
            engine, reason = "", "声音样本存在，但当前没有可用合成引擎。"
        available = bool(engine)
        if not available and not include_pending:
            continue
        profile.update(
            {
                "display_name": str(profile.get("display_name") or name),
                "engine": engine,
                "status": "ready" if available else "pending",
                "available": available,
                "availability_reason": reason,
                "preview_url": f"/api/voices/{name}/preview" if reference_ready else "",
            }
        )
        catalog.append(profile)
    return catalog


def _sanitize_categories_for_response(categories: dict[str, list[str]], context: dict | None) -> dict[str, list[str]]:
    if not _is_public_non_admin(context):
        return categories
    return {
        category: [f"clip_{index + 1}" for index, _path in enumerate(paths)]
        for category, paths in categories.items()
    }


def _sanitize_music_library_for_response(music: dict, context: dict | None) -> dict:
    if not _is_public_non_admin(context):
        return music
    return {
        "root": "",
        "server_paths_visible": False,
        "files": [{"name": str(item.get("name") or "")} for item in music.get("files", []) if item.get("name")],
    }


def _sanitize_background_music_for_response(background_music: dict) -> dict:
    safe = dict(background_music or {})
    music_path = str(safe.get("path") or "")
    if music_path and not safe.get("file"):
        safe["file"] = Path(music_path).name
    safe.pop("path", None)
    return safe


def _sanitize_history_record_for_response(record: dict, context: dict | None) -> dict:
    if not _is_public_non_admin(context):
        return record
    safe = dict(record)
    output_file = str(safe.get("output_file") or Path(str(safe.get("output") or "")).name)
    safe["output_file"] = output_file
    safe["output"] = output_file
    safe.pop("metadata", None)
    safe["music_file"] = str(safe.get("music_file") or Path(str(safe.get("music") or "")).name)
    safe["music"] = safe["music_file"]
    safe["background_music"] = _sanitize_background_music_for_response(
        safe.get("background_music") if isinstance(safe.get("background_music"), dict) else {}
    )
    return safe


def _publishing_video_options(context: dict | None, project, operating_account_id: str = "") -> list[dict]:
    options: list[dict] = []
    for path in sorted(project.output_dir.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not _can_view_history_record(context or {}, data, operating_account_id):
            continue
        output = Path(str(data.get("output", "")))
        if not output.exists() or output.suffix.lower() != ".mp4":
            continue
        options.append(
            {
                "file": output.name,
                "summary": str(data.get("summary") or output.stem),
                "created_at": str(data.get("created_at") or ""),
                "download_url": f"/api/download/{output.name}"
                + (f"?account_id={operating_account_id}" if operating_account_id else ""),
                "duration": data.get("duration"),
            }
        )
        if len(options) >= 100:
            break
    return options


def _sanitize_generation_meta_for_response(meta: dict, context: dict | None) -> dict:
    safe = dict(meta)
    output_file = _basename(str(meta.get("output") or ""))
    audio_file = _basename(str(meta.get("audio") or ""))
    music_file = _basename(str(meta.get("music") or ""))
    if output_file:
        safe["output_file"] = output_file
    if audio_file:
        safe["audio_file"] = audio_file
    if music_file:
        safe["music_file"] = music_file
    if not _is_public_non_admin(context):
        return safe
    safe["output"] = output_file
    safe["audio"] = audio_file
    safe["music"] = music_file
    safe.pop("source_videos", None)
    safe["background_music"] = _sanitize_background_music_for_response(
        safe.get("background_music") if isinstance(safe.get("background_music"), dict) else {}
    )
    return safe


def _basename(value: str) -> str:
    raw = str(value or "").strip()
    return Path(raw).name if raw else ""


def _operator_name(request: Request) -> str:
    context = _current_context(request)
    return str(context.get("username") or context.get("sub") or "local_admin")[:60]


def _can_view_history_record(context: dict, data: dict, operating_account_id: str = "") -> bool:
    context = context or {}
    if str(context.get("role") or "") == "admin":
        return True
    record_user = data.get("user") if isinstance(data.get("user"), dict) else {}
    record_user_id = str(data.get("user_id") or record_user.get("id") or "")
    own_user_id = str(context.get("sub") or context.get("id") or "")
    if record_user_id:
        if record_user_id != own_user_id:
            return False
    else:
        record_username = str(data.get("username") or record_user.get("username") or "")
        own_username = str(context.get("username") or "")
        if not record_username or record_username != own_username:
            return False
    if operating_account_id:
        record_account_id = str(data.get("operating_account_id") or "")
        if record_account_id != operating_account_id:
            return False
    return True


def _credits_enabled() -> bool:
    return bool(load_settings().get("credits_enabled", True))


def _spend_credits(account_id: str, quote, user_context: dict | None = None) -> dict | None:
    if not _credits_enabled():
        return None
    metadata = dict(getattr(quote, "details", {}) or {})
    if user_context:
        metadata.update(_credit_actor_metadata(user_context))
    try:
        return CreditLedger().spend(
            quote.amount,
            quote.operation,
            quote.label,
            account_id=account_id,
            metadata=metadata,
        )
    except InsufficientCreditsError as exc:
        raise HTTPException(402, exc.to_detail()) from exc
    except CreditError as exc:
        raise HTTPException(400, str(exc)) from exc


def _refund_credits(account_id: str, charge: dict | None, quote, exc: Exception, user_context: dict | None = None) -> None:
    if not charge:
        return
    try:
        if _is_public_non_admin(user_context):
            exc = HTTPException(500, _safe_error_detail(exc, user_context, "任务失败，已自动退回积分。"))
        metadata = {"related_transaction_id": charge.get("transaction", {}).get("id", "")}
        if user_context:
            metadata.update(_credit_actor_metadata(user_context))
        CreditLedger().refund(
            quote.amount,
            quote.operation,
            f"任务失败自动退回：{_error_summary(exc)}",
            account_id=account_id,
            metadata=metadata,
        )
    except Exception:
        pass


def _error_summary(exc: Exception) -> str:
    if isinstance(exc, HTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            return str(detail.get("message") or detail)[:120]
        return str(detail)[:120]
    return str(exc)[:120]


def _credit_actor_metadata(context: dict) -> dict:
    return {
        "user_id": str(context.get("sub") or context.get("id") or "")[:64],
        "username": str(context.get("username") or "")[:64],
        "user_role": str(context.get("role") or "")[:20],
    }


def _constrain_segments_to_current_categories(segments: list, available_categories: list[str]) -> None:
    category_set = set(available_categories)
    for segment in segments:
        segment.fallback_categories = [category for category in segment.fallback_categories if category in category_set]
        if segment.category not in category_set:
            segment.category = pick_category(segment.text, available_categories)


def _resolve_music_options(
    settings: dict,
    music_enabled: bool | None,
    music_file: str | None,
    music_volume: float | None,
    auto_audio_mix: bool | None,
) -> tuple[bool, str, float, bool]:
    enabled = bool(settings.get("music_enabled", False)) if music_enabled is None else bool(music_enabled)
    file_name = str(settings.get("music_file") or "") if music_file is None else str(music_file or "")
    volume = _optional_float(settings.get("music_volume"), 0.45) if music_volume is None else _optional_float(music_volume, 0.45)
    volume = max(0.0, min(volume, 1.5))
    auto_mix = bool(settings.get("auto_audio_mix", True)) if auto_audio_mix is None else bool(auto_audio_mix)
    return enabled and volume > 0, file_name, volume, auto_mix


def _resolve_music_path(name_or_path: str, required: bool = False, project=None) -> Path | None:
    project = project or _project_paths()
    raw = str(name_or_path or "").strip()
    if not raw:
        files = _scan_project_music(project).get("files", [])
        if files:
            return Path(files[0]["path"])
        if required:
            raise HTTPException(400, "已开启背景音乐，但音乐库里没有可用音频。请先放入 mp3/wav/m4a，或取消勾选背景音乐。")
        return None
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = project.music_library_dir / candidate.name
    resolved = safe_file(candidate, project.music_library_dir, AUDIO_EXTS)
    if not resolved:
        raise HTTPException(400, "没有找到可用的背景音乐文件。")
    return resolved


@app.post("/api/batch/generate")
def batch_generate(request: Request, payload: dict) -> dict:
    require_admin_context(request)
    scripts = payload.get("scripts") or []
    topic = str(payload.get("topic") or "").strip()
    topic = _bounded_text(topic, "Batch topic", max_chars=8_000, max_bytes=32 * 1024)
    count = int(payload.get("count") or 0)
    prompt = str(payload.get("prompt") or "").strip()
    prompt = _bounded_text(prompt, "Batch prompt", max_chars=16_000, max_bytes=64 * 1024)
    script_agent = str(payload.get("script_agent") or "").strip()
    context = _current_context(request)
    account = _account_id(request, str(payload.get("account_id") or ""))
    project, operating_account_id = _project_for_account_request(
        request,
        str(payload.get("operating_account_id") or ""),
        require_ready=True,
    )
    script_credit_receipts: list[dict] = []
    if not scripts and topic:
        try:
            scripts, script_credit_receipts = _generate_batch_scripts(
                topic,
                prompt,
                max(1, min(count or 3, 20)),
                script_agent,
                account,
                context,
            )
        except Exception as exc:
            raise HTTPException(
                400,
                _safe_error_detail(exc, context, "批量文案生成失败，请让管理员检查模型或第三方 API 配置。"),
            ) from exc
    if isinstance(scripts, str):
        scripts = [line.strip() for line in scripts.splitlines() if line.strip()]
    if not isinstance(scripts, list) or not scripts:
        raise HTTPException(400, "批量文案不能为空。")
    _validate_script_items(scripts)
    options = payload.get("options") if isinstance(payload.get("options"), dict) else {}
    results = []
    for index, item in enumerate(scripts):
        if isinstance(item, dict):
            script = str(item.get("script") or "").strip()
            title = str(item.get("title") or options.get("title") or f"批量视频 {index + 1}")
            brand = str(item.get("brand") or options.get("brand") or "云屿摄影")
        else:
            script = str(item).strip()
            title = str(options.get("title") or f"批量视频 {index + 1}")
            brand = str(options.get("brand") or "云屿摄影")
        if not script:
            results.append({"index": index, "ok": False, "error": "文案为空。"})
            continue
        try:
            meta = runtime_monitor.run_heavy_task(
                "batch_video",
                f"批量生成第 {index + 1} 条成片",
                _client_label(request),
                context,
                lambda script=script, title=title, brand=brand: _generate_video_meta(
                    script=script,
                    title=title,
                    brand=brand,
                    voice_engine=str(options.get("voice_engine") or "windows"),
                    voice_profile=str(options.get("voice_profile") or ""),
                    voice_clone_mode=str(options.get("voice_clone_mode") or "voice"),
                    audio_filename="",
                    hook_duration=float(options.get("hook_duration") or 4.0),
                    hook_clip_duration=float(options.get("hook_clip_duration") or 0.5),
                    body_clip_min_duration=float(options.get("body_clip_min_duration") or 1.8),
                    body_clip_max_duration=float(options.get("body_clip_max_duration") or 3.2),
                    asr_engine=str(options.get("asr_engine") or ""),
                    voice_volume=float(options.get("voice_volume") or 1.0),
                    music_enabled=_optional_bool(options.get("music_enabled")) if "music_enabled" in options else None,
                    music_file=str(options.get("music_file") or "") if "music_file" in options else None,
                    music_volume=_optional_float(options.get("music_volume")) if "music_volume" in options else None,
                    auto_audio_mix=_optional_bool(options.get("auto_audio_mix")) if "auto_audio_mix" in options else None,
                    outro_padding=float(options.get("outro_padding") or 0.35),
                    watermark_text=str(options.get("watermark_text") or "云屿摄影"),
                    watermark_position=str(options.get("watermark_position") or "top_right"),
                    subtitle_font_size=int(options.get("subtitle_font_size") or 68),
                    subtitle_margin_v=int(options.get("subtitle_margin_v") or 260),
                    credit_account_id=account,
                    user_context=context,
                    project=project,
                    operating_account_id=operating_account_id,
                ),
                lambda item: Path(str(item.get("output") or "")).name,
            )
            visible_meta = _sanitize_generation_meta_for_response(meta, context)
            results.append({
                "index": index,
                "ok": True,
                "script": script,
                "output": visible_meta.get("output", ""),
                "output_file": visible_meta.get("output_file", ""),
                "download_url": visible_meta.get("download_url", ""),
                "timeline_source": visible_meta.get("timeline_source", ""),
                "category_source": visible_meta.get("category_source", ""),
                "music": visible_meta.get("music", ""),
                "music_file": visible_meta.get("music_file", ""),
                "music_mix_status": visible_meta.get("music_mix_status", ""),
                "background_music": visible_meta.get("background_music", {}),
                "credits": visible_meta.get("credits"),
            })
        except Exception as exc:
            detail = _safe_error_detail(exc, context, "Batch item generation failed. Please ask an administrator to check server logs.")
            results.append({"index": index, "ok": False, "script": script, "error": str(detail)})
    batch_id = uuid4().hex[:10]
    video_credits = sum(int((item.get("credits") or {}).get("charged") or 0) for item in results if item.get("ok"))
    script_credits = sum(int(item.get("charged") or 0) for item in script_credit_receipts)
    report = {
        "batch_id": batch_id,
        "results": results,
        "script_generation_credits": script_credit_receipts,
        "credits": {"charged": script_credits + video_credits, "script": script_credits, "video": video_credits, "account_id": account},
        "credit_account_id": account,
        "project_id": project.project_id,
        "project_name": project.name,
        "user": _public_context(context),
        "user_id": str(context.get("sub") or ""),
        "username": str(context.get("username") or ""),
        "operating_account_id": operating_account_id,
    }
    report_path = project.output_dir / f"batch_{batch_id}.json"
    _atomic_write_json(report_path, report)
    visible_report = report_path.name if _is_public_non_admin(context) else str(report_path)
    return {"batch_id": batch_id, "report": visible_report, "report_file": report_path.name, "results": results, "credits": report["credits"]}


def _generate_batch_scripts(
    topic: str,
    prompt: str,
    count: int,
    script_agent: str = "",
    account_id: str = DEFAULT_ACCOUNT_ID,
    user_context: dict | None = None,
) -> tuple[list[str], list[dict]]:
    generated: list[str] = []
    receipts: list[dict] = []
    charges: list[tuple[dict, object]] = []
    for index in range(count):
        item_prompt = (
            f"{prompt}\n\n请生成第 {index + 1} 条，角度要和前面不同。"
            if prompt else f"请生成第 {index + 1} 条，角度要和前面不同。"
        )
        quote = quote_credits("script", topic)
        charge = _spend_credits(account_id, quote, user_context)
        try:
            generated_text = generate_script_with_api(topic, item_prompt, script_agent).strip()
            if generated_text:
                _validate_script_text(generated_text, f"第 {index + 1} 条生成文案")
            generated.append(generated_text)
            if charge:
                charges.append((charge, quote))
                receipts.append(credit_receipt(charge, quote))
        except Exception as exc:
            _refund_credits(account_id, charge, quote, exc, user_context)
            for previous_charge, previous_quote in reversed(charges):
                _refund_credits(account_id, previous_charge, previous_quote, exc, user_context)
            raise
    return [script for script in generated if script], receipts


def _optional_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _optional_float(value, fallback: float | None = None) -> float | None:
    if value is None or value == "":
        return fallback
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _cached_audio_path(filename: str, request: Request | None = None, context: dict | None = None, project=None, operating_account_id: str = "") -> Path:
    safe_name = Path(filename).name
    if not safe_name.startswith("yunyu_voice_") or Path(safe_name).suffix.lower() != ".wav":
        raise HTTPException(400, "只能复用本软件生成的试听 WAV 音频。")
    project = project or _project_paths()
    path = safe_file(project.output_dir / safe_name, project.output_dir, {".wav"})
    if not path:
        raise HTTPException(400, "要复用的试听音频不存在，请重新生成音频。")
    if public_mode():
        active_context = context or _current_context(request)
        if not _can_access_download_path(active_context, path, operating_account_id=operating_account_id):
            raise HTTPException(403, "不能复用其他用户的试听音频。")
    _assert_valid_audio(path, "要复用的试听音频无效，请重新生成音频。")
    return path


def _assert_valid_audio(path: Path, message: str) -> None:
    if not path.exists() or path.stat().st_size <= 1024 or audio_duration(path) <= 0.2:
        raise RuntimeError(message)


CACHE_SCOPES = {
    "runtime_tmp": "运行临时缓存",
    "test_audio": "试听音频 WAV",
    "metadata": "生成记录 JSON",
    "old_root_videos": "旧位置测试视频",
    "python_cache": "Python 运行缓存",
}


@app.get("/api/cache")
def cache_summary(request: Request) -> dict:
    require_admin_context(request)
    return {"scopes": {key: {"label": label, **_cache_scope_summary(key)} for key, label in CACHE_SCOPES.items()}}


@app.post("/api/cache/clear")
def clear_cache(request: Request, payload: dict) -> dict:
    require_admin_context(request)
    scopes = payload.get("scopes") or []
    confirm_text = str(payload.get("confirm_text") or "").strip()
    if confirm_text != "永久删除":
        raise HTTPException(400, "清理缓存需要输入“永久删除”二次确认。")
    if not isinstance(scopes, list) or not scopes:
        raise HTTPException(400, "请至少选择一个缓存范围。")
    result: dict[str, dict] = {}
    for scope in scopes:
        scope_name = str(scope)
        if scope_name not in CACHE_SCOPES:
            continue
        files = _cache_scope_files(scope_name)
        deleted_files = 0
        deleted_bytes = 0
        for path in files:
            try:
                if path.is_file():
                    deleted_bytes += path.stat().st_size
                    path.unlink()
                    deleted_files += 1
                elif path.is_dir():
                    deleted_bytes += _path_size(path)
                    shutil.rmtree(path)
                    deleted_files += 1
            except FileNotFoundError:
                continue
        _ensure_runtime_dirs()
        result[scope_name] = {"deleted_files": deleted_files, "deleted_bytes": deleted_bytes}
    return {"deleted": result, "summary": cache_summary(request)}


def _cache_scope_summary(scope: str) -> dict:
    files = _cache_scope_files(scope)
    return {"files": len(files), "bytes": sum(_path_size(path) for path in files)}


def _cache_scope_files(scope: str) -> list[Path]:
    project = _project_paths()
    if scope == "runtime_tmp":
        return [path for path in TMP_DIR.iterdir()] if TMP_DIR.exists() else []
    if scope == "test_audio":
        files = list(project.output_dir.glob("yunyu_voice_*.wav"))
        files.extend(project.output_dir.glob("yunyu_voice_*.wav.json"))
        files.extend(project.output_dir.glob("yunyu_mix_preview_*.m4a"))
        files.extend(project.output_dir.glob("yunyu_mix_preview_*.m4a.json"))
        return sorted(files)
    if scope == "metadata":
        return sorted(path for path in project.output_dir.glob("*.json") if path.name.startswith(("yunyu_shortvideo_", "20")))
    if scope == "old_root_videos":
        return sorted(project.output_dir.glob("yunyu_shortvideo_*.mp4"))
    if scope == "python_cache":
        return [path for root in (WEB_DIR.parent / "src", WEB_DIR.parent / "scripts") for path in root.rglob("__pycache__") if path.is_dir()]
    return []


def _path_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    if path.is_dir():
        return sum(child.stat().st_size for child in path.rglob("*") if child.is_file())
    return 0


def _ensure_runtime_dirs() -> None:
    ensure_dirs()
    ensure_project_dirs()
    ensure_default_material_dirs()


def _write_download_metadata(path: Path, metadata: dict) -> None:
    sidecar = path.with_name(f"{path.name}.json")
    _atomic_write_json(sidecar, metadata)


def _atomic_write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _download_metadata_paths(path: Path, project=None) -> list[Path]:
    project = project or _project_paths()
    paths = [path.with_name(f"{path.name}.json")]
    try:
        if path.resolve().parent == project.finished_video_dir.resolve():
            paths.append(project.output_dir / f"{path.stem}.json")
        else:
            paths.append(path.with_suffix(".json"))
    except OSError:
        paths.append(path.with_suffix(".json"))
    unique: list[Path] = []
    for item in paths:
        if item not in unique:
            unique.append(item)
    return unique


def _download_metadata(path: Path, project=None) -> dict:
    for item in _download_metadata_paths(path, project):
        safe_item = safe_file(item, Path(item).parent, {".json"})
        if not safe_item:
            continue
        try:
            data = json.loads(safe_item.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict):
            return data
    return {}


def _can_access_download_path(context: dict | None, path: Path, *, operating_account_id: str = "", project=None) -> bool:
    if not public_mode():
        return True
    context = context or {}
    if str(context.get("role") or "") == "admin":
        return True
    metadata = _download_metadata(path, project)
    if not metadata:
        return False
    return _can_view_history_record(context, metadata, operating_account_id)


@app.get("/api/download/{filename}")
def download(request: Request, filename: str, account_id: str = "") -> FileResponse:
    safe_name = Path(filename).name
    suffix = Path(safe_name).suffix.lower()
    if safe_name != filename or safe_name in {"", ".", ".."}:
        raise HTTPException(400, "文件名不合法。")
    if suffix not in DOWNLOAD_EXTS:
        raise HTTPException(404, "文件不存在。")
    project, operating_account_id = _project_for_account_request(request, account_id, require_ready=True)
    path = safe_file(project.finished_video_dir / safe_name, project.finished_video_dir, DOWNLOAD_EXTS)
    if not path:
        path = safe_file(project.output_dir / safe_name, project.output_dir, DOWNLOAD_EXTS)
    if not path:
        raise HTTPException(404, "文件不存在。")
    if not _can_access_download_path(
        _current_context(request),
        path,
        operating_account_id=operating_account_id,
        project=project,
    ):
        raise HTTPException(403, "没有权限下载这个文件。")
    return FileResponse(str(path), filename=safe_name)


def _login_html(next_path: str = "/app", username: str = "", error_message: str = "", request: Request | None = None) -> str:
    escaped_next = escape(next_path, quote=True)
    escaped_username = escape(username, quote=True)
    escaped_error = escape(error_message)
    escaped_csrf = escape(csrf_token_for_request(request) if request is not None else "", quote=True)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>登录 - 云屿短视频工厂</title>
  <style>
    :root {{ --bg:#f3f3ef; --surface:#fff; --fg:#20201e; --muted:#686862; --border:#d7d7d1; --accent:#b63b30; --accent-hover:#982f27; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; min-height:100dvh; display:grid; place-items:center; padding:16px; font:14px/1.5 "Microsoft YaHei","PingFang SC",system-ui,-apple-system,sans-serif; background:var(--bg); color:var(--fg); }}
    main {{ width:min(420px,100%); background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:clamp(22px,5vw,32px); box-shadow:0 8px 30px rgba(30,30,28,.06); }}
    h1 {{ margin:0 0 20px; font-size:22px; font-weight:760; letter-spacing:-.02em; }}
    label {{ display:block; margin:14px 0 5px; color:var(--muted); font-size:12px; font-weight:600; }}
    input {{ width:100%; border:1px solid #b5b5ae; border-radius:8px; padding:10px 12px; background:#fff; color:var(--fg); font-size:14px; outline:none; }}
    input:focus {{ border-color:var(--accent); box-shadow:0 0 0 3px rgba(182,59,48,.09); }}
    button {{ width:100%; margin-top:18px; border:1px solid var(--accent); border-radius:8px; padding:11px 14px; background:var(--accent); color:#fff; font-size:14px; font-weight:700; cursor:pointer; }}
    button:hover {{ background:var(--accent-hover); border-color:var(--accent-hover); }}
    p {{ margin:14px 0 0; color:var(--muted); font-size:12px; line-height:1.65; }}
    .login-error {{ margin:0 0 14px; padding:10px 12px; border:1px solid #e7b9b3; border-radius:8px; color:#852c24; background:#fff5f3; font-size:12px; line-height:1.6; }}
    a.download-cta {{ display:flex; flex-direction:column; gap:3px; margin-top:14px; padding:11px 12px; border:1px solid #cfe0d5; border-radius:8px; color:#104a35; background:#f3f8f4; text-decoration:none; }}
    a.download-cta strong {{ font-size:12px; }}
    a.download-cta span {{ color:var(--muted); font-size:10px; }}
    a.home-link {{ display:inline-flex; min-height:40px; align-items:center; margin-top:8px; color:#536166; font-size:11px; text-decoration:none; }}
    a.home-link:hover {{ color:#c65f42; }}
    .remember-login {{ display:flex; align-items:center; gap:8px; line-height:1.6; cursor:pointer; }}
    .remember-login input {{ width:auto; accent-color:#185d43; }}
  </style>
</head>
<body>
  <main>
    <h1>云屿短视频工厂</h1>
    {f'<p class="login-error" role="alert" aria-live="assertive">{escaped_error}</p>' if escaped_error else ''}
    <form method="post" action="/login">
      <input type="hidden" name="next" value="{escaped_next}" />
      <input type="hidden" name="csrf_token" value="{escaped_csrf}" />
      <label for="username">用户名</label>
      <input id="username" name="username" value="{escaped_username}" autocomplete="username" autocapitalize="none" spellcheck="false" autofocus required />
      <label for="password">密码</label>
      <input id="password" name="password" type="password" autocomplete="current-password" required />
      <label class="remember-login"><input id="remember" name="remember" type="checkbox" value="1" />记住账号，30 天内保持登录（个人电脑）</label>
      <button type="submit">登录</button>
    </form>
    <p>还没有账号？<a href="/register">查看邮箱注册说明</a></p>
    <p>如果暂时没有收到验证码，请联系管理员开通账号；也可以先<a href="/download">下载 Windows 客户端</a>了解产品。</p>
    <p>使用注册邮箱或已开通的账号登录。登录失败会在上方显示具体提示。</p>
    <a class="download-cta" href="/download"><strong>下载 Windows 桌面客户端</strong><span>查看版本、安装步骤和文件校验信息</span></a>
    <a class="home-link" href="/">← 返回官网首页</a>
  </main>
  <script src="/web/login.js" defer></script>
</body>
</html>"""


async def _read_upload_bytes(file: UploadFile, allowed_exts: set[str], label: str, max_bytes: int) -> bytes:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in allowed_exts:
        raise HTTPException(400, f"{label}格式不支持。")
    total = 0
    chunks: list[bytes] = []
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(413, f"{label}超过大小限制：{max_bytes // 1024 // 1024}MB。")
        chunks.append(chunk)
    if total <= 0:
        raise HTTPException(400, f"{label}为空。")
    return b"".join(chunks)


async def _save_upload_file(
    file: UploadFile,
    target: Path,
    allowed_exts: set[str],
    label: str,
    max_bytes: int,
    root: Path,
) -> None:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in allowed_exts:
        raise HTTPException(400, f"{label}格式不支持。")
    safe_parent = safe_directory(target.parent, root)
    if not safe_parent:
        raise HTTPException(400, f"{label}保存目录不在允许范围内。")
    safe_parent.mkdir(parents=True, exist_ok=True)
    target = safe_parent / target.name
    if target.is_symlink() or (target.exists() and not safe_file(target, root, allowed_exts)):
        raise HTTPException(400, f"{label}目标文件不可用。")
    total = 0
    temporary = safe_parent / f".{target.stem}.{uuid4().hex}{suffix}.upload"
    try:
        with temporary.open("xb") as output:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(413, f"{label}超过大小限制：{max_bytes // 1024 // 1024}MB。")
                output.write(chunk)
        if total <= 0:
            raise HTTPException(400, f"{label}为空。")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _safe_upload_filename(filename: str, fallback_stem: str, suffix: str) -> str:
    stem = "".join(ch for ch in Path(filename).stem.strip() if ch not in '\\/:*?"<>|').strip()
    stem = (stem or fallback_stem)[:60]
    return f"{stem}_{uuid4().hex[:8]}{suffix}"


def _ensure_desktop_feature_allowed(request: Request) -> None:
    if desktop_features_allowed():
        return
    context = auth_context(request) if public_mode() else local_admin_context()
    if not context:
        raise HTTPException(401, "未登录，请先访问 /login。")
    allow_server_open = os.getenv("YUNYU_ALLOW_LOCAL_SERVER_OPEN", "").strip().lower() in {"1", "true", "yes", "on"}
    if allow_server_open:
        return
    raise HTTPException(403, "当前部署已禁用打开服务器本机文件夹。请通过服务器文件管理或共享资料库路径操作素材。")


if __name__ == "__main__":
    import uvicorn

    os.chdir(Path(__file__).resolve().parents[2])
    proxy_headers = trusted_proxy_headers_enabled()
    trusted_proxy_ips = os.getenv("YUNYU_TRUSTED_PROXY_IPS", "").strip()
    if proxy_headers and not trusted_proxy_ips:
        raise RuntimeError("YUNYU_TRUST_PROXY_HEADERS requires YUNYU_TRUSTED_PROXY_IPS.")
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8877,
        proxy_headers=proxy_headers,
        forwarded_allow_ips=trusted_proxy_ips if proxy_headers else "",
    )
