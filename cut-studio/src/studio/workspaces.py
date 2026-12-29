"""Directory and request routing. Every shard owns its DB, job manager and mutable files."""
from __future__ import annotations

from collections import Counter
from contextvars import ContextVar
from urllib.parse import urlsplit
from hashlib import sha256
from pathlib import Path
from threading import RLock
from time import time
from typing import Literal
from uuid import uuid4
import json
import re
import sqlite3
import unicodedata

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from .config import SettingsStore, managed_directory, validate_root
from .db import Conflict, Database
from .canvas_api import count_boards, remove_boards
from .storage import StorageManager, storage_process_lock
from .timeline import Identifier, SUBTITLE_THEMES
from .v21_schema import Intent


class Mismatch(ValueError):
    code = "WORKSPACE_MISMATCH"

    def __init__(self):
        super().__init__("引用不属于当前空间")


Industry = Literal["generic", "food", "wedding", "retail"]


class CreateWorkspace(Intent):
    name: str = Field(min_length=1, max_length=128)
    industry: Industry = "generic"
    persona: str = Field(default="", max_length=4000)
    subtitle_theme: str = "classic"
    allow_remote: bool = False


class UpdateWorkspace(Intent):
    version: int
    name: str | None = Field(default=None, min_length=1, max_length=128)
    industry: Industry | None = None
    persona: str | None = Field(default=None, max_length=4000)
    subtitle_theme: str | None = None
    allow_remote: bool | None = None
    archived: bool | None = None


class Workspace(CreateWorkspace):
    id: Identifier
    version: int
    archived: bool
    pending: bool


class WorkspaceList(Intent):
    contract: Literal["2.1"] = "2.1"
    items: list[Workspace]


class DeleteWorkspace(Intent):
    token: Identifier
    version: int
    confirm_name: str


def _public(row):
    return {k: bool(row[k]) if k in {"archived", "pending", "allow_remote"} else row[k]
            for k in Workspace.model_fields}


def _canonical(text):
    name = unicodedata.normalize("NFKC", text).strip().casefold()
    if not name:
        raise ValueError("名称不能为空")
    return name


def _workspace(conn, key):
    row = conn.execute("SELECT * FROM workspaces WHERE id=? AND state='live'", (key,)).fetchone()
    if not row:
        raise KeyError(key)
    return _public(row)


def resolve(db, workspace_id):
    with db.connect() as conn:
        if not workspace_id:
            if conn.execute("SELECT 1 FROM workspaces WHERE id!='default'").fetchone():
                raise Mismatch()
            workspace_id = "default"
        return _workspace(conn, workspace_id)


def shard(db, key):
    if key == "default":
        return db
    if not re.fullmatch("[a-f0-9]{32}", key):
        raise KeyError(key)
    base = managed_directory(db.data_dir, "workspaces", create=True)
    child = Database(managed_directory(base, key, create=True))
    child.model_dir = db.data_dir
    child.workspace_id = key
    child.catalog = db
    child.initialize()
    return child


_explicit_scope = ContextVar("studio_explicit_scope",default=False)


def check_remote(db, url=""):
    if url and urlsplit(url).hostname in {"127.0.0.1","localhost","::1"}:
        return
    if not remote_allowed(db):
        from .consent import ConsentViolation
        raise ConsentViolation("当前空间未授权外发，请使用本地端点或先明确授权")


def remote_allowed(db, *, explicit=False):
    explicit = explicit or _explicit_scope.get()
    with db.catalog.connect() as conn:
        item = _workspace(conn, db.workspace_id)
        return not item["pending"] and (item["allow_remote"] or not explicit and
                conn.execute("SELECT count(*) FROM workspaces").fetchone()[0] == 1)


def reserve_root(db, directory):
    """Keep the reservation after detach and purge. Never reveal another root's path."""
    catalog = db.catalog
    if directory == db.data_dir / "imports":
        return
    if directory == catalog.data_dir / "imports":
        raise Mismatch()
    validate_root(directory, catalog.data_dir)
    info = directory.stat()
    physical = f"{info.st_dev}.{info.st_ino}"
    path = Path(_canonical(str(directory)))
    with catalog.connect(write=True) as conn:
        for row in conn.execute("SELECT * FROM root_owners WHERE workspace_id<>?", (db.workspace_id,)):
            other = Path(_canonical(row["path"]))
            if row["physical"] == physical or other.is_relative_to(path) or path.is_relative_to(other):
                raise Conflict("目录已受保护，无法在当前空间挂载")
        conn.execute("INSERT OR REPLACE INTO root_owners VALUES(?,?,?)",
                     (str(directory), physical, db.workspace_id))


