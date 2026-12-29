"""Loopback FastAPI service for the 云屿剪辑台 backend."""

from __future__ import annotations

import hashlib
import hmac
import os
import platform
import re
import subprocess
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
from functools import lru_cache
from mimetypes import guess_type
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated, Literal, Self
from uuid import uuid4

from PIL import Image
from fastapi import Body, Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from . import __version__
from .workspaces import Registry, Mismatch
from .concat_bridge import ConcatBridge
from .concat_install import describe_concat, install_concat
from .config import SettingsStore, default_data_dir, managed_directory, pick_folder, save_upload, upload_filename
from .copy_drafts import build_draft_router
from .copy_endpoints import LlmEndpointPublic, build_endpoint_router, list_endpoints
from .copy_reference import build_reference_router
from .copywriter import build_engine_router
from .consent import ConsentViolation, validate_consent
from .db import Conflict, Database
from .dialogue import MissingMedia, OfflineMedia, UnusableAudio, online_source, require_online
from .indexer import AssetLibrary
from .jobs import JobManager, JobStatus, JobUnavailable, JobFailure
from .admission import batch
from .v21_schema import ApplySelection, CommitBatch, NumberConfirmation, PlanSelection, PreviewBatch, SourceChange, SourceInput, UndoBatch
from .timeline import EmphasisRange
from .v21_schema import AdmissionPreview, AdmissionResult, UndoResult, PackagePlan, PackageDiff, Preflight
from .consent import references
from .learning import edit_clip, review_candidates, review_counts, save_feedback
from .matcher import InvalidEdit, ProjectDirector, check_locks
from .models import MODEL_POOL
from .processes import media_binary, media_versions, tool_environment
from .renderer import FPS, Renderer, dialogue_file, timed_widgets
from .storage import StorageBusy, StorageClearRequest, StorageClearResult, StorageManager, StorageStatus, storage_process_lock
from .talking_head import PlanRequest, PlanResult, plan_talking_head
from .taxonomy import create_domain, delete_domain, taxonomy_tree
from .timeline import (
    ID_PATTERN, SUBTITLE_THEMES, BrollCover, Identifier, KeepSpan, MotionWidget, TimelineSpec, UserLock, VisualCut, WordToken,
    beat_file, bgm_path, project_directory, project_guard,
)
from .triage import Triage
from .voice_router import build_voice_router
from .voices import VoiceCenter


_EXPORT_SLOT = BoundedSemaphore(1)
ROOT = Path(__file__).resolve().parents[2]
_BGM_SUFFIXES = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
_SERVICE = {"service": "yunyu-cut-studio-api", "version": __version__, "docs": "/docs"}
_LOCAL_ORIGIN = r"http://(?:localhost|127\.0\.0\.1)(?::\d{1,5})?"


def _file_responses(*types: str, ranged: bool = True) -> dict:
    content = {media_type: {"schema": {"type": "string", "format": "binary"}} for media_type in types}
    responses = {200: {"content": content}}
    if ranged:
        responses[206] = {"description": "请求的部分内容", "content": content}
        responses[304] = {"description": "ETag 仍有效"}
    return responses


class StudioAPI(FastAPI):
    """Describe conditional IPC authentication and middleware errors for generated clients."""

    def openapi(self) -> dict:
        if self.openapi_schema is not None:
            return self.openapi_schema
        schema = super().openapi()
        components = schema["components"]
        # Keep the old input type available to generated clients while the
        # output model additionally exposes the read-only emphasis projection.
        components["schemas"]["WordToken"] = {"$ref": "#/components/schemas/WordToken-Input"}
        # The exception handler omits raw input and the validation message to avoid disclosing secrets.
        validation = components["schemas"]["ValidationError"]
        validation["properties"] = {key: validation["properties"][key] for key in ("loc", "type")}
        validation["required"] = ["loc", "type"]
        components.setdefault("securitySchemes", {})["YunyuToken"] = {
            "type": "apiKey", "in": "header", "name": "X-Yunyu-Token",
            "description": "仅当服务配置 YUNYU_IPC_TOKEN 时必填，含媒体和 SSE 请求。健康检查除外。",
        }
        components["schemas"]["StudioError"] = {
            "type": "object", "required": ["detail"], "properties": {
                "code": {"enum": ["WORKSPACE_MISMATCH", "CONSENT_VIOLATION", "MEDIA_NOT_FOUND", "MEDIA_OFFLINE_TRANSIENT"]},
                "detail": {"type": "string"},
            },
        }
        error = {"$ref": "#/components/schemas/StudioError"}
        responses = components.setdefault("responses", {})
        for code, message in {
            401: "缺少本机令牌或鉴权失败", 404: "资源不存在或 MEDIA_NOT_FOUND",
            409: "工程版本冲突、锁冲突或存储繁忙", 422: "参数、音轨或授权校验失败，授权错误为 CONSENT_VIOLATION",
            503: "资源暂时不可用，源片离线时为 MEDIA_OFFLINE_TRANSIENT",
        }.items():
            body = {"anyOf": [error, {"$ref": "#/components/schemas/HTTPValidationError"}]} if code == 422 else error
            responses[f"Studio{code}"] = {"description": message, "content": {"application/json": {"schema": body}}}
        schema["security"] = [{"YunyuToken": []}, {}]
        for path, methods in schema["paths"].items():
            for operation in methods.values():
                if not path.startswith("/api/") or path == "/api/health":
                    operation["security"] = []
                    continue
                if not (path == "/api/workspaces" and operation.get("operationId", "").startswith("workspaces_")):
                    operation.setdefault("parameters", []).extend([
                        {"name": name, "in": "header", "required": False,
                         "description": "2.1 必填。仅未启用其他空间的旧客户端可省略。",
                         "schema": {"type": "string", **({"enum": ["2.1"]} if name == "X-Studio-Contract" else {})}}
                        for name in ("X-Workspace-Id", "X-Studio-Contract")
                    ])
                errors = operation["responses"]
                errors["401"] = {"$ref": "#/components/responses/Studio401"}
                if path.startswith(("/api/projects/", "/api/clips/")):
                    for code in (404, 409, 422, 503):
                        errors[str(code)] = {"$ref": f"#/components/responses/Studio{code}"}
        return schema


class HealthResponse(BaseModel):
    canvas_schema: int | None = 1 if os.environ.get("YY_CANVAS_LAB") == "1" else None
    ok: bool
    version: str
    arch: str
    videotoolbox: bool
    ffmpeg_version: str | None
    ffprobe_version: str | None
    nonfree_warning: bool
    concat: dict


class RootCreate(BaseModel):
    path: str = Field(min_length=1)
    label: str | None = Field(default=None, max_length=200)
    enabled: bool = True
    allow_api: bool = False


class RootPatch(BaseModel):
    label: str | None = Field(default=None, max_length=200)
    enabled: bool | None = None
    allow_api: bool | None = None


class MountedRoot(BaseModel):
    id: str
    path: str
    label: str
    enabled: bool
    allow_api: bool
    online: bool
    default_domain: str | None
    default_tags: list[str]
    unmatched_policy: Literal["include", "pending"]
    pending_count: int


class DomainCreate(BaseModel):
    label: str = Field(min_length=1)
    keywords: list[str] = Field(default_factory=list)


class TaxonomyTag(BaseModel):
    name: str
    aliases: list[str]


class TaxonomyDomain(BaseModel):
    id: str
    label: str
    builtin: bool
    keywords: list[str]
    tags: list[TaxonomyTag]


class BootstrapResponse(BaseModel):
    config: dict
    taxonomy: list[TaxonomyDomain]
    subtitle_themes: dict
    voices: list[dict]
    voice_endpoints: list[dict]
    llm_endpoints: list[LlmEndpointPublic]
    bgm: list[str]
    roots: list[MountedRoot]
    review_counts: dict


