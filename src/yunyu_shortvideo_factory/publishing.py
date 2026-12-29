from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from .paths import DATA_DIR


_LOCK = threading.RLock()
STORE_VERSION = 3
PLATFORMS = [
    {
        "id": "douyin",
        "name": "抖音",
        "url": "https://creator.douyin.com/",
        "mode": "official_api_reserved",
        "api_ready": False,
        "manual_supported": True,
    },
    {
        "id": "shipinhao",
        "name": "视频号",
        "url": "https://channels.weixin.qq.com/",
        "mode": "manual",
        "api_ready": False,
        "manual_supported": True,
    },
    {
        "id": "xiaohongshu",
        "name": "小红书",
        "url": "https://creator.xiaohongshu.com/",
        "mode": "manual",
        "api_ready": False,
        "manual_supported": True,
    },
    {
        "id": "kuaishou",
        "name": "快手",
        "url": "https://cp.kuaishou.com/",
        "mode": "official_api_reserved",
        "api_ready": False,
        "manual_supported": True,
    },
]
PLATFORM_MAP = {item["id"]: item for item in PLATFORMS}
POST_STATUSES = {"draft", "ready", "scheduled", "published", "failed"}
JOB_STATUSES = {
    "draft",
    "ready",
    "queued",
    "running",
    "partially_succeeded",
    "succeeded",
    "needs_manual",
    "paused",
    "failed",
    "cancelled",
    "archived",
}
TARGET_STATUSES = {
    "pending",
    "preflight",
    "waiting_schedule",
    "ready_manual",
    "uploading",
    "publishing",
    "verifying",
    "published",
    "retry_wait",
    "failed",
    "cancelled",
}
IP_MODES = {"none", "unique"}
PUBLISHING_ROLES = {"admin", "operator", "editor", "viewer", "worker"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_id(value: str) -> str:
    return "".join(ch for ch in str(value or "") if ch.isalnum() or ch in {"_", "-"})[:80]


def _safe_text(value: Any, length: int) -> str:
    return str(value or "").strip()[:length]


def _safe_json(value: Any, fallback: Any) -> Any:
    try:
        return json.loads(value) if value else fallback
    except Exception:
        return fallback


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _actor_id(actor: dict | None) -> str:
    actor = actor or {}
    return _safe_id(str(actor.get("sub") or actor.get("username") or "local")) or "local"


def _actor_name(actor: dict | None) -> str:
    actor = actor or {}
    return _safe_text(actor.get("username") or actor.get("sub") or "local", 60)


def _publishing_role(actor: dict | None, is_admin: bool) -> str:
    if is_admin:
        return "admin"
    actor = actor or {}
    role = str(actor.get("publishing_role") or "").strip().lower()
    if role in PUBLISHING_ROLES:
        return role
    return "viewer"


def _require_publishing_role(actor: dict | None, is_admin: bool, allowed: set[str]) -> str:
    role = _publishing_role(actor, is_admin)
    if role not in allowed:
        allowed_text = "、".join(sorted(allowed))
        raise ValueError(f"当前发布角色为 {role}，需要 {allowed_text} 权限")
    return role


def _platform(value: str) -> str:
    return value if value in PLATFORM_MAP else "douyin"


def _platforms(values: Any) -> list[str]:
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list):
        values = []
    result: list[str] = []
    for value in values:
        item = _platform(str(value or ""))
        if item not in result:
            result.append(item)
    return result or ["douyin"]