class ScopeRouter:
    """Bind the complete ASGI exchange including file ranges and streaming responses."""
    def __init__(self, app, registry):
        self.app = app
        self.registry = registry

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        method = scope.get("method")
        if scope["type"] != "http" or not path.startswith("/api/") or method == "OPTIONS" or (
                path == "/api/health" or (path == "/api/workspaces" and method == "GET")):
            return await self.app(scope, receive, send)
        request = Request(scope)
        headers, params = request.headers, request.query_params
        ids = headers.getlist("x-workspace-id")
        tokens = headers.getlist("x-studio-contract")
        keys = params.getlist("workspace_id")
        contracts = params.getlist("contract")
        if (any(len(values) > 1 for values in (ids, tokens, keys, contracts)) or
                len(set(ids + keys)) > 1 or any(v != "2.1" for v in tokens + contracts) or
                (ids and not tokens) or (keys and not (tokens or contracts)) or
                (keys and not ids and method not in ("GET", "HEAD")) or
                (not ids and not keys and bool(tokens + contracts) and path != "/api/workspaces") or "" in ids + keys):
            return await JSONResponse({"detail": "请求的空间与协议不一致", "code": Mismatch.code}, 422)(scope, receive, send)
        key = (ids or keys or [None])[0]
        directory = path == "/api/workspaces" or path.startswith("/api/workspaces/")
        try:
            item, target = await run_in_threadpool(self.registry.acquire, key, directory, method, path)
        except (KeyError, Mismatch, Conflict) as exc:
            status = 404 if isinstance(exc, KeyError) else (409 if isinstance(exc, Conflict) else 422)
            error = {"detail": "请求的资源不存在或不可用" if status == 404 else str(exc)}
            if status == 422:
                error["code"] = Mismatch.code
            return await JSONResponse(error, status)(scope, receive, send)
        scope.setdefault("state", {}).update(workspace=item, contract="2.1" if tokens or contracts else None)

        async def scoped_send(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message["headers"]) + [
                    (b"vary", b"X-Workspace-Id, X-Studio-Contract"),
                    (b"x-workspace-id", item["id"].encode("ascii")),
                    (b"cache-control", b"private, no-store"),
                ]
            await send(message)

        active_contract = _explicit_scope.set(bool(tokens or contracts))
        try:
            return await (target or self.app)(scope, receive, scoped_send)
        finally:
            _explicit_scope.reset(active_contract)
            self.registry.release(item["id"])