class TriageSessionCreate(BaseModel):
    path: str | None = Field(default=None, min_length=1)
    root_id: Identifier | None = None

    @model_validator(mode="after")
    def ensure_one(self) -> Self:
        if (self.path is None) == (self.root_id is None):
            raise ValueError("须在 path 与 root_id 中填写一项")
        return self


class TriageRuleInput(BaseModel):
    rel_path: str = Field(min_length=1)
    entry_type: Literal["dir", "file"]
    action: Literal["include", "exclude", "pending"]
    domain_group: str | None = None
    tags: list[str] = Field(default_factory=list)


class TriageCommit(BaseModel):
    label: str | None = Field(default=None, max_length=200)
    default_domain: str | None = None
    default_tags: list[str] = Field(default_factory=list)
    unmatched_policy: Literal["include", "pending"]
    rules: list[TriageRuleInput]
    auto_scan: bool


class TriageTrash(BaseModel):
    rel_paths: list[str] = Field(min_length=1)
    mode: Literal["macos_trash", "quarantine"]


class TriageVolume(BaseModel):
    fs_type: str
    is_local: bool
    trash_supported: bool
    recommended_delete_mode: Literal["macos_trash", "quarantine"]


class TriageSummary(BaseModel):
    directories: int
    files: int
    include: int
    exclude: int
    pending: int


class TriageSession(BaseModel):
    identity: str
    session_id: str
    root_id: str | None
    path: str
    label: str
    default_domain: str | None
    default_tags: list[str]
    unmatched_policy: Literal["include", "pending"]
    volume: TriageVolume
    summary: TriageSummary


class TriageRule(TriageRuleInput):
    id: str
    root_id: str
    updated_at: str


class TriageEntry(BaseModel):
    rel_path: str
    name: str
    entry_type: Literal["dir", "file"]
    media_type: Literal["image", "video"] | None
    media_count: int
    media_count_capped: bool
    is_container: bool
    action: Literal["include", "exclude", "pending"]
    confidence: str
    reason: str
    suggested_domain: str | None
    suggested_domain_label: str | None
    rule: TriageRule | None
    in_use_by_projects: list[str]


class TriageEntries(BaseModel):
    rel_path: str
    auto_expanded_path: str | None
    entries: list[TriageEntry]


class TriageCommitResult(BaseModel):
    root_id: str
    job_id: str | None = None


class TriageSample(BaseModel):
    rel_path: str
    name: str
    media_type: Literal["image", "video"]
    thumb_url: str
    stream_url: str


class TriageMoved(BaseModel):
    rel_path: str
    destination: str | None


class TriageBlocked(BaseModel):
    rel_path: str
    in_use_by_projects: list[str]


class TriageFailed(BaseModel):
    rel_path: str
    error: str


class TriageTrashResult(BaseModel):
    moved: list[TriageMoved]
    blocked: list[TriageBlocked]
    failed: list[TriageFailed]


class TriageRevealResult(BaseModel):
    path: str


class ScanRequest(BaseModel):
    root_id: Identifier | None = None
    pause: bool = False


class AudioStream(BaseModel):
    index: int = Field(description="原文件的流编号")
    audio_stream_index: int = Field(description="从 0 起算的音轨序号，创建口播工程时使用此值")
    codec: str
    channels: int
    sample_rate: int
    start_pts_sec: float
    av_offset_sec: float
    duration: float | None


class ClipResponse(BaseModel):
    # Preserve the existing fields, including score on semantic searches.
    model_config = ConfigDict(extra="allow")
    id: str
    media_role: Literal["aroll_video", "broll_video", "kenburns_photo", "overlay_sticker"]
    event_id: str | None
    publish_consent: Literal["unknown", "approved", "denied"]
    contains_minor: bool
    minor_guardian_consent: Literal["na", "unknown", "approved"]
    redacted_asset_hash: str | None
    avg_fps: float | None = None
    r_fps: float | None = None
    is_vfr: bool | None = None
    start_pts_sec: float | None = None
    color_transfer: str | None = None
    is_hdr: bool | None = None
    audio_streams: list[AudioStream] | None = None


class ProposalPreview(BaseModel):
    preview_digest: Identifier
    diff: PackageDiff
    skipped: list[str]
    timeline: TimelineSpec


class AppliedProposal(BaseModel):
    history_group_id: Identifier
    diff: PackageDiff
    skipped: list[str]
    timeline: TimelineSpec


class Candidate(BaseModel):
    clip: ClipResponse
    reasons: list[str]


class CandidatePage(BaseModel):
    items: list[Candidate]
    next_cursor: str | None
    current_reason: str | None


class ClipTags(BaseModel):
    event_id: str | None = Field(default=None, min_length=1, max_length=128)
    publish_consent: Literal["unknown", "approved", "denied"] | None = None
    contains_minor: bool | None = None
    minor_guardian_consent: Literal["na", "unknown", "approved"] | None = None
    redacted_asset_hash: str | None = Field(default=None, max_length=256)
    tags: dict[str, Literal["confirmed", "rejected"]] = Field(default_factory=dict, max_length=100)
    media_role: Literal["aroll_video", "broll_video", "kenburns_photo", "overlay_sticker"] | None = None


class ReviewDecision(BaseModel):
    clip_id: Identifier
    tag: str = Field(min_length=1, max_length=128)
    state: Literal["confirmed", "rejected"]


class ReviewRequest(BaseModel):
    decisions: list[ReviewDecision] = Field(min_length=1, max_length=1000)


class RevealRequest(BaseModel):
    clip_id: Identifier | None = None
    project_id: Identifier | None = None
    folder: Literal["data", "models", "bgm", "projects"] | None = None

    @model_validator(mode="after")
    def ensure_one(self) -> Self:
        if sum(value is not None for value in (self.clip_id, self.project_id, self.folder)) != 1:
            raise ValueError("须在 clip_id、project_id 和 folder 中填写一项")
        return self


class ProjectCreate(BaseModel):
    event_id: str | None = Field(default=None, min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=40000)
    voice_profile_id: Identifier
    bgm_file: str | None = None
    pause: bool = False


class WidgetPreview(BaseModel):
    widget_id: Identifier
    canvas_width: int
    canvas_height: int
    start_f: int | None
    end_f: int | None
    png_url: str
    baked_tilt_and_shadow: Literal[True] = True


class BeatChange(BaseModel):
    words: list[WordToken] | None = Field(default=None, max_length=3000)
    audio_version: Identifier | None = None
    beat_id: Identifier
    text: str | None = Field(default=None, min_length=1, max_length=3000)
    pause_after: float | None = Field(default=None, ge=0, le=30)
    subtitle_style: Literal["01", "02", "03"] | None = None
    aroll_clip: VisualCut | None = None
    cuts: list[VisualCut] | None = Field(default=None, max_length=50)
    widgets: list[MotionWidget] | None = Field(default=None, max_length=35)


class TalkingHeadCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=256)
    aroll_clip_id: Identifier | None = None
    aroll_sources: list[SourceInput] | None = Field(default=None, min_length=1, max_length=128)
    asynchronous: bool = Field(default=False, alias="async", strict=True)
    allow_workspace_broll: bool = False
    auto_trim_silences: bool = False
    allow_duplicate_sources: bool = False

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        if bool(self.aroll_clip_id) == bool(self.aroll_sources) or bool(self.aroll_sources) != self.asynchronous:
            raise ValueError("单源同步与新建异步请求互斥")
        if self.aroll_sources and "audio_stream_index" in self.model_fields_set:
            raise ValueError("新版需逐源选择音轨")
        return self

    audio_stream_index: int = Field(default=0, ge=0, strict=True)
    reference_script: str | None = Field(default=None, max_length=40000)
    event_id: str | None = Field(default=None, min_length=1, max_length=128)


class WordEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    word_id: Identifier
    display_text: str = Field(max_length=1000)


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_revision: int | None = Field(default=None, ge=0, strict=True, description="原片口播工程必填，传当前 revision")
    source_order: list[Identifier] | None = None
    widgets: list[MotionWidget] | None = None
    emphasis_ranges: list[EmphasisRange] | None = None
    number_confirmations: list[NumberConfirmation] | None = None
    mix_preset: Literal["original", "broadcast"] | None = None
    keep_spans: list[KeepSpan] | None = Field(default=None, min_length=1, max_length=2000)
    covers: list[BrollCover] | None = Field(default=None, max_length=500)
    words: list[WordEdit] | None = Field(default=None, max_length=50000)
    user_locks: list[UserLock] | None = Field(default=None, max_length=50000)
    event_id: str | None = Field(default=None, min_length=1, max_length=128)
    voice_profile_id: Identifier | None = None
    title: str | None = Field(default=None, min_length=1, max_length=256)
    base_mode: Literal["voice_beats", "talking_head_aroll"] | None = None
    beats: list[BeatChange] | None = None
    beat_order: list[Identifier] | None = None
    bgm_file: str | None = None
    bgm_volume: float | None = Field(default=None, ge=0, le=2)
    bgm_ducking: bool | None = None
    subtitle_theme: Literal["classic", "blackgold", "warm", "cyan", "pink", "green", "red", "mono"] | None = None
    subtitle_font_size: int | None = Field(default=None, ge=18, le=160)
    subtitle_y_percent: int | None = Field(default=None, ge=5, le=96)


class TextInput(BaseModel):
    text: str = Field(min_length=1, max_length=3000)


class BeatCreate(TextInput):
    widgets: list[MotionWidget] | None = Field(default=None, max_length=35)
    after_beat_id: Identifier | None = None


class JobAccepted(BaseModel):
    job_id: str


class MediaConversion(BaseModel):
    clip_id: Identifier
    operation: Literal["HDR_TO_SDR_BT709", "VFR_TO_CFR_30"]
    color_transfer: str


class RenderResult(BaseModel):
    model_config = ConfigDict(extra="allow")
    url: str
    path: str
    revision: int
    frames: int
    fps: int
    width: int
    height: int
    encoder: str
    video_duration: float
    audio_duration: float
    duration_delta: float
    downgrade_report: list[MediaConversion]


class JobSnapshot(BaseModel):
    id: str
    kind: str
    status: JobStatus
    progress: dict
    result: RenderResult | dict | None
    error: str | None
    event_id: int


class BgmList(BaseModel):
    bgm: list[str]


class BgmUpload(BgmList):
    name: str


class ImportedFiles(BaseModel):
    root: dict
    clips: list[ClipResponse]