def _filename(value: str) -> str:
    name = Path(str(value or "")).name
    if Path(name).suffix.lower() not in {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm", ".jpg", ".jpeg", ".png", ".webp"}:
        return ""
    return name[:180]


def publishing_path() -> Path:
    override = os.getenv("YUNYU_PUBLISHING_PATH", "").strip()
    return Path(override) if override else DATA_DIR / "publishing.json"


def publishing_db_path() -> Path:
    override = os.getenv("YUNYU_PUBLISHING_DB_PATH", "").strip()
    if override:
        return Path(override)
    legacy_override = os.getenv("YUNYU_PUBLISHING_PATH", "").strip()
    if legacy_override:
        legacy_path = Path(legacy_override)
        return legacy_path.with_name(f"{legacy_path.stem}.sqlite3")
    # Keep publishing migrations isolated from the content-agent database by
    # default. Tests and deployments can explicitly point both domains at a
    # shared SQLite file when that is part of their storage contract.
    return DATA_DIR / "publishing.db"


class PublishingStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else publishing_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._import_legacy_once()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _init_schema(self) -> None:
        with _LOCK, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS publishing_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS publishing_platforms (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    api_ready INTEGER NOT NULL DEFAULT 0,
                    manual_supported INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS publishing_accounts (
                    id TEXT PRIMARY KEY,
                    operating_account_id TEXT NOT NULL,
                    project_id TEXT NOT NULL DEFAULT '',
                    platform TEXT NOT NULL,
                    name TEXT NOT NULL,
                    homepage TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    scope TEXT NOT NULL DEFAULT 'personal',
                    archived INTEGER NOT NULL DEFAULT 0,
                    owner_id TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    login_status TEXT NOT NULL DEFAULT 'unknown',
                    last_login_check_at TEXT NOT NULL DEFAULT '',
                    last_login_error TEXT NOT NULL DEFAULT '',
                    bound_ip TEXT NOT NULL DEFAULT '',
                    ip_binding_mode TEXT NOT NULL DEFAULT 'none',
                    egress_ip TEXT NOT NULL DEFAULT '',
                    ip_health TEXT NOT NULL DEFAULT 'unknown',
                    last_probe_at TEXT NOT NULL DEFAULT '',
                    environment_risk_score INTEGER NOT NULL DEFAULT 0,
                    environment_risk_level TEXT NOT NULL DEFAULT 'unknown',
                    tags_json TEXT NOT NULL DEFAULT '[]'
                );
                CREATE INDEX IF NOT EXISTS idx_publishing_accounts_scope
                    ON publishing_accounts(operating_account_id, archived, updated_at);
                CREATE TABLE IF NOT EXISTS publishing_account_endpoints (
                    account_id TEXT PRIMARY KEY REFERENCES publishing_accounts(id) ON DELETE CASCADE,
                    endpoint_ref TEXT NOT NULL DEFAULT '',
                    health TEXT NOT NULL DEFAULT 'unknown',
                    egress_ip TEXT NOT NULL DEFAULT '',
                    last_checked_at TEXT NOT NULL DEFAULT '',
                    last_error TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS publishing_jobs (
                    id TEXT PRIMARY KEY,
                    operating_account_id TEXT NOT NULL,
                    project_id TEXT NOT NULL DEFAULT '',
                    owner_id TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'personal',
                    title TEXT NOT NULL DEFAULT '',
                    video_file TEXT NOT NULL DEFAULT '',
                    caption TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'draft',
                    scheduled_at TEXT NOT NULL DEFAULT '',
                    publish_url TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    archived INTEGER NOT NULL DEFAULT 0,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    max_retries INTEGER NOT NULL DEFAULT 3,
                    last_error TEXT NOT NULL DEFAULT '',
                    idempotency_key TEXT NOT NULL UNIQUE,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_publishing_jobs_queue
                    ON publishing_jobs(status, scheduled_at, updated_at);
                CREATE TABLE IF NOT EXISTS publishing_job_targets (
                    id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL REFERENCES publishing_jobs(id) ON DELETE CASCADE,
                    publishing_account_id TEXT NOT NULL DEFAULT '',
                    platform TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    title TEXT NOT NULL DEFAULT '',
                    caption TEXT NOT NULL DEFAULT '',
                    cover_file TEXT NOT NULL DEFAULT '',
                    hashtags_json TEXT NOT NULL DEFAULT '[]',
                    location TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    publish_url TEXT NOT NULL DEFAULT '',
                    error_text TEXT NOT NULL DEFAULT '',
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    scheduled_at TEXT NOT NULL DEFAULT '',
                    idempotency_key TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_publishing_targets_job
                    ON publishing_job_targets(job_id, status, updated_at);
                CREATE TABLE IF NOT EXISTS publishing_job_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL REFERENCES publishing_jobs(id) ON DELETE CASCADE,
                    target_id TEXT NOT NULL DEFAULT '',
                    actor_id TEXT NOT NULL DEFAULT '',
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_publishing_events_job
                    ON publishing_job_events(job_id, sequence);
                CREATE TABLE IF NOT EXISTS publishing_audit_logs (
                    id TEXT PRIMARY KEY,
                    actor_id TEXT NOT NULL,
                    operating_account_id TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    resource_type TEXT NOT NULL,
                    resource_id TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS publishing_workers (
                    worker_id TEXT PRIMARY KEY,
                    state TEXT NOT NULL DEFAULT 'idle',
                    last_seen_at TEXT NOT NULL,
                    last_error TEXT NOT NULL DEFAULT '',
                    last_claimed_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_publishing_audit_time
                    ON publishing_audit_logs(operating_account_id, created_at);
                CREATE TABLE IF NOT EXISTS publishing_credentials (
                    id TEXT PRIMARY KEY,
                    platform TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    secret_ref TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'not_configured',
                    scopes_json TEXT NOT NULL DEFAULT '[]',
                    expires_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Existing installations predate the explicit job scope field.
            # Add it in place so old publishing databases get the same
            # owner/team enforcement as new databases.
            job_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(publishing_jobs)").fetchall()}
            if "scope" not in job_columns:
                conn.execute("ALTER TABLE publishing_jobs ADD COLUMN scope TEXT NOT NULL DEFAULT 'personal'")
            now = _now()
            for item in PLATFORMS:
                conn.execute(
                    """INSERT INTO publishing_platforms
                    (id, name, url, mode, api_ready, manual_supported, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET name=excluded.name, url=excluded.url,
                    mode=excluded.mode, manual_supported=excluded.manual_supported,
                    updated_at=excluded.updated_at""",
                    (
                        item["id"], item["name"], item["url"], item["mode"],
                        1 if item["api_ready"] else 0,
                        1 if item["manual_supported"] else 0,
                        now,
                    ),
                )

    def _import_legacy_once(self) -> None:
        with _LOCK, self._connect() as conn:
            marker = conn.execute(
                "SELECT value FROM publishing_meta WHERE key='legacy_imported'"
            ).fetchone()
            if marker:
                return
            path = publishing_path()
            report = {
                "status": "no_source",
                "source_path": str(path),
                "backup_path": "",
                "imported_at": _now(),
                "source": {"accounts": 0, "posts": 0, "targets": 0},
                "imported": {"accounts": 0, "jobs": 0, "targets": 0},
                "validation": {
                    "accounts_count_match": True,
                    "posts_count_match": True,
                    "targets_count_match": True,
                    "duplicate_account_ids": 0,
                    "duplicate_post_ids": 0,
                    "invalid_records": 0,
                    "missing_target_accounts": 0,
                },
            }
            if path.exists():
                backup_path = self._backup_legacy_json(path)
                report["backup_path"] = str(backup_path)
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    raise ValueError("发布 JSON 数据损坏，已停止迁移，请先备份并修复 data/publishing.json。") from exc
                if not isinstance(data, dict):
                    raise ValueError("发布 JSON 数据格式无效，已停止迁移。")
                source_accounts = [item for item in data.get("accounts") or [] if isinstance(item, dict)]
                source_posts = [item for item in data.get("posts") or [] if isinstance(item, dict)]
                source_account_ids = [
                    _safe_id(str(item.get("id") or ""))
                    for item in source_accounts
                    if _safe_id(str(item.get("id") or ""))
                ]
                source_post_ids = [
                    _safe_id(str(item.get("id") or ""))
                    for item in source_posts
                    if _safe_id(str(item.get("id") or ""))
                ]
                source_target_count = sum(
                    len(item.get("account_ids") or [])
                    for item in source_posts
                    if isinstance(item.get("account_ids"), list)
                )
                report["status"] = "completed"
                report["source"] = {
                    "accounts": len(source_accounts),
                    "posts": len(source_posts),
                    "targets": source_target_count,
                }
                report["validation"].update(
                    {
                        "duplicate_account_ids": len(source_account_ids) - len(set(source_account_ids)),
                        "duplicate_post_ids": len(source_post_ids) - len(set(source_post_ids)),
                        "invalid_records": (len(data.get("accounts") or []) - len(source_accounts))
                        + (len(data.get("posts") or []) - len(source_posts)),
                    }
                )
                before_accounts = int(conn.execute("SELECT COUNT(*) FROM publishing_accounts").fetchone()[0])
                before_jobs = int(conn.execute("SELECT COUNT(*) FROM publishing_jobs").fetchone()[0])
                before_targets = int(conn.execute("SELECT COUNT(*) FROM publishing_job_targets").fetchone()[0])
                for account in data.get("accounts") or []:
                    if isinstance(account, dict):
                        self._insert_legacy_account(conn, account)
                for post in data.get("posts") or []:
                    if isinstance(post, dict):
                        self._insert_legacy_post(conn, post)
                after_accounts = int(conn.execute("SELECT COUNT(*) FROM publishing_accounts").fetchone()[0])
                after_jobs = int(conn.execute("SELECT COUNT(*) FROM publishing_jobs").fetchone()[0])
                after_targets = int(conn.execute("SELECT COUNT(*) FROM publishing_job_targets").fetchone()[0])
                imported = {
                    "accounts": after_accounts - before_accounts,
                    "jobs": after_jobs - before_jobs,
                    "targets": after_targets - before_targets,
                }
                missing_target_accounts = int(
                    conn.execute(
                        """SELECT COUNT(*)
                        FROM publishing_job_targets t
                        LEFT JOIN publishing_accounts a ON a.id=t.publishing_account_id
                        WHERE a.id IS NULL"""
                    ).fetchone()[0]
                )
                report["imported"] = imported
                report["validation"].update(
                    {
                        "accounts_count_match": imported["accounts"] == len(set(source_account_ids)),
                        "posts_count_match": imported["jobs"] == len(set(source_post_ids)),
                        "targets_count_match": imported["targets"] == source_target_count,
                        "missing_target_accounts": missing_target_accounts,
                    }
                )
                if not all(
                    (
                        report["validation"]["accounts_count_match"],
                        report["validation"]["posts_count_match"],
                        report["validation"]["targets_count_match"],
                        report["validation"]["duplicate_account_ids"] == 0,
                        report["validation"]["duplicate_post_ids"] == 0,
                        report["validation"]["invalid_records"] == 0,
                        report["validation"]["missing_target_accounts"] == 0,
                    )
                ):
                    report["status"] = "completed_with_warnings"
            conn.execute(
                "INSERT OR REPLACE INTO publishing_meta(key, value) VALUES('legacy_imported', ?)",
                (_now(),),
            )
            conn.execute(
                "INSERT OR REPLACE INTO publishing_meta(key, value) VALUES('legacy_import_report', ?)",
                (_json(report),),
            )

    @staticmethod
    def _backup_legacy_json(path: Path) -> Path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_dir = path.parent / f"{path.stem}.migration-backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_path = backup_dir / f"{path.name}.{timestamp}.bak"
        shutil.copy2(path, backup_path)
        return backup_path

    def migration_report(self) -> dict:
        with _LOCK, self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM publishing_meta WHERE key='legacy_import_report'"
            ).fetchone()
            return _safe_json(row["value"], {"status": "unknown"}) if row else {"status": "unknown"}

    def _insert_legacy_account(self, conn: sqlite3.Connection, item: dict) -> None:
        account_id = _safe_id(str(item.get("id") or "")) or uuid4().hex[:12]
        now = _safe_text(item.get("updated_at") or item.get("created_at") or _now(), 80)
        conn.execute(
            """INSERT OR IGNORE INTO publishing_accounts
            (id, operating_account_id, project_id, platform, name, homepage, notes, scope,
             archived, owner_id, created_by, created_at, updated_at, tags_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                account_id,
                _safe_text(item.get("operating_account_id"), 100),
                _safe_text(item.get("project_id"), 80),
                _platform(str(item.get("platform") or "douyin")),
                _safe_text(item.get("name") or "未命名账号", 60),
                _safe_text(item.get("homepage"), 240),
                _safe_text(item.get("notes"), 500),
                "team" if item.get("scope") == "team" else "personal",
                1 if item.get("archived") else 0,
                _safe_id(str(item.get("owner_id") or item.get("created_by") or "local")) or "local",
                _safe_text(item.get("created_by") or "local", 60),
                _safe_text(item.get("created_at") or now, 80),
                now,
                _json(item.get("tags") if isinstance(item.get("tags"), list) else []),
            ),
        )

    def _insert_legacy_post(self, conn: sqlite3.Connection, item: dict) -> None:
        job_id = _safe_id(str(item.get("id") or "")) or uuid4().hex[:12]
        now = _safe_text(item.get("updated_at") or item.get("created_at") or _now(), 80)
        old_status = str(item.get("status") or "draft")
        status = {"scheduled": "queued", "published": "succeeded", "failed": "failed"}.get(old_status, old_status)
        account_ids = item.get("account_ids") if isinstance(item.get("account_ids"), list) else []
        conn.execute(
            """INSERT OR IGNORE INTO publishing_jobs
            (id, operating_account_id, project_id, owner_id, title, video_file, caption,
             status, scheduled_at, publish_url, notes, payload_json, archived, idempotency_key,
             created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                job_id,
                _safe_text(item.get("operating_account_id"), 100),
                _safe_text(item.get("project_id"), 80),
                _safe_id(str(item.get("owner_id") or item.get("created_by") or "local")) or "local",
                _safe_text(item.get("title"), 120),
                _filename(str(item.get("video_file") or "")),
                _safe_text(item.get("caption"), 3000),
                status if status in JOB_STATUSES else "draft",
                _safe_text(item.get("scheduled_at"), 40),
                _safe_text(item.get("publish_url"), 240),
                _safe_text(item.get("notes"), 1000),
                _json({"legacy_status": old_status}),
                1 if item.get("archived") else 0,
                f"legacy:{job_id}",
                _safe_text(item.get("created_by") or "local", 60),
                _safe_text(item.get("created_at") or now, 80),
                now,
            ),
        )
        platforms = _platforms(item.get("platforms"))
        for index, account_id in enumerate(account_ids):
            account = conn.execute(
                "SELECT platform FROM publishing_accounts WHERE id=?", (_safe_id(str(account_id)),)
            ).fetchone()
            platform = str(account["platform"]) if account else platforms[min(index, len(platforms) - 1)]
            conn.execute(
                """INSERT OR IGNORE INTO publishing_job_targets
                (id, job_id, publishing_account_id, platform, status, title, caption,
                 publish_url, scheduled_at, idempotency_key, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    f"{job_id}-target-{index + 1}",
                    job_id,
                    _safe_id(str(account_id)),
                    platform,
                    "published" if old_status == "published" else "failed" if old_status == "failed" else "pending",
                    _safe_text(item.get("title"), 120),
                    _safe_text(item.get("caption"), 3000),
                    _safe_text(item.get("publish_url"), 240),
                    _safe_text(item.get("scheduled_at"), 40),
                    f"legacy:{job_id}:{index + 1}",
                    _safe_text(item.get("created_at") or now, 80),
                    now,
                ),
            )

    def _row_account(self, row: sqlite3.Row) -> dict:
        item = dict(row)
        item["archived"] = bool(item.get("archived"))
        item["tags"] = _safe_json(item.pop("tags_json", "[]"), [])
        return item

    def _row_target(self, row: sqlite3.Row) -> dict:
        item = dict(row)
        item["hashtags"] = _safe_json(item.pop("hashtags_json", "[]"), [])
        return item

    def _row_job(self, row: sqlite3.Row, conn: sqlite3.Connection) -> dict:
        item = dict(row)
        item["archived"] = bool(item.get("archived"))
        item["payload"] = _safe_json(item.pop("payload_json", "{}"), {})
        targets = conn.execute(
            "SELECT * FROM publishing_job_targets WHERE job_id=? ORDER BY created_at, id",
            (item["id"],),
        ).fetchall()
        item["targets"] = [self._row_target(target) for target in targets]
        item["account_ids"] = [target["publishing_account_id"] for target in item["targets"] if target["publishing_account_id"]]
        item["platforms"] = list(dict.fromkeys(target["platform"] for target in item["targets"])) or ["douyin"]
        item["target_summary"] = {
            "total": len(item["targets"]),
            "published": sum(target["status"] == "published" for target in item["targets"]),
            "failed": sum(target["status"] == "failed" for target in item["targets"]),
            "manual": sum(target["status"] == "ready_manual" for target in item["targets"]),
            "pending": sum(target["status"] in {"pending", "preflight", "waiting_schedule"} for target in item["targets"]),
        }
        return item

    def _accessible(self, row: sqlite3.Row, actor: dict | None, is_admin: bool) -> bool:
        if is_admin:
            return True
        role = _publishing_role(actor, is_admin)
        if role == "worker":
            return True
        if str(row["owner_id"] or "") == _actor_id(actor):
            return True
        return str(row["scope"] or "personal") == "team" and role in {"operator", "editor", "viewer"}

    def _audit(self, conn: sqlite3.Connection, actor: dict | None, operating_account_id: str, action: str, resource_type: str, resource_id: str, payload: dict | None = None) -> None:
        conn.execute(
            """INSERT INTO publishing_audit_logs
            (id, actor_id, operating_account_id, action, resource_type, resource_id, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (uuid4().hex, _actor_id(actor), operating_account_id, action, resource_type, resource_id, _json(payload or {}), _now()),
        )

    def _event(self, conn: sqlite3.Connection, job_id: str, event_type: str, payload: dict | None = None, target_id: str = "", actor_id: str = "") -> None:
        conn.execute(
            """INSERT INTO publishing_job_events
            (job_id, target_id, actor_id, event_type, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (job_id, target_id, actor_id, event_type, _json(payload or {}), _now()),
        )

    def list_platforms(self) -> list[dict]:
        with _LOCK, self._connect() as conn:
            rows = conn.execute("SELECT * FROM publishing_platforms ORDER BY id").fetchall()
            return [{**dict(row), "api_ready": bool(row["api_ready"]), "manual_supported": bool(row["manual_supported"])} for row in rows]

    def list_accounts(self, operating_account_id: str, actor: dict | None, is_admin: bool, include_archived: bool = False) -> list[dict]:
        with _LOCK, self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM publishing_accounts
                WHERE operating_account_id=? AND (? OR archived=0)
                ORDER BY updated_at DESC, name""",
                (operating_account_id, 1 if include_archived else 0),
            ).fetchall()
            return [self._row_account(row) for row in rows if self._accessible(row, actor, is_admin)]

    def save_account(self, payload: dict, actor: dict | None, is_admin: bool, operating_account_id: str) -> dict:
        _require_publishing_role(actor, is_admin, {"admin", "operator"})
        account_id = _safe_id(str(payload.get("id") or "")) or uuid4().hex[:12]
        now = _now()
        with _LOCK, self._connect() as conn:
            existing = conn.execute("SELECT * FROM publishing_accounts WHERE id=?", (account_id,)).fetchone()
            if existing and str(existing["operating_account_id"]) != operating_account_id:
                raise ValueError("发布账号不属于当前运营账号")
            if existing and not self._accessible(existing, actor, is_admin):
                raise ValueError("无权修改这个发布账号")
            scope = (
                str(existing["scope"] or "personal") if existing
                else "team" if is_admin and payload.get("scope") == "team"
                else "personal"
            )
            owner_id = str(existing["owner_id"]) if existing else _actor_id(actor)
            created_at = str(existing["created_at"]) if existing else now
            data = (
                account_id,
                operating_account_id,
                _safe_text(payload.get("project_id") or (existing["project_id"] if existing else ""), 80),
                _platform(str(payload.get("platform") or (existing["platform"] if existing else "douyin"))),
                _safe_text(payload.get("name") or (existing["name"] if existing else "未命名账号"), 60),
                _safe_text(payload.get("homepage") or (existing["homepage"] if existing else ""), 240),
                _safe_text(payload.get("notes") or (existing["notes"] if existing else ""), 500),
                scope,
                1 if payload.get("archived", bool(existing["archived"]) if existing else False) else 0,
                owner_id,
                str(existing["created_by"]) if existing else _actor_name(actor),
                created_at,
                now,
            )
            conn.execute(
                """INSERT INTO publishing_accounts
                (id, operating_account_id, project_id, platform, name, homepage, notes, scope,
                 archived, owner_id, created_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET project_id=excluded.project_id, platform=excluded.platform,
                name=excluded.name, homepage=excluded.homepage, notes=excluded.notes, scope=excluded.scope,
                archived=excluded.archived, updated_at=excluded.updated_at""",
                data,
            )
            self._audit(conn, actor, operating_account_id, "account.saved", "account", account_id, {"platform": data[3]})
            return self._row_account(conn.execute("SELECT * FROM publishing_accounts WHERE id=?", (account_id,)).fetchone())

    def archive_account(self, account_id: str, archived: bool, actor: dict | None, is_admin: bool, operating_account_id: str) -> dict:
        _require_publishing_role(actor, is_admin, {"admin", "operator"})
        with _LOCK, self._connect() as conn:
            row = conn.execute("SELECT * FROM publishing_accounts WHERE id=?", (_safe_id(account_id),)).fetchone()
            if not row or str(row["operating_account_id"]) != operating_account_id or not self._accessible(row, actor, is_admin):
                raise ValueError("发布账号不存在或无权操作")
            conn.execute("UPDATE publishing_accounts SET archived=?, updated_at=? WHERE id=?", (1 if archived else 0, _now(), row["id"]))
            self._audit(conn, actor, operating_account_id, "account.archived" if archived else "account.restored", "account", row["id"])
            return self._row_account(conn.execute("SELECT * FROM publishing_accounts WHERE id=?", (row["id"],)).fetchone())

    def delete_account(self, account_id: str, actor: dict | None, is_admin: bool, operating_account_id: str) -> dict:
        _require_publishing_role(actor, is_admin, {"admin", "operator"})
        with _LOCK, self._connect() as conn:
            row = conn.execute("SELECT * FROM publishing_accounts WHERE id=?", (_safe_id(account_id),)).fetchone()
            if row and (str(row["operating_account_id"]) != operating_account_id or not self._accessible(row, actor, is_admin)):
                raise ValueError("发布账号不存在或无权操作")
            if row:
                conn.execute("DELETE FROM publishing_accounts WHERE id=?", (row["id"],))
                self._audit(conn, actor, operating_account_id, "account.deleted", "account", row["id"])
            return {"deleted": 1 if row else 0}

    def get_account(self, account_id: str, operating_account_id: str, actor: dict | None, is_admin: bool) -> dict:
        with _LOCK, self._connect() as conn:
            row = conn.execute("SELECT * FROM publishing_accounts WHERE id=?", (_safe_id(account_id),)).fetchone()
            if not row or str(row["operating_account_id"]) != operating_account_id or not self._accessible(row, actor, is_admin):
                raise ValueError("发布账号不存在或无权操作")
            return self._row_account(row)

    def update_probe(self, account_id: str, operating_account_id: str, actor: dict | None, is_admin: bool, payload: dict) -> dict:
        _require_publishing_role(actor, is_admin, {"admin", "operator", "worker"})
        account = self.get_account(account_id, operating_account_id, actor, is_admin)
        egress_ip = _safe_text(payload.get("egress_ip") or payload.get("ip"), 80)
        probe_ok = bool(payload.get("ok", bool(egress_ip)))
        status = "healthy" if probe_ok else "failed"
        bound_mode = str(account.get("ip_binding_mode") or "none")
        bound_ip = str(account.get("bound_ip") or "")
        ip_mismatch = bound_mode == "unique" and (not egress_ip or egress_ip != bound_ip)
        if ip_mismatch:
            status = "mismatch"
        risk = 3 if ip_mismatch else 0 if status == "healthy" and bound_mode == "unique" else 1 if status == "healthy" else 2
        risk_level = "high" if risk >= 2 else "medium" if risk == 1 else "low"
        with _LOCK, self._connect() as conn:
            now = _now()
            conn.execute(
                """UPDATE publishing_accounts SET egress_ip=?, ip_health=?, last_probe_at=?,
                last_login_check_at=COALESCE(NULLIF(last_login_check_at, ''), last_login_check_at),
                environment_risk_score=?, environment_risk_level=?, updated_at=? WHERE id=?""",
                (egress_ip, status, now, risk, risk_level, now, account["id"]),
            )
            conn.execute(
                """INSERT INTO publishing_account_endpoints(account_id, egress_ip, health, last_checked_at, last_error)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(account_id) DO UPDATE SET egress_ip=excluded.egress_ip, health=excluded.health,
                last_checked_at=excluded.last_checked_at, last_error=excluded.last_error""",
                (account["id"], egress_ip, status, now, _safe_text(payload.get("error"), 300)),
            )
            self._audit(conn, actor, operating_account_id, "account.probed", "account", account["id"], {"egress_ip": egress_ip, "status": status})
            if ip_mismatch:
                affected_jobs = conn.execute(
                    """SELECT DISTINCT j.id
                    FROM publishing_jobs j
                    JOIN publishing_job_targets t ON t.job_id=j.id
                    WHERE j.operating_account_id=? AND t.publishing_account_id=?
                      AND j.status IN ('queued', 'running')""",
                    (operating_account_id, account["id"]),
                ).fetchall()
                for job in affected_jobs:
                    note = "严格 IP 绑定检测到出口变化，已暂停任务，需重新确认绑定。"
                    conn.execute(
                        "UPDATE publishing_jobs SET status='paused', last_error=?, updated_at=? WHERE id=?",
                        (note, now, job["id"]),
                    )
                    self._event(
                        conn,
                        job["id"],
                        "job.paused",
                        {"reason": "ip_binding_changed", "account_id": account["id"], "egress_ip": egress_ip, "bound_ip": bound_ip},
                        actor_id=_actor_id(actor),
                    )
                    self._audit(
                        conn,
                        actor,
                        operating_account_id,
                        "job.paused.ip_binding_changed",
                        "job",
                        job["id"],
                        {"account_id": account["id"]},
                    )
            return self._row_account(conn.execute("SELECT * FROM publishing_accounts WHERE id=?", (account["id"],)).fetchone())

    def update_login_status(self, account_id: str, operating_account_id: str, actor: dict | None, is_admin: bool, status: str, error: str = "") -> dict:
        _require_publishing_role(actor, is_admin, {"admin", "operator", "worker"})
        allowed = {"unknown", "logged_in", "logged_out", "expired", "failed"}
        status = status if status in allowed else "unknown"
        account = self.get_account(account_id, operating_account_id, actor, is_admin)
        with _LOCK, self._connect() as conn:
            now = _now()
            conn.execute(
                """UPDATE publishing_accounts SET login_status=?, last_login_check_at=?,
                last_login_error=?, updated_at=? WHERE id=?""",
                (status, now, _safe_text(error, 400), now, account["id"]),
            )
            self._audit(
                conn,
                actor,
                operating_account_id,
                "account.login_status_changed",
                "account",
                account["id"],
                {"status": status, "has_error": bool(error)},
            )
            return self._row_account(conn.execute("SELECT * FROM publishing_accounts WHERE id=?", (account["id"],)).fetchone())

    def bind_ip(self, account_id: str, operating_account_id: str, actor: dict | None, is_admin: bool, mode: str, ip: str = "") -> dict:
        _require_publishing_role(actor, is_admin, {"admin", "operator"})
        mode = mode if mode in IP_MODES else "none"
        account = self.get_account(account_id, operating_account_id, actor, is_admin)
        ip = _safe_text(ip or account.get("egress_ip"), 80)
        if mode == "unique" and not re.fullmatch(r"[0-9a-fA-F:.]{3,80}", ip):
            raise ValueError("严格 IP 绑定需要先完成出口检测")
        with _LOCK, self._connect() as conn:
            if mode == "unique":
                conflict = conn.execute(
                    """SELECT id, name FROM publishing_accounts
                    WHERE bound_ip=? AND ip_binding_mode='unique' AND archived=0 AND id<>?""",
                    (ip, account["id"]),
                ).fetchone()
                if conflict:
                    raise ValueError(f"出口 IP 已绑定到其他账号：{conflict['name']}")
            conn.execute(
                "UPDATE publishing_accounts SET bound_ip=?, ip_binding_mode=?, updated_at=? WHERE id=?",
                (ip if mode == "unique" else "", mode, _now(), account["id"]),
            )
            self._audit(conn, actor, operating_account_id, "account.ip_binding_changed", "account", account["id"], {"mode": mode, "ip_set": bool(ip)})
            return self._row_account(conn.execute("SELECT * FROM publishing_accounts WHERE id=?", (account["id"],)).fetchone())

    def save_job(self, payload: dict, project_id: str, actor: dict | None, is_admin: bool, operating_account_id: str) -> dict:
        _require_publishing_role(actor, is_admin, {"admin", "operator", "editor"})
        job_id = _safe_id(str(payload.get("id") or "")) or uuid4().hex[:12]
        now = _now()
        account_ids = [_safe_id(str(item)) for item in (payload.get("account_ids") or []) if _safe_id(str(item))]
        with _LOCK, self._connect() as conn:
            existing = conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (job_id,)).fetchone()
            if existing and (str(existing["operating_account_id"]) != operating_account_id or not self._accessible(existing, actor, is_admin)):
                raise ValueError("无权修改这个发布任务")
            if existing and not is_admin and str(existing["scope"] or "personal") == "team" and _publishing_role(actor, is_admin) not in {"operator", "editor"}:
                raise ValueError("当前角色只能查看团队发布任务")
            for account_id in account_ids:
                account = conn.execute("SELECT * FROM publishing_accounts WHERE id=?", (account_id,)).fetchone()
                if not account or str(account["operating_account_id"]) != operating_account_id or not self._accessible(account, actor, is_admin):
                    raise ValueError("发布账号不存在或无权使用")
            status = str(payload.get("status") or (existing["status"] if existing else "draft"))
            if status not in JOB_STATUSES and status not in POST_STATUSES:
                status = "draft"
            status = {"scheduled": "queued", "published": "succeeded"}.get(status, status)
            if status == "succeeded":
                raise ValueError("请在任务详情中逐个账号登记发布结果")
            job_scope = (
                str(existing["scope"] or "personal") if existing
                else "team" if account_ids and all(
                    str(conn.execute("SELECT scope FROM publishing_accounts WHERE id=?", (account_id,)).fetchone()[0] or "personal") == "team"
                    for account_id in account_ids
                ) else "personal"
            )
            title = _safe_text(payload.get("title") or (existing["title"] if existing else ""), 120)
            idempotency = str(existing["idempotency_key"]) if existing else f"job:{operating_account_id}:{job_id}"
            conn.execute(
                """INSERT INTO publishing_jobs
                (id, operating_account_id, project_id, owner_id, scope, title, video_file, caption, status,
                 scheduled_at, publish_url, notes, payload_json, archived, retry_count, max_retries,
                 last_error, idempotency_key, created_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 3, '', ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title, video_file=excluded.video_file,
                caption=excluded.caption, status=excluded.status, scheduled_at=excluded.scheduled_at,
                notes=excluded.notes, payload_json=excluded.payload_json, archived=excluded.archived,
                updated_at=excluded.updated_at""",
                (
                    job_id, operating_account_id, _safe_text(project_id, 80),
                    str(existing["owner_id"]) if existing else _actor_id(actor),
                    job_scope,
                    title, _filename(str(payload.get("video_file") or (existing["video_file"] if existing else ""))),
                    _safe_text(payload.get("caption") or (existing["caption"] if existing else ""), 3000),
                    status, _safe_text(payload.get("scheduled_at") or (existing["scheduled_at"] if existing else ""), 40),
                    _safe_text(payload.get("publish_url") or (existing["publish_url"] if existing else ""), 240),
                    _safe_text(payload.get("notes") or (existing["notes"] if existing else ""), 1000),
                    _json(payload.get("payload") if isinstance(payload.get("payload"), dict) else {}),
                    1 if payload.get("archived", bool(existing["archived"]) if existing else False) else 0,
                    idempotency, str(existing["created_by"]) if existing else _actor_name(actor),
                    str(existing["created_at"]) if existing else now, now,
                ),
            )
            if existing:
                conn.execute("DELETE FROM publishing_job_targets WHERE job_id=?", (job_id,))
            platforms = _platforms(payload.get("platforms"))
            overrides = payload.get("target_overrides") if isinstance(payload.get("target_overrides"), dict) else {}
            for index, account_id in enumerate(account_ids):
                account = conn.execute("SELECT * FROM publishing_accounts WHERE id=?", (account_id,)).fetchone()
                if not account:
                    continue
                platform = str(account["platform"])
                override = overrides.get(account_id) if isinstance(overrides.get(account_id), dict) else {}
                target_id = f"{job_id}-target-{index + 1}"
                target_status = "published" if status == "succeeded" else "pending"
                conn.execute(
                    """INSERT INTO publishing_job_targets
                    (id, job_id, publishing_account_id, platform, status, title, caption, cover_file,
                     hashtags_json, location, notes, publish_url, scheduled_at, idempotency_key, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        target_id, job_id, account_id, platform, target_status,
                        _safe_text(override.get("title") or title, 120),
                        _safe_text(override.get("caption") or payload.get("caption") or "", 3000),
                        _filename(str(override.get("cover_file") or payload.get("cover_file") or "")),
                        _json(override.get("hashtags") if isinstance(override.get("hashtags"), list) else payload.get("hashtags") if isinstance(payload.get("hashtags"), list) else []),
                        _safe_text(override.get("location") or payload.get("location"), 120),
                        _safe_text(override.get("notes") or payload.get("notes"), 1000),
                        _safe_text(payload.get("publish_url"), 240) if target_status == "published" else "",
                        _safe_text(payload.get("scheduled_at"), 40),
                        f"{idempotency}:target:{account_id}",
                        str(existing["created_at"]) if existing else now,
                        now,
                    ),
                )
            self._event(conn, job_id, "job.saved", {"status": status, "target_count": len(account_ids)}, actor_id=_actor_id(actor))
            self._audit(conn, actor, operating_account_id, "job.saved", "job", job_id, {"status": status, "platforms": platforms})
            return self._row_job(conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (job_id,)).fetchone(), conn)

    def _get_job(self, conn: sqlite3.Connection, job_id: str, operating_account_id: str, actor: dict | None, is_admin: bool) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (_safe_id(job_id),)).fetchone()
        if not row or str(row["operating_account_id"]) != operating_account_id:
            raise ValueError("发布任务不存在或无权操作")
        if not self._accessible(row, actor, is_admin):
            raise ValueError("发布任务不存在或无权操作")
        return row

    def list_jobs(self, operating_account_id: str, actor: dict | None, is_admin: bool, include_archived: bool = False) -> list[dict]:
        with _LOCK, self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM publishing_jobs
                WHERE operating_account_id=? AND (? OR archived=0)
                  AND (? OR owner_id=? OR scope='team')
                ORDER BY COALESCE(NULLIF(scheduled_at,''), created_at) DESC, updated_at DESC""",
                (
                    operating_account_id, 1 if include_archived else 0,
                    1 if is_admin or _publishing_role(actor, is_admin) == "worker" else 0,
                    _actor_id(actor),
                ),
            ).fetchall()
            role = _publishing_role(actor, is_admin)
            return [
                self._row_job(row, conn) for row in rows
                if is_admin or role == "worker" or str(row["owner_id"] or "") == _actor_id(actor) or (str(row["scope"] or "personal") == "team" and role in {"operator", "editor", "viewer"})
            ]

    def get_job(self, job_id: str, operating_account_id: str, actor: dict | None, is_admin: bool) -> dict:
        with _LOCK, self._connect() as conn:
            return self._row_job(self._get_job(conn, job_id, operating_account_id, actor, is_admin), conn)

    def set_job_status(self, job_id: str, status: str, operating_account_id: str, actor: dict | None, is_admin: bool, note: str = "") -> dict:
        status = str(status or "").strip()
        if status not in JOB_STATUSES:
            raise ValueError("发布任务状态不正确")
        role = _publishing_role(actor, is_admin)
        if role == "worker":
            allowed = {"paused", "failed"}
        elif status in {"draft", "ready"}:
            allowed = {"admin", "operator", "editor"}
        else:
            allowed = {"admin", "operator"}
        _require_publishing_role(actor, is_admin, allowed)
        with _LOCK, self._connect() as conn:
            row = self._get_job(conn, job_id, operating_account_id, actor, is_admin)
            if status == "succeeded":
                raise ValueError("请在任务详情中逐个账号登记发布结果")
            conn.execute("UPDATE publishing_jobs SET status=?, last_error=?, updated_at=? WHERE id=?", (status, _safe_text(note, 800) if status == "failed" else "", _now(), row["id"]))
            if status == "cancelled":
                conn.execute("UPDATE publishing_job_targets SET status='cancelled', updated_at=? WHERE job_id=? AND status NOT IN ('published','cancelled')", (_now(), row["id"]))
            self._event(conn, row["id"], f"job.{status}", {"note": _safe_text(note, 800)}, actor_id=_actor_id(actor))
            self._audit(conn, actor, operating_account_id, f"job.{status}", "job", row["id"], {"note": _safe_text(note, 300)})
            return self._row_job(conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (row["id"],)).fetchone(), conn)

    def queue_job(self, job_id: str, operating_account_id: str, actor: dict | None, is_admin: bool) -> dict:
        _require_publishing_role(actor, is_admin, {"admin", "operator"})
        job = self.get_job(job_id, operating_account_id, actor, is_admin)
        if not job["targets"]:
            raise ValueError("请至少选择一个发布账号")
        return self.set_job_status(job_id, "queued", operating_account_id, actor, is_admin)

    def retry_job(self, job_id: str, operating_account_id: str, actor: dict | None, is_admin: bool) -> dict:
        _require_publishing_role(actor, is_admin, {"admin", "operator"})
        with _LOCK, self._connect() as conn:
            row = self._get_job(conn, job_id, operating_account_id, actor, is_admin)
            retry_count = int(row["retry_count"] or 0)
            max_retries = int(row["max_retries"] or 3)
            if retry_count >= max_retries:
                raise ValueError(f"已达到最大重试次数（{max_retries} 次）")
            now = _now()
            conn.execute(
                """UPDATE publishing_jobs
                SET status='queued', retry_count=retry_count+1, last_error='', updated_at=?
                WHERE id=?""",
                (now, row["id"]),
            )
            conn.execute(
                """UPDATE publishing_job_targets
                SET status='pending', error_text='', updated_at=?
                WHERE job_id=? AND status IN ('failed', 'retry_wait', 'ready_manual')""",
                (now, row["id"]),
            )
            self._event(conn, row["id"], "job.retry", {"retry_count": retry_count + 1}, actor_id=_actor_id(actor))
            self._audit(conn, actor, operating_account_id, "job.retry", "job", row["id"], {"retry_count": retry_count + 1})
            return self._row_job(conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (row["id"],)).fetchone(), conn)

    def update_target_status(self, target_id: str, status: str, operating_account_id: str, actor: dict | None, is_admin: bool, publish_url: str = "", error: str = "") -> dict:
        if status not in TARGET_STATUSES:
            raise ValueError("账号子任务状态不正确")
        role = _publishing_role(actor, is_admin)
        if role == "worker":
            if status not in {"preflight", "waiting_schedule", "uploading", "publishing", "verifying", "retry_wait", "failed"}:
                raise ValueError("Worker 不能确认人工发布结果")
        else:
            _require_publishing_role(actor, is_admin, {"admin", "operator"})
            if status not in {"published", "failed"}:
                raise ValueError("人工登记只允许选择发布成功或发布失败")
        with _LOCK, self._connect() as conn:
            target = conn.execute(
                """SELECT t.*, j.operating_account_id, j.id AS parent_job_id
                FROM publishing_job_targets t JOIN publishing_jobs j ON j.id=t.job_id
                WHERE t.id=?""",
                (_safe_id(target_id),),
            ).fetchone()
            if not target or str(target["operating_account_id"]) != operating_account_id:
                raise ValueError("账号子任务不存在或无权操作")
            job = self._get_job(conn, target["parent_job_id"], operating_account_id, actor, is_admin)
            if role != "worker" and not is_admin and str(job["scope"] or "personal") == "team" and role == "viewer":
                raise ValueError("当前角色只能查看团队发布任务")
            conn.execute(
                "UPDATE publishing_job_targets SET status=?, publish_url=?, error_text=?, updated_at=? WHERE id=?",
                (status, _safe_text(publish_url, 240), _safe_text(error, 800), _now(), target["id"]),
            )
            self._event(conn, job["id"], f"target.{status}", {"status": status, "error": _safe_text(error, 400)}, target["id"], _actor_id(actor))
            targets = conn.execute("SELECT status FROM publishing_job_targets WHERE job_id=?", (job["id"],)).fetchall()
            statuses = [str(item["status"]) for item in targets]
            if statuses and all(item == "published" for item in statuses):
                parent_status = "succeeded"
            elif any(item == "published" for item in statuses) and any(item not in {"published", "cancelled"} for item in statuses):
                parent_status = "partially_succeeded"
            elif any(item == "ready_manual" for item in statuses):
                parent_status = "needs_manual"
            elif any(item == "failed" for item in statuses) and not any(item in {"pending", "preflight", "waiting_schedule", "retry_wait"} for item in statuses):
                parent_status = "failed"
            else:
                parent_status = str(job["status"])
            # Preserve the legacy single-account publish URL on the parent job.
            # For multi-account jobs there is no single representative URL; the
            # per-target URLs remain authoritative.
            parent_publish_url = ""
            if len(targets) == 1 and status == "published":
                parent_publish_url = _safe_text(publish_url, 240)
            conn.execute(
                "UPDATE publishing_jobs SET status=?, last_error=?, publish_url=CASE WHEN ? != '' THEN ? ELSE publish_url END, updated_at=? WHERE id=?",
                (parent_status, _safe_text(error, 800), parent_publish_url, parent_publish_url, _now(), job["id"]),
            )
            return self._row_job(conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (job["id"],)).fetchone(), conn)

    def list_events(self, job_id: str, operating_account_id: str, actor: dict | None, is_admin: bool, after: int = 0, limit: int = 250) -> list[dict]:
        with _LOCK, self._connect() as conn:
            self._get_job(conn, job_id, operating_account_id, actor, is_admin)
            rows = conn.execute(
                "SELECT * FROM publishing_job_events WHERE job_id=? AND sequence>? ORDER BY sequence LIMIT ?",
                (_safe_id(job_id), max(0, int(after)), max(1, min(int(limit), 500))),
            ).fetchall()
            return [{**dict(row), "payload": _safe_json(row["payload_json"], {})} for row in rows]

    def stream_events(self, job_id: str, operating_account_id: str, actor: dict | None, is_admin: bool, after: int = 0) -> Iterator[str]:
        cursor = max(0, int(after))
        idle = 0
        while idle < 150:
            events = self.list_events(job_id, operating_account_id, actor, is_admin, cursor)
            if events:
                idle = 0
                for event in events:
                    cursor = int(event["sequence"])
                    yield f"id: {cursor}\nevent: {event['event_type']}\ndata: {_json(event)}\n\n"
            else:
                idle += 1
                try:
                    job = self.get_job(job_id, operating_account_id, actor, is_admin)
                except ValueError:
                    break
                if job["status"] in {"succeeded", "failed", "cancelled", "archived"}:
                    break
                if idle % 15 == 0:
                    yield ": keep-alive\n\n"
                time.sleep(0.2)

    def audit(self, operating_account_id: str, actor: dict | None, is_admin: bool, limit: int = 200) -> list[dict]:
        _require_publishing_role(actor, is_admin, {"admin"})
        with _LOCK, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM publishing_audit_logs WHERE operating_account_id=? ORDER BY created_at DESC LIMIT ?",
                (operating_account_id, max(1, min(int(limit), 500))),
            ).fetchall()
            if is_admin:
                return [{**dict(row), "payload": _safe_json(row["payload_json"], {})} for row in rows]
            return [
                {**dict(row), "payload": _safe_json(row["payload_json"], {})}
                for row in rows if str(row["actor_id"]) == _actor_id(actor)
            ]

    def health(self) -> dict:
        with _LOCK, self._connect() as conn:
            counts = {}
            for table in ("publishing_accounts", "publishing_jobs", "publishing_job_targets", "publishing_job_events", "publishing_audit_logs"):
                counts[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            queued = int(conn.execute("SELECT COUNT(*) FROM publishing_jobs WHERE status='queued'").fetchone()[0])
            now = datetime.now(timezone.utc).timestamp()
            workers = []
            for row in conn.execute("SELECT * FROM publishing_workers ORDER BY worker_id").fetchall():
                item = dict(row)
                try:
                    age_seconds = max(0, int(now - datetime.fromisoformat(str(item["last_seen_at"]).replace("Z", "+00:00")).timestamp()))
                except (TypeError, ValueError, OSError):
                    age_seconds = 10**9
                item["age_seconds"] = age_seconds
                item["online"] = age_seconds <= 30
                item["reported_state"] = item["state"]
                item["state"] = item["state"] if item["online"] else "offline"
                workers.append(item)
            return {"ok": True, "storage": "sqlite", "db_path": str(self.path), "counts": counts, "queued_jobs": queued, "workers": workers}

    def heartbeat_worker(self, worker_id: str, state: str = "idle", claimed_count: int = 0, error: str = "") -> None:
        safe_worker_id = _safe_text(worker_id, 100) or "worker"
        safe_state = state if state in {"idle", "running", "error"} else "idle"
        with _LOCK, self._connect() as conn:
            conn.execute(
                """INSERT INTO publishing_workers(worker_id, state, last_seen_at, last_error, last_claimed_count)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(worker_id) DO UPDATE SET state=excluded.state, last_seen_at=excluded.last_seen_at,
                    last_error=excluded.last_error, last_claimed_count=excluded.last_claimed_count""",
                (safe_worker_id, safe_state, _now(), _safe_text(error, 400), max(0, int(claimed_count))),
            )

    def record_job_event(self, job_id: str, operating_account_id: str, actor: dict | None, is_admin: bool, event_type: str, payload: dict | None = None) -> dict:
        with _LOCK, self._connect() as conn:
            row = self._get_job(conn, job_id, operating_account_id, actor, is_admin)
            self._event(conn, row["id"], _safe_text(event_type, 100), payload or {}, actor_id=_actor_id(actor))
            return self._row_job(row, conn)

    def recover_stale_jobs(self, worker_id: str, max_age_seconds: int = 600) -> list[str]:
        cutoff = time.time() - max(30, int(max_age_seconds))
        recovered: list[str] = []
        with _LOCK, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM publishing_jobs WHERE status='running'"
            ).fetchall()
            for row in rows:
                try:
                    updated_at = datetime.fromisoformat(str(row["updated_at"]).replace("Z", "+00:00")).timestamp()
                except (TypeError, ValueError, OSError):
                    updated_at = 0
                if updated_at > cutoff:
                    continue
                now = _now()
                note = "Worker 未完成任务，已恢复到排队状态。"
                conn.execute(
                    """UPDATE publishing_jobs
                    SET status='queued', last_error=?, updated_at=?
                    WHERE id=? AND status='running'""",
                    (note, now, row["id"]),
                )
                conn.execute(
                    """UPDATE publishing_job_targets
                    SET status='pending', error_text='', updated_at=?
                    WHERE job_id=? AND status IN ('preflight', 'uploading', 'publishing', 'verifying', 'retry_wait')""",
                    (now, row["id"]),
                )
                self._event(conn, row["id"], "worker.recovered", {"worker_id": worker_id, "reason": "stale_running"}, actor_id=worker_id)
                self._audit(conn, {"sub": worker_id}, str(row["operating_account_id"]), "worker.recovered", "job", row["id"], {})
                recovered.append(str(row["id"]))
        return recovered

    def claim_due_jobs(self, worker_id: str, limit: int = 10) -> list[dict]:
        now = _now()
        with _LOCK, self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM publishing_jobs
                WHERE status='queued' AND (scheduled_at='' OR scheduled_at<=?)
                ORDER BY COALESCE(NULLIF(scheduled_at,''), created_at) LIMIT ?""",
                (now, max(1, min(limit, 50))),
            ).fetchall()
            claimed: list[dict] = []
            for row in rows:
                updated = conn.execute(
                    "UPDATE publishing_jobs SET status='running', updated_at=? WHERE id=? AND status='queued'",
                    (_now(), row["id"]),
                ).rowcount
                if updated:
                    self._event(conn, row["id"], "worker.claimed", {"worker_id": _safe_text(worker_id, 100)}, actor_id=worker_id)
                    claimed.append(self._row_job(conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (row["id"],)).fetchone(), conn))
            return claimed

    def prepare_manual_job(self, job: dict, worker_id: str) -> dict:
        with _LOCK, self._connect() as conn:
            row = self._get_job(
                conn,
                job["id"],
                job["operating_account_id"],
                {"sub": worker_id, "publishing_role": "worker"},
                False,
            )
            now = _now()
            changed = 0
            for target in conn.execute(
                "SELECT * FROM publishing_job_targets WHERE job_id=? ORDER BY created_at, id",
                (row["id"],),
            ).fetchall():
                if str(target["status"]) not in {"pending", "preflight", "waiting_schedule"}:
                    continue
                conn.execute(
                    "UPDATE publishing_job_targets SET status='ready_manual', updated_at=? WHERE id=?",
                    (now, target["id"]),
                )
                self._event(conn, row["id"], "target.ready_manual", {"status": "ready_manual"}, str(target["id"]), worker_id)
                changed += 1
            conn.execute(
                "UPDATE publishing_jobs SET status='needs_manual', last_error='', updated_at=? WHERE id=?",
                (now, row["id"]),
            )
            self._event(conn, row["id"], "job.needs_manual", {"target_count": changed}, actor_id=worker_id)
            self._audit(conn, {"sub": worker_id}, job["operating_account_id"], "job.needs_manual", "job", row["id"], {"target_count": changed})
            return self._row_job(conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (row["id"],)).fetchone(), conn)


_STORE_CACHE: dict[str, PublishingStore] = {}


def _store() -> PublishingStore:
    key = str(publishing_db_path().resolve())
    with _LOCK:
        if key not in _STORE_CACHE:
            _STORE_CACHE[key] = PublishingStore(Path(key))
        return _STORE_CACHE[key]


def list_publishing(project_id: str = "", actor: dict | None = None, is_admin: bool = False, include_archived: bool = False, operating_account_id: str = "", legacy_operating_account_id: str = "") -> dict:
    store = _store()
    accounts = store.list_accounts(operating_account_id, actor, is_admin, include_archived)
    jobs = store.list_jobs(operating_account_id, actor, is_admin, include_archived)
    posts = []
    for job in jobs:
        if project_id and str(job.get("project_id") or "") != project_id:
            continue
        status = {"queued": "scheduled", "succeeded": "published", "needs_manual": "ready", "partially_succeeded": "failed"}.get(job["status"], job["status"])
        posts.append({
            "id": job["id"], "operating_account_id": job["operating_account_id"], "project_id": job["project_id"],
            "video_file": job["video_file"], "title": job["title"], "caption": job["caption"],
            "platforms": job["platforms"], "account_ids": job["account_ids"], "scheduled_at": job["scheduled_at"],
            "status": status if status in POST_STATUSES else "draft", "publish_url": job["publish_url"],
            "notes": job["notes"], "archived": job["archived"], "owner_id": job["owner_id"],
            "scope": job.get("scope") or "personal",
            "created_by": job["created_by"], "created_at": job["created_at"], "updated_at": job["updated_at"],
            "job_status": job["status"], "targets": job["targets"], "target_summary": job["target_summary"],
        })
    return {"platforms": PLATFORMS, "accounts": accounts, "posts": posts}


def save_account(payload: dict, actor: dict | None = None, is_admin: bool = False, operating_account_id: str = "") -> dict:
    return _store().save_account(payload, actor, is_admin, operating_account_id)


def clone_account(account_id: str, actor: dict | None = None, is_admin: bool = False, operating_account_id: str = "") -> dict:
    existing = _store().get_account(account_id, operating_account_id, actor, is_admin)
    payload = {**existing, "id": "", "name": f"{existing['name']} 副本"[:60], "archived": False, "scope": "personal"}
    return save_account(payload, actor, is_admin, operating_account_id)


def archive_account(account_id: str, archived: bool = True, actor: dict | None = None, is_admin: bool = False, operating_account_id: str = "") -> dict:
    return _store().archive_account(account_id, archived, actor, is_admin, operating_account_id)


def delete_account(account_id: str, actor: dict | None = None, is_admin: bool = False, operating_account_id: str = "") -> dict:
    return _store().delete_account(account_id, actor, is_admin, operating_account_id)


def save_post(payload: dict, project_id: str, actor: dict | None = None, is_admin: bool = False, operating_account_id: str = "") -> dict:
    return _legacy_post(_store().save_job(payload, project_id, actor, is_admin, operating_account_id))


def clone_post(post_id: str, actor: dict | None = None, is_admin: bool = False, operating_account_id: str = "") -> dict:
    existing = _store().get_job(post_id, operating_account_id, actor, is_admin)
    payload = {**existing, "id": "", "status": "draft", "scheduled_at": "", "publish_url": "", "account_ids": existing["account_ids"], "platforms": existing["platforms"]}
    return save_post(payload, str(existing.get("project_id") or ""), actor, is_admin, operating_account_id)


def archive_post(post_id: str, archived: bool = True, actor: dict | None = None, is_admin: bool = False, operating_account_id: str = "") -> dict:
    _require_publishing_role(actor, is_admin, {"admin", "operator", "editor"})
    job = _store().get_job(post_id, operating_account_id, actor, is_admin)
    with _LOCK, _store()._connect() as conn:
        conn.execute("UPDATE publishing_jobs SET archived=?, status=?, updated_at=? WHERE id=?", (1 if archived else 0, "archived" if archived else "draft", _now(), job["id"]))
        _store()._audit(conn, actor, operating_account_id, "job.archived" if archived else "job.restored", "job", job["id"])
        return _legacy_post(_store()._row_job(conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (job["id"],)).fetchone(), conn))


def update_post_status(post_id: str, status: str, publish_url: str = "", notes: str = "", actor: dict | None = None, is_admin: bool = False, operating_account_id: str = "") -> dict:
    mapped = {"draft": "draft", "ready": "ready", "scheduled": "queued", "published": "succeeded", "failed": "failed"}.get(status, status)
    if mapped == "succeeded":
        job = _store().get_job(post_id, operating_account_id, actor, is_admin)
        if len(job.get("targets") or []) != 1:
            raise ValueError("多账号任务请在详情中逐个账号登记发布结果")
        job = _store().update_target_status(
            str(job["targets"][0]["id"]), "published", operating_account_id,
            actor, is_admin, publish_url=publish_url,
        )
        if notes:
            with _LOCK, _store()._connect() as conn:
                conn.execute("UPDATE publishing_jobs SET notes=?, updated_at=? WHERE id=?", (_safe_text(notes, 1000), _now(), post_id))
                job = _store()._row_job(conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (post_id,)).fetchone(), conn)
        return _legacy_post(job)
    job = _store().set_job_status(post_id, mapped, operating_account_id, actor, is_admin, notes)
    if publish_url:
        with _LOCK, _store()._connect() as conn:
            conn.execute("UPDATE publishing_jobs SET publish_url=?, notes=?, updated_at=? WHERE id=?", (_safe_text(publish_url, 240), _safe_text(notes, 1000), _now(), post_id))
            job = _store()._row_job(conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (post_id,)).fetchone(), conn)
    return _legacy_post(job)


def _legacy_post(job: dict) -> dict:
    status = {
        "queued": "scheduled",
        "running": "scheduled",
        "succeeded": "published",
        "needs_manual": "ready",
        "partially_succeeded": "failed",
    }.get(str(job.get("status") or ""), str(job.get("status") or "draft"))
    return {
        "id": job.get("id", ""),
        "operating_account_id": job.get("operating_account_id", ""),
        "project_id": job.get("project_id", ""),
        "video_file": job.get("video_file", ""),
        "title": job.get("title", ""),
        "caption": job.get("caption", ""),
        "platforms": job.get("platforms") or ["douyin"],
        "account_ids": job.get("account_ids") or [],
        "scheduled_at": job.get("scheduled_at", ""),
        "status": status if status in POST_STATUSES else "draft",
        "publish_url": job.get("publish_url", ""),
        "notes": job.get("notes", ""),
        "archived": bool(job.get("archived")),
        "owner_id": job.get("owner_id", ""),
        "scope": job.get("scope") or "personal",
        "created_by": job.get("created_by", ""),
        "created_at": job.get("created_at", ""),
        "updated_at": job.get("updated_at", ""),
        "job_status": job.get("status", ""),
        "targets": job.get("targets") or [],
        "target_summary": job.get("target_summary") or {},
    }


def list_publishing_jobs(operating_account_id: str, actor: dict | None = None, is_admin: bool = False, include_archived: bool = False) -> list[dict]:
    return _store().list_jobs(operating_account_id, actor, is_admin, include_archived)


def list_publishing_capabilities() -> dict:
    store = _store()
    return {
        "platforms": store.list_platforms(),
        "automation_boundary": {
            "official_api_only": True,
            "browser_automation": False,
            "fingerprint_spoofing": False,
            "automation_stealth": False,
            "detection_bypass": False,
        },
    }


def get_publishing_job(job_id: str, operating_account_id: str, actor: dict | None = None, is_admin: bool = False) -> dict:
    return _store().get_job(job_id, operating_account_id, actor, is_admin)


def queue_publishing_job(job_id: str, operating_account_id: str, actor: dict | None = None, is_admin: bool = False) -> dict:
    return _store().queue_job(job_id, operating_account_id, actor, is_admin)


def pause_publishing_job(job_id: str, operating_account_id: str, actor: dict | None = None, is_admin: bool = False) -> dict:
    return _store().set_job_status(job_id, "paused", operating_account_id, actor, is_admin)


def retry_publishing_job(job_id: str, operating_account_id: str, actor: dict | None = None, is_admin: bool = False) -> dict:
    return _store().retry_job(job_id, operating_account_id, actor, is_admin)


def probe_publishing_account(account_id: str, operating_account_id: str, payload: dict, actor: dict | None = None, is_admin: bool = False) -> dict:
    return _store().update_probe(account_id, operating_account_id, actor, is_admin, payload)


def bind_account_ip(account_id: str, operating_account_id: str, mode: str, ip: str = "", actor: dict | None = None, is_admin: bool = False) -> dict:
    return _store().bind_ip(account_id, operating_account_id, actor, is_admin, mode, ip)


def update_publishing_login_status(account_id: str, operating_account_id: str, status: str, actor: dict | None = None, is_admin: bool = False, error: str = "") -> dict:
    return _store().update_login_status(account_id, operating_account_id, actor, is_admin, status, error)


def update_publishing_target(target_id: str, operating_account_id: str, status: str, actor: dict | None = None, is_admin: bool = False, publish_url: str = "", error: str = "") -> dict:
    return _store().update_target_status(target_id, status, operating_account_id, actor, is_admin, publish_url, error)


def list_publishing_events(job_id: str, operating_account_id: str, actor: dict | None = None, is_admin: bool = False, after: int = 0) -> list[dict]:
    return _store().list_events(job_id, operating_account_id, actor, is_admin, after)


def stream_publishing_events(job_id: str, operating_account_id: str, actor: dict | None = None, is_admin: bool = False, after: int = 0) -> Iterator[str]:
    return _store().stream_events(job_id, operating_account_id, actor, is_admin, after)


def list_publishing_audit(operating_account_id: str, actor: dict | None = None, is_admin: bool = False, limit: int = 200) -> list[dict]:
    return _store().audit(operating_account_id, actor, is_admin, limit)


def publishing_health() -> dict:
    return _store().health()


def migrate_publishing_json() -> dict:
    store = _store()
    data = store.health()
    return {
        "ok": True,
        "database": str(store.path),
        "legacy_file": str(publishing_path()),
        "report": store.migration_report(),
        "health": data,
    }