class Registry:
    def __init__(self, db, factory, jobs):
        self.db = db
        self.factory = factory
        self.apps = {}
        self.managers = {"default": jobs}
        self.active = Counter()
        self.lock = RLock()

    def acquire(self, key, directory, method, path):
        with self.lock:
            item = resolve(self.db, key)
            key = item["id"]
            target = None
            if not directory:
                if item["archived"] or (item["pending"] and not (
                        method == "GET" and path in {"/api/roots", "/api/library/clips", "/api/projects"})):
                    raise Conflict("空间已归档或历史资料待归类")
                if key != "default":
                    if key not in self.apps:
                        child = self.factory(shard(self.db, key))
                        self.apps[key] = child
                        self.managers[key] = child.state.jobs
                    target = self.apps[key]
            self.active[key] += 1
            return item, target

    def release(self, key):
        with self.lock:
            self.active[key] -= 1

    def shutdown(self):
        for key, manager in self.managers.items():
            if key != "default":
                manager.shutdown()

    def busy(self, key):
        return bool(self.active[key] or (key in self.managers and self.managers[key].has_active()))

    def save(self, payload, key=None, *, issuer=None):
        fields = payload.model_dump(exclude_none=True, exclude={"version"})
        if "name" in fields:
            fields["name"] = fields["name"].strip()
            fields["canonical"] = _canonical(fields["name"])
        if "subtitle_theme" in fields and fields["subtitle_theme"] not in SUBTITLE_THEMES:
            raise ValueError("字幕主题无效")
        if not fields:
            raise ValueError("没有变更")
        with self.lock:
            try:
                with self.db.connect(write=True) as conn:
                    if key is None:
                        key = uuid4().hex
                        fields["id"] = key
                        conn.execute(f"INSERT INTO workspaces({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",
                                     list(fields.values()))
                    else:
                        item = _workspace(conn, key)
                        if item["version"] != payload.version:
                            raise Conflict("空间版本已变化")
                        if fields.get("archived"):
                            if not conn.execute("""SELECT 1 FROM workspaces
                                    WHERE id<>? AND state='live' AND NOT archived AND NOT pending""", (key,)).fetchone():
                                raise Conflict("不能归档最后一个可用空间")
                            # A self-archive request is allowed, in-flight data exchanges are not.
                            if self.active[key] > int(issuer == key) or (
                                    key in self.managers and self.managers[key].has_active()):
                                raise Conflict("空间仍在使用，请等待任务完成")
                        conn.execute("UPDATE workspaces SET version=version+1,updated_at=CURRENT_TIMESTAMP," +
                                     ",".join(f"{k}=?" for k in fields) + " WHERE id=?", [*fields.values(), key])
                    item = _workspace(conn, key)
                    if key != "default" or "persona" in fields:
                        child = shard(self.db, key)
                        SettingsStore(child.data_dir).update({"copy": {"persona": item["persona"]}})
                    return item
            except sqlite3.IntegrityError:
                raise Conflict("已有同名空间") from None

    def inspect(self, key):
        with self.db.connect() as conn:
            item = _workspace(conn, key)
        db = shard(self.db, key)
        blocked = []
        if not item["archived"]:
            blocked.append("请先归档")
        if self.busy(key):
            blocked.append("仍有请求或任务未结束")
        with db.connect() as conn:
            counts = {table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                      for table in ("roots", "files", "clips", "projects", "voice_profiles", "copy_drafts")}
            counts["canvas_boards"] = count_boards(conn)
            values = [key, item["version"], counts, conn.execute("SELECT media FROM v21_state").fetchone()[0]]
            digest = sha256(json.dumps(values).encode()).hexdigest()
        return {"version": item["version"], "counts": counts, "blocked": blocked,
                "retained": ["原片", "快捷导入收件箱", "已交付文件与依赖", "备份"]}, digest

    def clean(self, key):
        db = shard(self.db, key)
        with storage_process_lock(db, exclusive=True):
            with db.connect(write=True) as conn:
                conn.execute("INSERT OR IGNORE INTO preserved_exports SELECT * FROM project_exports")
                conn.execute("INSERT OR IGNORE INTO preserved_sources SELECT manifest,source_path FROM delivery_sources")
                remove_boards(conn)
                for table in ("project_exports", "projects", "roots", "unindexed_clip_paths", "custom_domains",
                              "custom_tags", "voice_profiles", "custom_voice_endpoints", "llm_endpoints",
                              "copy_drafts", "v21_snapshots", "admission_log", "edit_history", "v21_receipts"):
                    conn.execute(f"DELETE FROM {table}")
            StorageManager(db).clear(["media_cache", "proxies"])
        with self.db.connect(write=True) as conn:
            conn.execute("UPDATE workspaces SET state='deleted',canonical=id,name=id,persona='' WHERE id=?", (key,))
        return {"workspace_id": key, "deleted": True}

    def recover(self):
        with self.db.connect() as conn:
            keys = [r[0] for r in conn.execute("SELECT id FROM workspaces WHERE state='deleting'")]
        for key in keys:
            self.clean(key)

    def register(self, app):
        from .legacy_assignment import register_legacy
        register_legacy(app, self)
        app.add_middleware(ScopeRouter, registry=self)

        @app.get("/api/workspaces", tags=["workspaces"])
        def workspaces() -> WorkspaceList:
            with self.db.connect() as conn:
                return WorkspaceList(items=[Workspace(**_public(r)) for r in conn.execute(
                    "SELECT * FROM workspaces WHERE state='live' ORDER BY rowid")])

        @app.post("/api/workspaces", status_code=201, tags=["workspaces"])
        def create_workspace(payload: CreateWorkspace) -> Workspace:
            return self.save(payload)

        @app.patch("/api/workspaces/{id}", tags=["workspaces"])
        def edit_workspace(request: Request, id: Identifier, payload: UpdateWorkspace) -> Workspace:
            return self.save(payload, id, issuer=request.state.workspace["id"])

        @app.post("/api/workspaces/{id}/delete-preview", tags=["workspaces"])
        def delete_preview(id: Identifier) -> dict:
            with self.lock:
                report, digest = self.inspect(id)
                token = uuid4().hex
                with self.db.connect(write=True) as conn:
                    conn.execute("DELETE FROM workspace_tokens WHERE expires<?", (time(),))
                    conn.execute("INSERT INTO workspace_tokens VALUES(?,?,?,?,?)",
                                 (token, id, report["version"], digest, int(time()) + 300))
                return {**report, "token": token}

        @app.delete("/api/workspaces/{id}", status_code=202, tags=["workspaces"])
        def delete_workspace(request: Request, id: Identifier, payload: DeleteWorkspace) -> dict:
            issuer = request.state.workspace
            if id == issuer["id"] or issuer["archived"] or issuer["pending"]:
                raise Conflict("请先切换到另一个可用空间")
            with self.lock:
                report, digest = self.inspect(id)
                if report["blocked"]:
                    raise Conflict("；".join(report["blocked"]))
                if issuer["id"] not in self.managers:
                    self.acquire(issuer["id"], False, "GET", "/api/bootstrap")
                    self.release(issuer["id"])
                manager = self.managers[issuer["id"]]
                job_id = None
                try:
                    with self.db.connect(write=True) as conn:
                        if (_workspace(conn, id)["name"] != payload.confirm_name or
                                report["version"] != payload.version or not conn.execute(
                                "DELETE FROM workspace_tokens WHERE id=? AND token=? AND version=? AND digest=? AND expires>?",
                                (id, payload.token, payload.version, digest, time())).rowcount):
                            raise Conflict("名称、版本或预检不匹配")
                        if not conn.execute("SELECT 1 FROM workspaces WHERE state='live' AND NOT archived AND NOT pending").fetchone():
                            raise Conflict("不能删除最后一个可用空间")
                        # A full queue must roll back both the consumed preview and
                        # the state transition. A worker cannot start until commit.
                        job_id = manager.create("delete_workspace", lambda ctx: self.clean(id), paused=True)
                        conn.execute("UPDATE workspaces SET state='deleting' WHERE id=?", (id,))
                except BaseException:
                    if job_id is not None:
                        manager.cancel(job_id)
                    raise
                manager.resume(job_id)
                return {"job_id": job_id}