@lru_cache(maxsize=1)
def _videotoolbox(binary: str) -> bool:
    try:
        cmd = subprocess.run(
            [binary, "-hide_banner", "-encoders"], env=tool_environment(),
            capture_output=True, text=True, timeout=4, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return "h264_videotoolbox" in cmd.stdout


def _media(
    request: Request, path: Path, *, media_type: str | None = None, filename: str | None = None,
) -> Response:
    stat = path.stat()
    etag = '"' + hashlib.blake2s(
        f"{stat.st_ino}:{stat.st_dev}:{stat.st_size}:{stat.st_mtime_ns}".encode(), digest_size=12,
    ).hexdigest() + '"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=0, must-revalidate"}
    candidates = request.headers.get("if-none-match", "").split(",")
    if any(value.strip().removeprefix("W/") in {"*", etag} for value in candidates):
        return Response(status_code=304, headers=headers)
    return FileResponse(path, headers=headers, stat_result=stat, media_type=media_type, filename=filename)


def _options_files(data_dir: Path) -> list[str]:
    folder = data_dir / "bgm"
    if not folder.is_dir() or folder.is_symlink():
        return []
    names = []
    for path in folder.iterdir():
        if path.is_symlink() or not path.is_file():
            continue
        try:
            names.append(upload_filename(path.name, _BGM_SUFFIXES))
        except ValueError:
            continue
    return sorted(names)


def _bgm_file(data_dir: Path, name: str) -> Path:
    try:
        path = managed_directory(data_dir, "bgm") / upload_filename(name, _BGM_SUFFIXES)
    except ValueError:
        raise FileNotFoundError(name) from None
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError(path)
    return path


def _error_fields(errors: list) -> list[dict]:
    return [{"loc": item["loc"], "type": item["type"]} for item in errors]


def create_app(data_dir: Path | None = None, web_dir: Path | None = None, *, _db: Database | None = None) -> FastAPI:
    db = _db or Database(data_dir if data_dir is not None else default_data_dir())
    settings = SettingsStore(db.data_dir)
    library = AssetLibrary(db, settings)
    voices = VoiceCenter(db, settings)
    director = ProjectDirector(db, library, voices)
    renderer = Renderer(db, library)
    bridge = ConcatBridge(db, library)
    jobs = JobManager()
    registry = Registry(db, lambda child: create_app(web_dir=web_dir, _db=child), jobs) if _db is None else None
    storage = StorageManager(db)
    triage = Triage(db, library)

    def keep_storage_available():
        # A sync dependency runs file-lock operations in the FastAPI worker pool.
        # Protect validation through commit, including a second server on this shard.
        with jobs.storage_operation(), storage_process_lock(db):
            yield

    @contextmanager
    def worker_storage():
        # The request may have ended long before a queued job starts.
        try:
            with storage_process_lock(db):
                yield
        except StorageBusy as exc:
            raise JobFailure(str(exc)) from exc

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        db.initialize()
        if registry:
            registry.recover()
        try:
            yield
        finally:
            if registry:
                registry.shutdown()
            jobs.shutdown()
            MODEL_POOL.clear()

    app = StudioAPI(
        title="云屿剪辑台后端", version=__version__, lifespan=lifespan,
        description="本地素材、配音、时间轴和硬件渲染 API。",
    )
    app.state.jobs = jobs
    if registry:
        registry.register(app)
        # ScopeRouter may return before dispatching to a shard. Put CORS outside
        # the router so the desktop can read a stale-scope 404/409/422 as well.
        app.add_middleware(
            CORSMiddleware, allow_origin_regex=_LOCAL_ORIGIN,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
            allow_headers=["*"],
            expose_headers=[
                "X-Canvas-Width", "X-Canvas-Height", "Accept-Ranges", "Content-Range", "ETag", "X-Audio-Duration",
                "X-Audio-Sample-Rate", "X-Waveform-Peaks", "X-Workspace-Id",
            ],
        )

    @app.middleware("http")
    async def local_request(request: Request, call_next):
        origin = request.headers.get("origin")
        cross_site = request.headers.get("sec-fetch-site") == "cross-site"
        if cross_site or (origin and not re.fullmatch(_LOCAL_ORIGIN, origin)):
            return JSONResponse({"detail": "此后台只允许本机网页来源"}, status_code=403)
        if request.method == "OPTIONS" and origin and request.headers.get("access-control-request-method"):
            return await call_next(request)  # CORSMiddleware validates the requested method and headers.
        path = request.url.path
        token = os.environ.get("YUNYU_IPC_TOKEN")
        if token and path.startswith("/api/") and path != "/api/health":
            supplied = request.headers.getlist("x-yunyu-token")
            if len(supplied) != 1 or not hmac.compare_digest(supplied[0].encode("latin-1"), token.encode()):
                return JSONResponse({"detail": "本机请求鉴权失败"}, status_code=401)
        return await call_next(request)

    async def validation_error(_request: Request, error: RequestValidationError | ValidationError):
        return JSONResponse({"detail": _error_fields(error.errors())}, status_code=422)

    async def user_error(_request: Request, error: Exception):
        if isinstance(error, (OfflineMedia, MissingMedia)):
            status = 503 if isinstance(error, OfflineMedia) else 404
            return JSONResponse({"code": error.code, "detail": str(error)}, status_code=status)
        if isinstance(error, (InvalidEdit, UnusableAudio)):
            return JSONResponse({"detail": str(error)}, status_code=422)
        if isinstance(error, (ConsentViolation, Mismatch)):
            return JSONResponse({"code": error.code, "detail": str(error)}, status_code=422)
        if isinstance(error, (KeyError, FileNotFoundError)):
            return JSONResponse({"detail": "请求的资源不存在或不可用"}, status_code=404)
        if isinstance(error, (StorageBusy, Conflict)):
            return JSONResponse({"detail": str(error)}, status_code=409)
        if isinstance(error, JobUnavailable):
            return JSONResponse({"detail": str(error)}, status_code=503)
        return JSONResponse({"detail": str(error)}, status_code=400)

    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(ValidationError, validation_error)
    for error_class in (KeyError, FileNotFoundError, ValueError, RuntimeError, subprocess.SubprocessError):
        app.add_exception_handler(error_class, user_error)

    @app.get("/api/health", tags=["system"], response_model=HealthResponse)
    def health() -> dict:
        return {"ok": True, "version": __version__, "arch": platform.machine(),
                **media_versions(), "videotoolbox": _videotoolbox(media_binary("ffmpeg")), "concat": describe_concat()}

    @app.get("/api/bootstrap", tags=["system"], response_model=BootstrapResponse)
    def bootstrap() -> dict:
        return {
            "config": settings.public(), "taxonomy": taxonomy_tree(db), "subtitle_themes": SUBTITLE_THEMES,
            "llm_endpoints": list_endpoints(db),
            "voices": voices.list_profiles(), "voice_endpoints": voices.list_endpoints(),
            "bgm": _options_files(db.data_dir), "roots": library.list_roots(), "review_counts": review_counts(db),
        }

    @app.put("/api/config", tags=["system"])
    def configure(payload: Annotated[dict, Body()]) -> dict:
        return settings.update(payload)

    @app.post("/api/bgm", status_code=201, tags=["bgm"], responses={409: {"description": "同名 BGM 已存在"}})
    def upload_bgm(file: Annotated[UploadFile, File()]) -> BgmUpload:
        name = upload_filename(file.filename, _BGM_SUFFIXES)
        directory = managed_directory(db.data_dir, "bgm", create=True)
        try:
            save_upload(file.file, directory / name)
        except FileExistsError:
            raise HTTPException(409, "同名 BGM 已存在。") from None
        return BgmUpload(name=name, bgm=_options_files(db.data_dir))

    @app.get(
        "/api/bgm/{name}", tags=["bgm"], response_class=FileResponse,
        responses={**_file_responses("audio/*"), 404: {"description": "BGM 不存在"}},
    )
    def stream_bgm(request: Request, name: str):
        return _media(request, _bgm_file(db.data_dir, name))

    @app.delete("/api/bgm/{name}", tags=["bgm"], responses={404: {"description": "BGM 不存在"}})
    def delete_bgm(name: str) -> BgmList:
        _bgm_file(db.data_dir, name).unlink()
        return BgmList(bgm=_options_files(db.data_dir))

    @app.post("/api/system/install-concat", status_code=202, tags=["system"])
    def install() -> JobAccepted:
        return JobAccepted(job_id=jobs.create("install_concat", lambda ctx: install_concat(db.data_dir)))

    @app.post("/api/system/pick-folder", tags=["system"])
    def select_folder() -> dict:
        picked = pick_folder()
        return {"path": str(picked) if picked else None}

    @app.get("/api/system/storage", tags=["system"])
    def storage_status() -> StorageStatus:
        return storage.status()

    @app.post(
        "/api/system/storage/clear", tags=["system"],
        responses={409: {"description": "后台任务或存储请求正在运行，稍后重试"}},
    )
    def clear_storage(payload: StorageClearRequest) -> StorageClearResult:
        if "models" in payload.targets:
            with db.catalog.connect() as conn:
                if conn.execute("SELECT count(*) FROM workspaces").fetchone()[0] > 1:
                    raise Conflict("多空间共享模型只读")
        with jobs.storage_maintenance() as available:
            if not available:
                raise HTTPException(status_code=409, detail="有后台任务正在运行或存储请求尚未结束，请稍后再试。")
            try:
                with storage_process_lock(db, exclusive=True):
                    if "models" in payload.targets:
                        MODEL_POOL.clear()
                    return storage.clear(payload.targets)
            except StorageBusy as error:
                raise HTTPException(status_code=409, detail=str(error)) from None

    @app.post("/api/system/reveal", tags=["system"])
    def reveal(payload: RevealRequest) -> dict:
        arguments = ["/usr/bin/open"]
        if payload.folder is not None:
            db.initialize()
            path = db.data_dir if payload.folder == "data" else managed_directory(
                db.data_dir, payload.folder, create=True,
            )
        elif payload.clip_id is not None:
            path = library.source_path(payload.clip_id)
            arguments.append("-R")
        else:
            assert payload.project_id is not None
            path = director.output(payload.project_id) or project_directory(db.data_dir, payload.project_id)
            arguments.append("-R")
        if not path.exists():
            raise FileNotFoundError(path)
        subprocess.run([*arguments, str(path)], check=True, timeout=15, env=tool_environment())
        return {"revealed": True}

    @app.post("/api/domains", status_code=201, tags=["library"], response_model=TaxonomyDomain,
              responses={400: {"description": "名称或关键词无效，或名称已被使用"}})
    def add_domain(payload: DomainCreate) -> dict:
        return create_domain(db, payload.label, payload.keywords)

    @app.delete("/api/domains/{id}", status_code=204, tags=["library"],
                responses={404: {"description": "自定义大类不存在"}})
    def remove_domain(id: Identifier) -> Response:
        if not delete_domain(db, id):
            raise KeyError(id)
        return Response(status_code=204)

    @app.get("/api/roots", tags=["library"], response_model=list[MountedRoot])
    def roots() -> list[dict]:
        return library.list_roots()

    @app.post("/api/roots", status_code=201, tags=["library"], response_model=MountedRoot,
              dependencies=[Depends(keep_storage_available)])
    def add_root(payload: RootCreate) -> dict:
        return library.add_root(**payload.model_dump())

    @app.patch("/api/roots/{id}", tags=["library"], response_model=MountedRoot)
    def patch_root(id: Identifier, payload: RootPatch) -> dict:
        return library.edit_root(id, **payload.model_dump(exclude_unset=True))

    @app.delete("/api/roots/{id}", status_code=204, tags=["library"],
              dependencies=[Depends(keep_storage_available)])
    def unmount(id: Identifier, purge: bool = False) -> Response:
        if not (library.purge_root(id) if purge else library.delete_root(id)):
            raise KeyError(id)
        return Response(status_code=204)

    def start_scan(root_id: str | None, *, paused: bool = False) -> str:
        def run(ctx):
            with worker_storage():
                return library.scan(root_id, progress=ctx.progress, checkpoint=ctx.checkpoint)
        return jobs.create("scan", run, paused=paused)

    @app.post("/api/library/scan", status_code=202, tags=["library"])
    def scan(payload: ScanRequest = ScanRequest()) -> JobAccepted:
        if payload.root_id is not None:
            with db.connect() as conn:
                if conn.execute("SELECT 1 FROM roots WHERE id=?", (payload.root_id,)).fetchone() is None:
                    raise KeyError(payload.root_id)
        return JobAccepted(job_id=start_scan(payload.root_id, paused=payload.pause))

    @app.post("/api/triage/sessions", status_code=201, tags=["triage"], response_model=TriageSession)
    def create_triage_session(payload: TriageSessionCreate) -> dict:
        return triage.create_session(path=payload.path, root_id=payload.root_id)

    @app.get("/api/triage/sessions/{sid}/entries", tags=["triage"], response_model=TriageEntries)
    def triage_entries(sid: Identifier, rel_path: str = "") -> dict:
        return triage.entries(sid, rel_path)

    @app.get("/api/triage/sessions/{sid}/sample", tags=["triage"], response_model=list[TriageSample])
    def triage_sample(sid: Identifier, rel_path: str = "", count: Annotated[int, Query(ge=1, le=200)] = 4) -> list[dict]:
        return triage.sample(sid, rel_path, count)

    @app.get(
        "/api/triage/sessions/{sid}/thumb", tags=["triage"], response_class=FileResponse,
        dependencies=[Depends(keep_storage_available)], responses=_file_responses("image/jpeg", ranged=False),
    )
    def triage_thumb(sid: Identifier, rel_path: str) -> FileResponse:
        return FileResponse(triage.thumb(sid, rel_path), media_type="image/jpeg")

    def triage_stream_source(sid: Identifier, rel_path: str) -> Iterator[tuple[Path, int]]:
        path, descriptor = triage.open_stream(sid, rel_path)
        try:
            yield path, descriptor
        finally:
            os.close(descriptor)

    @app.get(
        "/api/triage/sessions/{sid}/stream", tags=["triage"], response_class=FileResponse,
        dependencies=[Depends(keep_storage_available)],
        responses=_file_responses("image/*", "video/*", "application/octet-stream"),
    )
    def triage_stream(request: Request, source: tuple[Path, int] = Depends(triage_stream_source)) -> Response:
        path, descriptor = source
        media_type = guess_type(path.name)[0] or "application/octet-stream"
        return _media(request, Path("/dev/fd") / str(descriptor), media_type=media_type)

    @app.post(
        "/api/triage/sessions/{sid}/commit", tags=["triage"], response_model=TriageCommitResult,
        dependencies=[Depends(keep_storage_available)],
    )
    def commit_triage(sid: Identifier, payload: TriageCommit) -> dict:
        with storage_process_lock(db):
            result = triage.commit(sid, payload.model_dump(exclude_unset=True))
            if payload.auto_scan:
                result["job_id"] = start_scan(result["root_id"])
        return result

    @app.post(
        "/api/triage/sessions/{sid}/trash", tags=["triage"], response_model=TriageTrashResult,
        responses={409: {"description": "后台任务或存储请求尚未结束"}},
    )
    def trash_triage(sid: Identifier, payload: TriageTrash) -> dict:
        with jobs.storage_maintenance() as available:
            if not available:
                raise HTTPException(status_code=409, detail="有后台任务正在运行或存储请求尚未结束，请稍后再试。")
            with storage_process_lock(db, exclusive=True):
                return triage.trash(sid, payload.rel_paths, payload.mode)

    @app.post("/api/triage/sessions/{sid}/reveal-quarantine", tags=["triage"], response_model=TriageRevealResult,
              responses={404: {"description": "会话或隔离回收站不存在"}})
    def reveal_triage_quarantine(sid: Identifier) -> dict:
        return triage.reveal_quarantine(sid)

    @app.post(
        "/api/library/import-files", status_code=201, tags=["library"], response_model_exclude_unset=True,
        dependencies=[Depends(keep_storage_available)],
    )
    def import_files(files: Annotated[list[UploadFile], File()]) -> ImportedFiles:
        return ImportedFiles(**library.import_files((file.filename, file.file) for file in files))

    @app.post("/api/library/clips/batch", tags=["library"], response_model=list[ClipResponse],
              response_model_exclude_unset=True)
    def clips_by_id(ids: Annotated[list[Identifier], Body(max_length=500)]) -> list[dict]:
        return library.get_clips(ids)

    @app.get("/api/library/clips", tags=["library"], response_model=list[ClipResponse],
             response_model_exclude_unset=True)
    def clips(
        q: Annotated[str | None, Query(max_length=400)] = None,
        domain_group: str | None = None, tag: str | None = None,
        media_role: Literal["aroll_video", "broll_video", "kenburns_photo", "overlay_sticker"] | None = None,
        event: str | None = None, root_id: Identifier | None = None, usable: bool | None = None,
        view: Literal["files", "clips"] = "clips", rel_dir: str | None = None, recursive: bool = True,
        include_hidden: bool = False,
        limit: Annotated[int, Query(ge=1, le=500)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[dict]:
        return library.query(
            q, domain_group=domain_group, tag=tag, media_role=media_role, event=event,
            root_id=root_id, usable=usable, limit=limit, offset=offset, view=view, rel_dir=rel_dir,
            recursive=recursive, include_hidden=include_hidden,
        )

    @app.get(
        "/api/clips/{id}/media", tags=["library"], response_class=FileResponse,
        dependencies=[Depends(keep_storage_available)],
        responses=_file_responses("image/*", "video/*", "application/octet-stream"),
    )
    def clip_media(request: Request, id: Identifier, kind: Literal["cover", "grid", "proxy", "raw"] = "cover",
                   window: Annotated[int | None, Query(ge=0)] = None):
        if kind in {"grid", "cover"}:
            path = library.cover_path(id, kind)
        elif kind == "proxy":
            path = renderer.proxy(id, window)
        else:
            path = online_source(library, library.mounted_clip(id))
        return _media(request, path)

    @app.get("/api/clips/{id}/audio.wav", tags=["library"], response_class=FileResponse,
             dependencies=[Depends(keep_storage_available)], responses=_file_responses("audio/wav"))
    def audition_source(request: Request, id: Identifier, audio_stream_index: Annotated[int, Query(ge=0)] = 0):
        from .multisource import audition
        library.mounted_clip(id)
        return _media(request, audition(library,id,audio_stream_index), media_type="audio/wav")

    @app.post("/api/clips/batch-tags", tags=["library"])
    def batch_tags(payload: Annotated[PreviewBatch | CommitBatch | UndoBatch, Body(discriminator="phase")]) -> AdmissionPreview | AdmissionResult | UndoResult:
        return batch(db, payload)

    @app.post("/api/clips/{id}/tags", tags=["library"], response_model=ClipResponse,
              response_model_exclude_unset=True)
    def update_clip(request: Request, id: Identifier, payload: ClipTags) -> dict:
        edit_clip(db, id, payload.tags, media_role=payload.media_role, strict=request.state.contract=="2.1",
                  consent=payload.model_dump(exclude_unset=True, exclude={"tags", "media_role"}))
        return library.get_clip(id)

    @app.get("/api/review", tags=["library"])
    def reviews(tag: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
                limit: Annotated[int, Query(ge=1, le=500)] = 60) -> dict:
        if tag is None:
            return {"counts": review_counts(db)}
        return {"tag": tag, "candidates": review_candidates(db, tag, space=library.models.embedding_space, limit=limit)}

    @app.post("/api/review", tags=["library"])
    def submit_review(payload: ReviewRequest) -> dict:
        return {"saved": save_feedback(db, ((item.clip_id, item.tag, item.state) for item in payload.decisions))}

    if os.environ.get("YY_CANVAS_LAB") == "1":
        from .canvas_api import build_canvas_router
        app.include_router(build_canvas_router(db, library), dependencies=[Depends(keep_storage_available)])
    app.include_router(build_endpoint_router(db, settings))
    app.include_router(build_engine_router(db, settings))
    app.include_router(build_reference_router(db, settings), dependencies=[Depends(keep_storage_available)])
    app.include_router(build_draft_router(db))
    app.include_router(build_voice_router(voices, keep_storage_available))

    @app.get("/api/projects", tags=["projects"])
    def projects(archived: bool = False) -> list[dict]:
        return director.list(archived)

    @app.post("/api/projects", status_code=202, tags=["projects"])
    def make_project(payload: ProjectCreate) -> JobAccepted:
        voices.get_profile(payload.voice_profile_id)
        if payload.bgm_file:
            bgm_path(db.data_dir, payload.bgm_file)

        def create(ctx):
            with worker_storage():
                timeline = director.create(
                    payload.title, payload.text, payload.voice_profile_id, bgm_file=payload.bgm_file, event_id=payload.event_id,
                    progress=ctx.progress, checkpoint=ctx.checkpoint,
                )
            return {"project_id": timeline.project_id, "timeline": timeline.model_dump(mode="json")}

        return JobAccepted(job_id=jobs.create("project", create, paused=payload.pause))

    @app.post("/api/projects/talking-head", status_code=201, tags=["projects"],
              responses={202: {"model": JobAccepted}},
              dependencies=[Depends(keep_storage_available)])
    def new_talking_head(request: Request, payload: TalkingHeadCreate) -> TimelineSpec:
        if payload.aroll_sources:
            if request.state.contract != "2.1":
                raise InvalidEdit("多源口播需 2.1 客户端")
            from .multisource import build_timeline
            from .consent import validate_source_ids
            validate_source_ids(library, payload.aroll_sources, payload.event_id)
            options = payload.model_dump(exclude={"aroll_clip_id","audio_stream_index","asynchronous"})
            theme = request.state.workspace["subtitle_theme"]

            def create(ctx):
                def report(value, message):
                    ctx.progress({"progress": value, "message": message, "stage": message})
                try:
                    with worker_storage():
                        spec = build_timeline(library, **options, progress=report, checkpoint=ctx.checkpoint)
                        spec.subtitle_theme = theme
                        require_online(library, spec)
                        ctx.checkpoint()
                        director._insert(spec)
                except (ValueError, OfflineMedia, MissingMedia, Conflict) as error:
                    raise JobFailure(str(error)) from error
                return {"project_id": spec.project_id, "revision": spec.revision}

            return JSONResponse({"job_id": jobs.create("talking_head", create)}, status_code=202)
        with storage_process_lock(db):
            return director.create_talking_head(**payload.model_dump(include={
                "title","aroll_clip_id","audio_stream_index","reference_script","event_id"}))

    @app.post("/api/projects/{id}/change-source", tags=["projects"], dependencies=[Depends(keep_storage_available)])
    def change_source(id: Identifier, payload: SourceChange) -> TimelineSpec:
        from .multisource import remember_reprobe, reprobe
        from .consent import validate_source_ids
        before = director.get(id, payload.base_revision)
        validate_source_ids(library, [payload], before.event_id)
        spec = reprobe(library, before, payload.source_id, payload.clip_id, payload.audio_stream_index)
        require_online(library, spec)
        with project_guard(db.data_dir, id), db.connect(write=True) as conn:
            director._save(conn, spec, reprobed=True)
            remember_reprobe(conn, before, spec)
        return spec

    @app.get("/api/projects/{id}/preflight", tags=["projects"])
    def preflight(id: Identifier, revision: int) -> Preflight:
        spec = director.get(id, revision)
        blocked, offline, warnings, conversions = [], [], [], []
        for key in references(spec):
            try:
                clip = library.get_clip(key)
                if clip is None:
                    offline.append(key)
                    continue
                online_source(library, clip)
                for flag, message in [("is_hdr","HDR 转 SDR"),("is_vfr","VFR 转 30 fps")]:
                    if clip.get(flag):
                        conversions.append(key + " " + message)
            except (MissingMedia, OfflineMedia):
                offline.append(key)
            except ConsentViolation as error:
                blocked.append(str(error))
        with db.connect() as conn:
            try:
                validate_consent(conn, spec, publication=True)
            except (ConsentViolation, Mismatch) as error:
                blocked.append(str(error))
            ok = not blocked and not offline
            handoff = ok
            if ok:
                try:
                    validate_consent(conn, spec, full_files=True, publication=True)
                except ConsentViolation:
                    handoff = False
                    warnings.append("交接原片须完整授权")
        if any(x.orphaned for x in spec.covers):
            warnings.append("失效插镜不会出现在成片中")
        return {"can_publish": ok, "can_handoff": handoff, "offline_ids": offline, "warnings": warnings,
                "blocked": blocked, "conversions": conversions}

    @app.get("/api/projects/{id}", tags=["projects"])
    def get_project(request: Request, id: Identifier) -> TimelineSpec:
        spec = director.get(id)
        if spec.aroll_sources and request.state.contract != "2.1":
            raise Conflict("请使用 2.1 客户端打开多源工程")
        if spec.is_talking_head:
            # A mode B response includes the compiled two-track manifest.
            with db.connect() as conn:
                validate_consent(conn, spec)
        return spec

    @app.patch("/api/projects/{id}", tags=["projects"], dependencies=[Depends(keep_storage_available)])
    def patch_project(id: Identifier, patch: ProjectPatch, revision: int | None = None) -> TimelineSpec:
        with project_guard(db.data_dir, id):
            if revision is not None and patch.base_revision is not None and revision != patch.base_revision:
                raise Conflict("请求中的两个版本号不一致")
            expected = patch.base_revision if patch.base_revision is not None else revision
            if expected is None:
                raise InvalidEdit("缺少工程版本号")
            before = director.get(id, expected)
            current = before.model_dump(exclude_computed_fields=True)
            if patch.base_mode is not None and patch.base_mode != before.base_mode:
                raise InvalidEdit("请使用独立的口播工程创建接口")
            if patch.source_order is not None:
                sources = {s["source_id"]: s for s in current["aroll_sources"]}
                if not sources or len(patch.source_order) != len(sources) or set(patch.source_order) != sources.keys():
                    raise InvalidEdit("排序必须完整且仅包含全部源实例一次")
                current["aroll_sources"] = [sources[k] for k in patch.source_order]
            if before.is_talking_head:
                if patch.base_revision is None:
                    raise InvalidEdit("口播编辑需要 base_revision")
                if patch.model_fields_set & {"voice_profile_id", "beats", "beat_order"}:
                    raise InvalidEdit("口播工程不能编辑配音分镜或音色")
                by_id = {word["word_id"]: word for word in current["words"]}
                changed = set()
                for edit in patch.words or []:
                    if edit.word_id not in by_id or edit.word_id in changed:
                        raise InvalidEdit("词 ID 不存在或重复")
                    changed.add(edit.word_id)
                    by_id[edit.word_id]["display_text"] = edit.display_text
            elif patch.model_fields_set & {"keep_spans", "words", "covers", "user_locks"}:
                raise InvalidEdit("此工程不支持词级编辑")
            if patch.voice_profile_id:
                voices.get_profile(patch.voice_profile_id)
            fields = patch.model_dump(exclude_unset=True, exclude={"base_revision", "beats", "beat_order", "words", "source_order"})
            current.update(fields)
            beats = {beat["beat_id"]: beat for beat in current["beats"]}
            if patch.beats:
                if len({beat.beat_id for beat in patch.beats}) != len(patch.beats):
                    raise ValueError("同一请求内的句子 ID 必须唯一")
                for beat in patch.beats:
                    changes = beat.model_dump(exclude_unset=True, exclude={"beat_id"})
                    if beat.text is None:
                        changes.pop("text", None)
                    if not beat.audio_version:
                        changes.pop("audio_version", None)
                    elif beat.audio_version != beats[beat.beat_id]["audio_version"]:
                        changes.update(director.audio_fields(id, beat.beat_id, beat.audio_version))
                    if "words" not in changes and (beat.text is not None or "audio_duration" in changes):
                        changes["words"] = []
                    beats[beat.beat_id].update(changes)
            if patch.beat_order is not None:
                if len(patch.beat_order) != len(beats) or set(patch.beat_order) != beats.keys():
                    raise HTTPException(422, "排序必须完整且仅包含全部当前分镜各一次，删除请使用分镜删除接口")
                current["beats"] = [beats[beat_id] for beat_id in patch.beat_order]
            try:
                timeline = TimelineSpec.model_validate(current)
            except ValidationError:
                # A removed locked target is a conflict, even if the old lock is now dangling.
                if before.user_locks:
                    check_locks(before, TimelineSpec.model_validate({**current, "user_locks": []}))
                raise
            if patch.bgm_file:
                bgm_path(db.data_dir, patch.bgm_file)
            for beat in patch.beats or []:
                _validate_assets(library, beat)
            if timeline.aroll_sources:
                from .packaging import validate_manual
                validate_manual(before, timeline, patch.number_confirmations is not None, db=db)
                require_online(library, timeline)
            director.save_edit(timeline, before=before)
            return timeline

    @app.delete(
        "/api/projects/{id}", status_code=204, tags=["projects"], dependencies=[Depends(keep_storage_available)],
    )
    def remove_project(id: Identifier, revision: int) -> Response:
        director.archive(id, revision)
        return Response(status_code=204)

    @app.get("/api/projects/{id}/inventory", tags=["projects"])
    def inventory(id: Identifier) -> dict:
        return director.inventory(id)

    @app.post("/api/projects/{id}/restore", tags=["projects"], status_code=204,
              dependencies=[Depends(keep_storage_available)])
    def restore_project(id: Identifier, revision: int) -> Response:
        director.archive(id, revision, False)
        return Response(status_code=204)

    @app.delete("/api/projects/{id}/beats/{beat_id}", tags=["projects"], dependencies=[Depends(keep_storage_available)])
    def remove_beat(id: Identifier, beat_id: Identifier, revision: int) -> TimelineSpec:
        return director.delete_beat(id, beat_id, revision)

    @app.post("/api/projects/{id}/beats", tags=["projects"], dependencies=[Depends(keep_storage_available)])
    def add_beat(id: Identifier, payload: BeatCreate, revision: int) -> TimelineSpec:
        if payload.widgets:
            _validate_assets(library, BeatChange(beat_id="new", widgets=payload.widgets))
        return director.add_beat(id, payload.text, payload.after_beat_id, revision, payload.widgets)

    @app.post(
        "/api/projects/{id}/duplicate", status_code=201, tags=["projects"], dependencies=[Depends(keep_storage_available)],
    )
    def duplicate_project(id: Identifier) -> TimelineSpec:
        return director.duplicate(id)

    @app.get(
        "/api/projects/{id}/widgets/{widget_id}.png", tags=["projects"], response_class=FileResponse,
        dependencies=[Depends(keep_storage_available)],
        responses=_file_responses("image/png"),
    )
    def image_widget(request: Request, id: Identifier, widget_id: Identifier, revision: int | None = None):
        with project_guard(db.data_dir, id):
            path = renderer.widget_preview(director.get(id, revision), widget_id)
            with Image.open(path) as image:
                response = _media(request, path, media_type="image/png")
                response.headers.update({"X-Canvas-Width": str(image.width), "X-Canvas-Height": str(image.height)})
                return response

    @app.get("/api/projects/{id}/widgets/{widget_id}/metadata", tags=["projects"],
             dependencies=[Depends(keep_storage_available)])
    def widget_metadata(id: Identifier, widget_id: Identifier) -> WidgetPreview:
        with project_guard(db.data_dir, id):
            spec = director.get(id)
            path = renderer.widget_preview(spec, widget_id)
            span = next(span for w, span in timed_widgets(spec) if w.widget_id == widget_id)
            with Image.open(path) as image:
                return WidgetPreview(
                    widget_id=widget_id, canvas_width=image.width, canvas_height=image.height,
                    start_f=round(span[0] * FPS) if span else None,
                    end_f=round(sum(span) * FPS) if span else None,
                    png_url=f"/api/projects/{id}/widgets/{widget_id}.png?revision={spec.revision}",
                )

    @app.get(
        "/api/projects/{id}/dialogue.wav", tags=["projects"], response_class=FileResponse,
        dependencies=[Depends(keep_storage_available)],
        responses={**_file_responses("audio/wav"), 503: {"description": "MEDIA_OFFLINE_TRANSIENT"}},
    )
    def project_dialogue(request: Request, id: Identifier, revision: int | None = None, dialogue_key: Identifier | None = None):
        with storage_process_lock(db):
            spec = director.get(id, revision)
            if dialogue_key is not None and dialogue_key != spec.dialogue_key:
                raise Conflict("对白已变化，请重新载入")
            if spec.aroll_sources and not dialogue_key:
                raise Conflict("新版对白请求需 dialogue_key")
            with db.connect() as conn:
                validate_consent(conn, spec)
            return _media(request, dialogue_file(library, db.data_dir, spec), media_type="audio/wav")

    @app.get(
        "/api/projects/{id}/beats/{beat_id}", tags=["projects"], response_class=FileResponse,
        responses=_file_responses("audio/wav"),
    )
    def voice_beat(request: Request, id: Identifier, beat_id: str, version: Identifier | None = None, dialogue: bool = False):
        key = beat_id.removesuffix(".wav")
        if not re.fullmatch(ID_PATTERN, key):
            raise HTTPException(status_code=422, detail="句子 ID 无效")
        spec = director.get(id)
        if spec.is_talking_head:
            raise ValueError("口播工程请使用 dialogue.wav")
        beat = next((b for b in spec.beats if b.beat_id == key), None)
        if beat is None:
            raise KeyError(key)
        if version and version != beat.audio_version:
            director.audio_fields(id, key, version)
        path = (dialogue_file(library, db.data_dir, spec, beat) if dialogue
                else beat_file(db.data_dir, id, version or beat.audio_version or key))
        return _media(request, path, media_type="audio/wav")

    @app.post(
        "/api/projects/{id}/beats/{beat_id}/respeak", tags=["projects"], dependencies=[Depends(keep_storage_available)],
    )
    def regenerate(id: Identifier, beat_id: Identifier, payload: TextInput, revision: int) -> TimelineSpec:
        return director.respeak(id, beat_id, payload.text, revision)

    @app.get("/api/projects/{id}/broll-candidates", tags=["projects"])
    def broll_candidates(id: Identifier, revision: int, duration: Annotated[float, Query(gt=0, le=120)],
                         limit: Annotated[int, Query(ge=1, le=50)] = 5, cursor: str | None = None,
                         source_id: Identifier | None = None, src_in: Annotated[float | None, Query(ge=0)] = None,
                         start_word_id: Identifier | None = None, current_clip_id: Identifier | None = None,
                         q: Annotated[str, Query(max_length=200)] = "") -> CandidatePage:
        from .retrieval import candidates
        spec = director.get(id, revision)
        if not spec.is_talking_head or (source_id and source_id not in {s.source_id for s in spec.sources}):
            raise InvalidEdit("选区的来源已失效")
        if src_in is not None and not any((not source_id or ref.source_id==source_id) and src_in<ref.duration
                                          for ref in spec.sources):
            raise InvalidEdit("选区超出源范围")
        if start_word_id and not any(w.word_id == start_word_id for w in spec.mapped_words):
            raise InvalidEdit("选区的原话已失效")
        context = {"source_id": source_id, "src_in": src_in, "start_word_id": start_word_id,
                   "current_clip_id": current_clip_id, "q": q}
        return candidates(library, spec, duration, limit, cursor, context)

    @app.post("/api/projects/{id}/plan-talking-head", tags=["projects"],
              dependencies=[Depends(keep_storage_available)])
    def suggest_edits(request: Request, id: Identifier, payload: PlanRequest = PlanRequest()) -> PlanResult | PackagePlan:
        spec = director.get(id, payload.base_revision)
        if spec.aroll_sources:
            if request.state.contract != "2.1":
                raise Conflict("请升级至 2.1")
            from .packaging import plan
            return plan(director, settings, spec, payload)
        if not spec.aroll_source:
            raise ValueError("仅原片口播工程支持此规划器")
        with db.connect() as conn:
            validate_consent(conn, spec)
        from .workspaces import remote_allowed
        explicit = request.state.contract == "2.1"
        local_only = explicit and not payload.allow_remote or not remote_allowed(db, explicit=explicit)
        result = plan_talking_head(db, settings, library, spec, payload, local_only=local_only)
        director.get(id, spec.revision)
        return result

    @app.post("/api/projects/{id}/preview-plan", tags=["projects"], dependencies=[Depends(keep_storage_available)])
    def preview_plan(id: Identifier, payload: PlanSelection) -> ProposalPreview:
        from .packaging import simulate
        return simulate(director, id, payload)

    @app.post("/api/projects/{id}/apply-plan", tags=["projects"], dependencies=[Depends(keep_storage_available)])
    def apply_plan(id: Identifier, payload: ApplySelection) -> AppliedProposal:
        from .packaging import simulate
        return simulate(director, id, payload, committing=True)

    @app.post("/api/projects/{id}/render", tags=["projects"], status_code=202)
    def render(request: Request, id: Identifier, revision: int) -> JobAccepted:
        publication = request.state.contract=="2.1"
        with project_guard(db.data_dir, id):
            snapshot = director.get(id, revision)
            with db.connect() as conn:
                validate_consent(conn, snapshot, publication=publication)
            require_online(library, snapshot)
            with db.connect(write=True) as conn:
                validate_consent(conn, snapshot, publication=publication)
                token = uuid4().hex
                # Legacy clients infer success solely from "rendered". Keep
                # their previous bytes but do not advertise a failed rerender.
                conn.execute("""UPDATE projects SET render_token=?,
                             output_revision=CASE WHEN ? THEN output_revision ELSE NULL END WHERE id=?""",
                             (token, request.state.contract=="2.1", id))

        def export(ctx):
            # Encode outside the edit lock. Publish only if the snapshot is still current.
            from tempfile import TemporaryDirectory
            with TemporaryDirectory(dir=db.data_dir, prefix=".encode-") as scratch:
                staged = Path(scratch) / "render.mp4"
                while not _EXPORT_SLOT.acquire(timeout=.2):
                    ctx.checkpoint()
                try:
                    ctx.checkpoint()
                    publisher = Renderer(db, library, publication=True) if publication else renderer
                    result = publisher.render(snapshot, progress=ctx.progress, checkpoint=ctx.checkpoint,
                                              staging=staged)
                finally:
                    _EXPORT_SLOT.release()
                ctx.checkpoint()
                require_online(library, snapshot)
                with project_guard(db.data_dir, id):
                    director.get(id, revision)
                    with db.connect(write=True) as conn:
                        if not conn.execute("SELECT 1 FROM projects WHERE id=? AND render_token=?", (id, token)).fetchone():
                            raise Conflict("已有更新的导出任务，旧任务未发布")
                        validate_consent(conn, snapshot, publication=publication)
                        path = renderer.publish(snapshot, staged)
                        conn.execute("UPDATE projects SET output_path=?, output_revision=?, render_token=NULL WHERE id=?",
                                     (str(path), revision, id))
                return {**result, "path": str(path), "revision": revision,
                        "url": f"/api/projects/{id}/output.mp4?revision={revision}"}

        return JobAccepted(job_id=jobs.create("render", export))

    @app.get(
        "/api/projects/{id}/output.mp4", tags=["projects"], response_class=FileResponse,
        responses=_file_responses("video/mp4"),
    )
    def output_movie(request: Request, id: Identifier, download: bool = False, revision: int | None = None):
        path = director.output(id, revision)
        if not path:
            raise FileNotFoundError(id)
        spec = director.get(id, revision)
        with db.connect() as conn:
            validate_consent(conn, spec, publication=request.state.contract=="2.1")
        if spec.aroll_sources or request.state.contract=="2.1":
            require_online(library, spec)
        name = f"{spec.title}.mp4" if download else None
        return _media(request, path, media_type="video/mp4", filename=name)

    @app.post("/api/projects/{id}/open-concat", tags=["projects"], dependencies=[Depends(keep_storage_available)])
    def open_in_concat(request: Request, id: Identifier, revision: int) -> dict:
        with project_guard(db.data_dir, id):
            spec = director.get(id, revision)
            if request.state.contract=="2.1":
                with db.connect() as conn:
                    validate_consent(conn, spec, publication=True, full_files=True)
                require_online(library, spec)
            return (ConcatBridge(db, library, publication=True) if request.state.contract=="2.1" else bridge).open(spec)

    @app.get(
        "/api/projects/{id}/export.fcpxml", tags=["projects"], response_class=FileResponse,
        dependencies=[Depends(keep_storage_available)],
        responses=_file_responses("application/xml", ranged=False),
    )
    def export_editable(request: Request, id: Identifier, revision: int | None = None):
        with project_guard(db.data_dir, id):
            spec = director.get(id, revision)
            if request.state.contract=="2.1":
                with db.connect() as conn:
                    validate_consent(conn, spec, publication=True, full_files=True)
                require_online(library, spec)
            publisher = ConcatBridge(db, library, publication=True) if request.state.contract=="2.1" else bridge
            path = publisher.export_fcpxml(spec)
        return FileResponse(path, media_type="application/xml", filename=f"{id}.fcpxml")

    @app.get("/api/jobs/{id}", tags=["jobs"], response_model=JobSnapshot)
    def job_status(id: Identifier) -> dict:
        return jobs.get(id)

    @app.get(
        "/api/jobs/{id}/events", tags=["jobs"], response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
    )
    def job_events(
        request: Request, id: Identifier, since: Annotated[int | None, Query(ge=0)] = None,
    ):
        if since is None:
            header = request.headers.get("last-event-id", "0")
            if not re.fullmatch(r"\d{1,19}", header):
                raise HTTPException(status_code=400, detail="Last-Event-ID 无效")
            since = int(header)
        return StreamingResponse(
            jobs.stream(id, since=since), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/jobs/{id}/pause", tags=["jobs"])
    def pause_job(id: Identifier) -> dict:
        if jobs.get(id)["kind"] == "delete_workspace":
            raise Conflict("已确认的空间清理不能暂停")
        jobs.pause(id)
        return jobs.get(id)

    @app.post("/api/jobs/{id}/resume", tags=["jobs"])
    def resume_job(id: Identifier) -> dict:
        jobs.resume(id)
        return jobs.get(id)

    @app.post("/api/jobs/{id}/cancel", tags=["jobs"])
    def cancel_job(id: Identifier) -> dict:
        if jobs.get(id)["kind"] == "delete_workspace":
            raise Conflict("已确认的空间清理不能撤回")
        jobs.cancel(id)
        return jobs.get(id)

    directory = web_dir if web_dir is not None else ROOT / "web_dist"
    if (directory / "index.html").is_file():
        app.mount("/", StaticFiles(directory=directory, html=True), name="web-dist")
    else:
        @app.get("/", tags=["system"])
        def root() -> dict:
            return _SERVICE
    return app


def _validate_assets(library: AssetLibrary, beat: BeatChange) -> None:
    cuts = list(beat.cuts or [])
    if beat.aroll_clip is not None:
        cuts.append(beat.aroll_clip)
    for cut in cuts:
        clip = library.get_clip(cut.clip_id)
        if clip is None:
            raise KeyError(cut.clip_id)
        if clip["media_type"] == "video" and cut.source_in >= clip["duration"]:
            raise ValueError("视频入点超出原素材长度")
    for widget in beat.widgets or []:
        ids = [clip_id for clip_id in (widget.clip_id, *widget.clip_ids) if clip_id is not None]
        if widget.kind == "sticker_image" and not ids:
            raise ConsentViolation("截图贴纸需要引用可核验授权的图片素材")
        for clip_id in ids:
            clip = library.get_clip(clip_id)
            if clip is None and widget.kind == "sticker_image":
                raise ConsentViolation("贴纸素材不存在，无法核验授权")
            if clip is None or clip["media_type"] != "image":
                raise ValueError("动效引用的贴纸须为图片")


app = create_app()
