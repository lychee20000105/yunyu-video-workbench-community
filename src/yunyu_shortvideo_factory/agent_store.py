from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import statistics
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from uuid import uuid4

from .paths import DATA_DIR
from .settings import load_settings


AGENT_DB_PATH = DATA_DIR / "agent" / "agent.db"
SCHEMA_VERSION = 8
MAX_AGENT_INPUT_CHARS = 32_000
MAX_AGENT_INPUT_BYTES = 128 * 1024
MAX_ACCOUNT_INTAKE_BYTES = 128 * 1024
# Obsidian is a user-controlled local tree. Keep manual sync bounded so one
# oversized note or an unexpectedly large vault cannot monopolize the API.
MAX_OBSIDIAN_DOCUMENTS = 2_500
MAX_OBSIDIAN_DOCUMENT_BYTES = 512 * 1024
MAX_OBSIDIAN_TOTAL_BYTES = 64 * 1024 * 1024
MAX_KNOWLEDGE_SEARCH_CANDIDATES = 300
CHEAT_SOURCE_REF = "77b903f9aa17c1a9a60ab57ef64ab9eba8a41cba"
HANA_SOURCE_REF = "1aa50490873b7862ee77692d7af55f6d8ff62432"
OPENCLAW_SOURCE_REF = "ba826be268a75a63014021e040e8c960866b9d4f"
DEFAULT_OBSIDIAN_VAULT = Path.home() / "Documents" / "Obsidian" / "云屿AI工作知识库"
OBSIDIAN_INCLUDED_PREFIXES = (
    "01_云屿摄影",
    "02_本地商家运营",
    "03_AI办公教学",
    "04_SOP话术与模板",
    "05_案例复盘",
    "06_小云记忆",
    "09_摄影工作室运营广州学习",
)
OBSIDIAN_EXCLUDED_PREFIXES = (
    ".obsidian",
    "07_file_index",
    "07_本地文件索引",
    "08_收件箱",
    "10_内部资料",
    "99_系统与维护",
)

SKILL_REGISTRY = [
    ("cheat-init", "账号初始化", "初始化账号、目标、内容形态和冷启动状态"),
    ("cheat-learn-from", "学习对标账号", "从有权使用的样本提炼结构与可迁移规律"),
    ("cheat-seed", "冷启动选题", "为新账号生成首批可验证选题"),
    ("cheat-score", "单稿评分", "按当前 rubric 对内容逐维评分"),
    ("cheat-score-blind", "隔离盲评", "在不读取真实数据的情况下独立评分"),
    ("cheat-predict", "发布前预测", "锁定发布前判断和验证目标"),
    ("cheat-shoot", "拍摄登记", "登记已拍摄但未发布内容"),
    ("cheat-publish", "发布登记", "记录发布平台、时间和链接"),
    ("cheat-retro", "数据复盘", "回收真实数据并对比发布前判断"),
    ("cheat-persona", "受众画像", "从评论、线索和复盘记录更新受众画像"),
    ("cheat-bump", "规则进化", "用历史样本验证 rubric 新版本"),
    ("cheat-recommend", "选题推荐", "根据候选池与生产节奏推荐下一条"),
    ("cheat-trends", "热点候选", "把公开热点或用户提供链接加入候选池"),
    ("cheat-status", "运营看板", "汇总待拍、待发、待复盘和规则状态"),
    ("cheat-migrate", "数据迁移", "升级内容运营数据结构并保留审计记录"),
]

INTERNAL_SKILLS = [
    ("yunyu-topic-matrix", "云屿选题矩阵", "按人群、场景、痛点、证据和转化目标生成可验证选题"),
    ("yunyu-humanize", "去 AI 味润色", "删除空话、套话和机械排比，保留真实口语与可核验细节"),
    ("yunyu-risk-check", "内容风险检查", "识别绝对化、虚假承诺、强导流和敏感表达"),
    ("yunyu-style-distill", "风格蒸馏", "从用户有权使用的样本提炼结构与语言习惯，不复制独特表达"),
    ("yunyu-content-calendar", "内容日历", "把选题、素材、负责人、状态、发布时间和复盘节点排成计划"),
    ("yunyu-weekly-report", "运营周报", "区分事实、计算与推断，汇总表现、漏斗和下一轮实验"),
    ("yunyu-account-diagnosis", "账号诊断", "从定位、人群、内容结构、信任和转化诊断账号"),
    ("yunyu-funnel-analysis", "转化漏斗", "分析播放、互动、私信、加微、到店、成交和金额"),
]

RUBRIC_SEEDS = {
    "cheat-opinion-video-v0": {
        "name": "Cheat on Content 观点视频 v0",
        "dimensions": [
            "ER 情感共鸣", "SR 社会议题共振", "HP 前三秒钩子", "QL 可传播金句",
            "NA 叙事弧线", "AB 受众广度", "SAT 表达层次",
        ],
    },
    "douyin-local-spoken": {
        "name": "抖音本地生活口播",
        "dimensions": ["目标人群相关性", "前三秒钩子", "真实细节", "信息推进", "信任证据", "口播自然度", "互动与转化"],
    },
    "xiaohongshu-photography": {
        "name": "小红书摄影内容",
        "dimensions": ["搜索需求", "封面标题", "痛点欲望", "视觉证据", "专业信任", "收藏价值", "咨询承接"],
    },
    "local-business-operations": {
        "name": "本地商家运营",
        "dimensions": ["本地相关性", "产品场景", "人物特点", "事实可信度", "到店动机", "私信线索", "可复制度"],
    },
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(value: Any, fallback: Any) -> Any:
    try:
        return json.loads(value) if value else fallback
    except Exception:
        return fallback


def _dimension_key(label: str) -> str:
    match = re.match(r"[A-Za-z0-9_]+", str(label or "").strip())
    return match.group(0).upper() if match else str(label or "").strip()


def _score_for_dimensions(scores: dict, dimensions: list[str]) -> tuple[float, list[str]]:
    values: list[float] = []
    missing: list[str] = []
    for label in dimensions:
        key = _dimension_key(label)
        value = scores.get(key, scores.get(label))
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            missing.append(label)
            continue
        values.append(max(0.0, min(5.0, float(value))))
    return (round(sum(values) / len(values), 4) if values else 0.0), missing


def _ranking_consistency(samples: list[tuple[str, float, float]]) -> float | None:
    if len(samples) < 2:
        return None
    agreement = 0
    comparisons = 0
    for index, left in enumerate(samples):
        for right in samples[index + 1 :]:
            previous_order = (left[1] > right[1]) - (left[1] < right[1])
            rescored_order = (left[2] > right[2]) - (left[2] < right[2])
            if previous_order == rescored_order:
                agreement += 1
            comparisons += 1
    return round(agreement / comparisons, 4) if comparisons else None


class _ClosingConnection(sqlite3.Connection):
    """Close SQLite handles when a ``with self._connect()`` block exits."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class AgentStore:
    def __init__(self, path: Path | None = None):
        override = os.getenv("YUNYU_AGENT_DB_PATH", "").strip()
        self.path = Path(override) if override else (path or AGENT_DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.path,
            timeout=30,
            check_same_thread=False,
            factory=_ClosingConnection,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_threads (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    project_id TEXT NOT NULL DEFAULT 'yunyu',
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    archived INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_threads_owner ON agent_threads(owner_id, archived, updated_at);
                CREATE TABLE IF NOT EXISTS agent_messages (
                    id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL REFERENCES agent_threads(id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_messages_thread ON agent_messages(thread_id, created_at);
                CREATE TABLE IF NOT EXISTS agent_runs (
                    id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL REFERENCES agent_threads(id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    input_text TEXT NOT NULL,
                    template_id TEXT NOT NULL DEFAULT '',
                    template_name TEXT NOT NULL DEFAULT '',
                    error_text TEXT NOT NULL DEFAULT '',
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_agent_runs_owner ON agent_runs(owner_id, created_at);
                CREATE TABLE IF NOT EXISTS agent_run_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_events_run ON agent_run_events(run_id, sequence);
                CREATE TABLE IF NOT EXISTS agent_artifacts (
                    id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL REFERENCES agent_threads(id) ON DELETE CASCADE,
                    run_id TEXT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_memories (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    project_id TEXT NOT NULL DEFAULT 'yunyu',
                    scope TEXT NOT NULL,
                    category TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_id TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    confidence REAL NOT NULL DEFAULT 0.8,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_memories_scope ON agent_memories(owner_id, project_id, scope, updated_at);
                CREATE TABLE IF NOT EXISTS agent_presets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    prompt TEXT NOT NULL,
                    source TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS knowledge_documents (
                    id TEXT PRIMARY KEY,
                    relative_path TEXT NOT NULL UNIQUE,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    source_mtime REAL NOT NULL,
                    indexed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS knowledge_syncs (
                    id TEXT PRIMARY KEY,
                    vault_path TEXT NOT NULL,
                    status TEXT NOT NULL,
                    indexed_count INTEGER NOT NULL,
                    skipped_count INTEGER NOT NULL,
                    error_text TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS content_items (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    project_id TEXT NOT NULL DEFAULT 'yunyu',
                    platform TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    status TEXT NOT NULL,
                    published_url TEXT NOT NULL DEFAULT '',
                    published_at TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_content_items_owner ON content_items(owner_id, status, updated_at);
                CREATE TABLE IF NOT EXISTS content_predictions (
                    id TEXT PRIMARY KEY,
                    content_id TEXT NOT NULL REFERENCES content_items(id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    rubric_key TEXT NOT NULL,
                    rubric_version INTEGER NOT NULL,
                    scores_json TEXT NOT NULL,
                    prediction_text TEXT NOT NULL,
                    reconstructed INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS content_metrics (
                    id TEXT PRIMARY KEY,
                    content_id TEXT NOT NULL REFERENCES content_items(id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    captured_at TEXT NOT NULL,
                    metrics_json TEXT NOT NULL,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS content_retrospectives (
                    id TEXT PRIMARY KEY,
                    content_id TEXT NOT NULL REFERENCES content_items(id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    result_text TEXT NOT NULL,
                    learnings_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS rubric_versions (
                    id TEXT PRIMARY KEY,
                    rubric_key TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    dimensions_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    validation_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    UNIQUE(rubric_key, version)
                );
                CREATE TABLE IF NOT EXISTS rubric_rescore_samples (
                    id TEXT PRIMARY KEY,
                    rubric_id TEXT NOT NULL REFERENCES rubric_versions(id) ON DELETE CASCADE,
                    prediction_id TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    previous_score REAL,
                    rescored_score REAL,
                    status TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rubric_rescore_rubric
                ON rubric_rescore_samples(rubric_id, status, created_at);
                CREATE TABLE IF NOT EXISTS skill_registry (
                    key TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    license TEXT NOT NULL,
                    source_ref TEXT NOT NULL,
                    adaptation_note TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_tool_runs (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    input_summary TEXT NOT NULL,
                    output_summary TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS user_preferences (
                    owner_id TEXT PRIMARY KEY,
                    preferences_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_drafts (
                    owner_id TEXT NOT NULL,
                    project_id TEXT NOT NULL DEFAULT 'yunyu',
                    draft_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(owner_id, project_id)
                );
                CREATE TABLE IF NOT EXISTS production_runs (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    project_id TEXT NOT NULL DEFAULT 'yunyu',
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    phase TEXT NOT NULL DEFAULT 'queued',
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    error_text TEXT NOT NULL DEFAULT '',
                    source_run_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_production_runs_owner
                ON production_runs(owner_id, project_id, created_at);
                CREATE TABLE IF NOT EXISTS production_run_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES production_runs(id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_production_events_run
                ON production_run_events(run_id, sequence);
                CREATE TABLE IF NOT EXISTS merchant_projects (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    visibility TEXT NOT NULL DEFAULT 'team',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS content_accounts (
                    id TEXT PRIMARY KEY,
                    merchant_project_id TEXT NOT NULL REFERENCES merchant_projects(id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT 'douyin',
                    visibility TEXT NOT NULL DEFAULT 'private',
                    status TEXT NOT NULL DEFAULT 'onboarding',
                    profile_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_content_accounts_owner
                ON content_accounts(owner_id, merchant_project_id, updated_at);
                CREATE TABLE IF NOT EXISTS account_members (
                    account_id TEXT NOT NULL REFERENCES content_accounts(id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'operator',
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(account_id, owner_id)
                );
                CREATE TABLE IF NOT EXISTS account_series (
                    id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES content_accounts(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS account_intake_versions (
                    id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES content_accounts(id) ON DELETE CASCADE,
                    version INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'draft',
                    completed_step INTEGER NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(account_id, version)
                );
                CREATE TABLE IF NOT EXISTS account_observations (
                    id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES content_accounts(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL,
                    statement TEXT NOT NULL,
                    direction TEXT NOT NULL DEFAULT 'unknown',
                    status TEXT NOT NULL DEFAULT 'open',
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    source_content_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_account_observations_status
                ON account_observations(account_id, status, created_at);
                CREATE TABLE IF NOT EXISTS account_states (
                    account_id TEXT NOT NULL REFERENCES content_accounts(id) ON DELETE CASCADE,
                    state_key TEXT NOT NULL,
                    state_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(account_id, state_key)
                );
                """
            )
            for table in (
                "agent_threads", "agent_runs", "agent_artifacts", "agent_memories",
                "content_items", "content_predictions", "content_metrics", "content_retrospectives",
                "workflow_drafts", "production_runs", "production_run_events",
            ):
                self._ensure_column(conn, table, "account_id", "TEXT NOT NULL DEFAULT ''")
                self._ensure_column(conn, table, "series_id", "TEXT NOT NULL DEFAULT ''")
            conn.execute(
                """UPDATE production_runs SET status='failed', phase='interrupted',
                error_text='服务重启中断了任务，请重新生成。', completed_at=?, updated_at=?
                WHERE status IN ('queued', 'running')""",
                (_now(), _now()),
            )
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(skill_registry)").fetchall()}
            if "adaptation_note" not in columns:
                conn.execute("ALTER TABLE skill_registry ADD COLUMN adaptation_note TEXT NOT NULL DEFAULT ''")
            run_columns = {row["name"] for row in conn.execute("PRAGMA table_info(agent_runs)").fetchall()}
            if "template_id" not in run_columns:
                conn.execute("ALTER TABLE agent_runs ADD COLUMN template_id TEXT NOT NULL DEFAULT ''")
            if "template_name" not in run_columns:
                conn.execute("ALTER TABLE agent_runs ADD COLUMN template_name TEXT NOT NULL DEFAULT ''")
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            self._migrate_legacy_accounts(conn)
            self._repair_internal_project_bindings(conn)
            for key, name, description in SKILL_REGISTRY:
                conn.execute(
                    """INSERT INTO skill_registry
                    (key, name, description, source_url, license, source_ref, adaptation_note, enabled, updated_at)
                    VALUES (?, ?, ?, ?, 'MIT', ?, '按云屿内容运营数据契约本地化重写；不执行上游安装脚本。', 1, ?)
                    ON CONFLICT(key) DO UPDATE SET source_ref=excluded.source_ref,
                    adaptation_note=excluded.adaptation_note, updated_at=excluded.updated_at""",
                    (key, name, description, "https://github.com/XBuilderLAB/cheat-on-content", CHEAT_SOURCE_REF, _now()),
                )
            for row in (
                ("reference-hana-agent", "HanaAgent 架构参考", "会话、记忆、技能隔离、服务端优先与渐进披露参考", "https://github.com/lilimozi/openhanako", "Apache-2.0", HANA_SOURCE_REF),
                ("reference-openclaw", "OpenClaw 架构参考", "本地控制平面、会话隔离、工作区与安全默认值参考", "https://github.com/openclaw/openclaw", "MIT", OPENCLAW_SOURCE_REF),
            ):
                conn.execute(
                    """INSERT INTO skill_registry
                    (key, name, description, source_url, license, source_ref, adaptation_note, enabled, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, '仅参考公开架构思想；未复制代码、品牌或界面。', 0, ?)
                    ON CONFLICT(key) DO UPDATE SET source_ref=excluded.source_ref,
                    adaptation_note=excluded.adaptation_note, updated_at=excluded.updated_at""",
                    (*row, _now()),
                )

    @staticmethod
    def _ensure_column(conn: sqlite3.Connection, table: str, name: str, definition: str) -> None:
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if name not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

    @staticmethod
    def _migrate_legacy_accounts(conn: sqlite3.Connection) -> None:
        """Create compatibility accounts without merging one user's accounts."""
        now = _now()
        pairs: set[tuple[str, str]] = set()
        for table in ("agent_threads", "agent_memories", "content_items", "workflow_drafts", "production_runs"):
            rows = conn.execute(f"SELECT DISTINCT owner_id, project_id FROM {table} WHERE account_id='' OR account_id IS NULL").fetchall()
            pairs.update((str(row[0] or "local_admin"), str(row[1] or "yunyu")) for row in rows)
        if not pairs:
            pairs.add(("local_admin", "yunyu"))
        for owner_id, project_id in sorted(pairs):
            merchant_id = f"merchant-{hashlib.sha1(project_id.encode()).hexdigest()[:16]}"
            account_id = f"account-{hashlib.sha1(f'{owner_id}:{project_id}'.encode()).hexdigest()[:16]}"
            conn.execute(
                "INSERT OR IGNORE INTO merchant_projects(id, project_id, name, owner_id, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?)",
                (merchant_id, project_id, project_id, owner_id, now, now),
            )
            conn.execute(
                "INSERT OR IGNORE INTO content_accounts(id, merchant_project_id, owner_id, name, platform, status, profile_json, created_at, updated_at) VALUES(?, ?, ?, ?, 'douyin', 'needs_review', ?, ?, ?)",
                (account_id, merchant_id, owner_id, f"{project_id} 内容账号", _json({"legacy": True, "needs_intake": True}), now, now),
            )
            conn.execute(
                "INSERT OR IGNORE INTO account_members(account_id, owner_id, role, created_at) VALUES(?, ?, 'owner', ?)",
                (account_id, owner_id, now),
            )
            conn.execute(
                "INSERT OR IGNORE INTO account_intake_versions(id, account_id, version, status, completed_step, payload_json, created_at, updated_at) VALUES(?, ?, 1, 'needs_review', 0, ?, ?, ?)",
                (f"intake-{account_id}-v1", account_id, _json({"legacy": True}), now, now),
            )
            for table in ("agent_threads", "agent_memories", "content_items", "workflow_drafts", "production_runs"):
                conn.execute(f"UPDATE {table} SET account_id=? WHERE account_id='' AND owner_id=? AND project_id=?", (account_id, owner_id, project_id))
            conn.execute(
                "UPDATE agent_runs SET account_id=? WHERE account_id='' AND owner_id=? AND thread_id IN (SELECT id FROM agent_threads WHERE owner_id=? AND project_id=?)",
                (account_id, owner_id, owner_id, project_id),
            )
            conn.execute(
                "UPDATE agent_artifacts SET account_id=? WHERE account_id='' AND owner_id=? AND thread_id IN (SELECT id FROM agent_threads WHERE owner_id=? AND project_id=?)",
                (account_id, owner_id, owner_id, project_id),
            )
            for table in ("content_predictions", "content_metrics", "content_retrospectives"):
                conn.execute(
                    f"UPDATE {table} SET account_id=? WHERE account_id='' AND owner_id=? AND content_id IN (SELECT id FROM content_items WHERE owner_id=? AND project_id=?)",
                    (account_id, owner_id, owner_id, project_id),
                )
            conn.execute(
                "UPDATE production_run_events SET account_id=? WHERE account_id='' AND owner_id=? AND run_id IN (SELECT id FROM production_runs WHERE owner_id=? AND project_id=?)",
                (account_id, owner_id, owner_id, project_id),
            )
            for key, name, description in INTERNAL_SKILLS:
                conn.execute(
                    """INSERT INTO skill_registry
                    (key, name, description, source_url, license, source_ref, adaptation_note, enabled, updated_at)
                    VALUES (?, ?, ?, 'local://yunyu-content-agent', 'Proprietary', 'v1.0.0', '云屿本地业务规则，开箱即用。', 1, ?)
                    ON CONFLICT(key) DO UPDATE SET description=excluded.description,
                    source_ref=excluded.source_ref, adaptation_note=excluded.adaptation_note, updated_at=excluded.updated_at""",
                    (key, name, description, _now()),
                )
            for key, seed in RUBRIC_SEEDS.items():
                conn.execute(
                    """INSERT OR IGNORE INTO rubric_versions
                    (id, rubric_key, version, name, dimensions_json, status, validation_json, created_at)
                    VALUES (?, ?, 1, ?, ?, 'cold_start', '{}', ?)""",
                    (f"rubric-{key}-v1", key, seed["name"], _json(seed["dimensions"]), _now()),
                )

    @staticmethod
    def _repair_internal_project_bindings(conn: sqlite3.Connection) -> None:
        """Repair legacy compatibility rows that used account-scoped storage keys as projects.

        Before account isolation was finalized, some legacy rows used values such as
        ``yunyu::account-...`` as a storage key.  The migration treated that value as
        a merchant project and created an account bound to a project that can never be
        selected from the project registry.  The account itself and all of its content
        are still valid; only the merchant-project foreign key is wrong.
        """
        rows = conn.execute(
            """
            SELECT child.id AS child_id, parent.id AS parent_id
            FROM merchant_projects child
            JOIN merchant_projects parent
              ON parent.project_id = substr(child.project_id, 1, instr(child.project_id, '::') - 1)
            WHERE instr(child.project_id, '::') > 0
              AND child.id <> parent.id
            """
        ).fetchall()
        for row in rows:
            child_id = str(row["child_id"] or "")
            parent_id = str(row["parent_id"] or "")
            if not child_id or not parent_id or child_id == parent_id:
                continue
            conn.execute(
                "UPDATE content_accounts SET merchant_project_id=? WHERE merchant_project_id=?",
                (parent_id, child_id),
            )
            conn.execute("DELETE FROM merchant_projects WHERE id=?", (child_id,))
            try:
                legacy_agents = load_settings().get("script_agents", [])
            except Exception:
                legacy_agents = []
            for agent in legacy_agents if isinstance(legacy_agents, list) else []:
                name = str(agent.get("name") or "").strip()[:100]
                prompt = str(agent.get("prompt") or "").strip()
                if not name or not prompt:
                    continue
                preset_id = f"preset-{hashlib.sha1(name.encode('utf-8')).hexdigest()[:20]}"
                conn.execute(
                    """INSERT INTO agent_presets(id, name, prompt, source, enabled, created_at, updated_at)
                    VALUES(?, ?, ?, 'legacy_script_agents', 1, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET prompt=excluded.prompt, updated_at=excluded.updated_at""",
                    (preset_id, name, prompt, _now(), _now()),
                )

    @staticmethod
    def _row(row: sqlite3.Row | None, json_fields: Iterable[str] = ()) -> dict | None:
        if row is None:
            return None
        result = dict(row)
        for field in json_fields:
            if field in result:
                result[field.removesuffix("_json")] = _loads(result.pop(field), {} if field != "learnings_json" else [])
        for field in ("archived", "cancel_requested", "pinned", "reconstructed", "enabled"):
            if field in result:
                result[field] = bool(result[field])
        return result

    def list_accounts(
        self,
        owner_id: str,
        *,
        is_admin: bool = False,
        project_id: str = "",
        include_archived: bool = False,
    ) -> list[dict]:
        sql = """
            SELECT a.*, m.project_id AS merchant_project_code, m.name AS merchant_name, am.role AS member_role
            FROM content_accounts a
            JOIN merchant_projects m ON m.id=a.merchant_project_id
            LEFT JOIN account_members am ON am.account_id=a.id AND am.owner_id=?
            WHERE (?=1 OR a.status <> 'archived')
              AND (?=1 OR a.owner_id=? OR am.owner_id=? OR (a.visibility='team' AND ?=1))
        """
        params: list[Any] = [owner_id, 1 if include_archived else 0, 1 if is_admin else 0, owner_id, owner_id, 1 if is_admin else 0]
        if project_id:
            sql += " AND m.project_id=?"
            params.append(project_id)
        sql += " ORDER BY a.updated_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            items = [self._account_row(conn, row) for row in rows]
        return items

    def project_account_counts(self) -> dict[str, int]:
        """Return every known project's account count, including archived accounts."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT m.project_id, COUNT(a.id) AS account_count
                FROM merchant_projects m
                LEFT JOIN content_accounts a ON a.merchant_project_id=m.id
                GROUP BY m.project_id
                """
            ).fetchall()
        return {str(row["project_id"]): int(row["account_count"] or 0) for row in rows}

    def project_account_count(self, project_id: str) -> int:
        return int(self.project_account_counts().get(str(project_id or ""), 0))

    def sync_merchant_project_name(self, project_id: str, name: str) -> None:
        clean_project_id = str(project_id or "").strip()[:80]
        clean_name = str(name or "").strip()[:100]
        if not clean_project_id or not clean_name:
            return
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE merchant_projects SET name=?, updated_at=? WHERE project_id=?",
                (clean_name, _now(), clean_project_id),
            )

    def delete_unused_merchant_project(self, project_id: str) -> None:
        clean_project_id = str(project_id or "").strip()[:80]
        if not clean_project_id:
            return
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(a.id) AS account_count
                FROM merchant_projects m
                LEFT JOIN content_accounts a ON a.merchant_project_id=m.id
                WHERE m.project_id=?
                GROUP BY m.project_id
                """,
                (clean_project_id,),
            ).fetchone()
            if row and int(row["account_count"] or 0):
                raise ValueError("这个项目仍有关联的运营账号，不能删除")
            conn.execute("DELETE FROM merchant_projects WHERE project_id=?", (clean_project_id,))

    def _account_row(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
        item = self._row(row, ("profile_json",)) or {}
        intake = conn.execute(
            "SELECT * FROM account_intake_versions WHERE account_id=? ORDER BY version DESC LIMIT 1",
            (item["id"],),
        ).fetchone()
        item["intake"] = self._row(intake, ("payload_json",)) if intake else {"status": "draft", "completed_step": 0, "payload": {}}
        return item

    def get_account(
        self,
        account_id: str,
        owner_id: str,
        *,
        is_admin: bool = False,
        include_archived: bool = False,
    ) -> dict:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT a.*, m.project_id AS merchant_project_code, m.name AS merchant_name, am.role AS member_role
                FROM content_accounts a JOIN merchant_projects m ON m.id=a.merchant_project_id
                LEFT JOIN account_members am ON am.account_id=a.id AND am.owner_id=?
                WHERE a.id=? AND (?=1 OR a.status <> 'archived')
                  AND (?=1 OR a.owner_id=? OR am.owner_id=? OR (a.visibility='team' AND ?=1))""",
                (owner_id, account_id, 1 if include_archived else 0, 1 if is_admin else 0, owner_id, owner_id, 1 if is_admin else 0),
            ).fetchone()
            if not row:
                raise ValueError("运营账号不存在、尚未授权或已被归档。")
            return self._account_row(conn, row)

    def require_account_write(self, account_id: str, owner_id: str, *, is_admin: bool = False) -> dict:
        """Allow writes only to the owner, an administrator, or a non-viewer member."""
        account = self.get_account(account_id, owner_id, is_admin=is_admin)
        if is_admin or str(account.get("owner_id") or "") == str(owner_id):
            return account
        if str(account.get("member_role") or "") not in {"operator", "editor"}:
            raise ValueError("当前成员只有查看权限，不能修改这个运营账号。")
        return account

    def require_account_owner(self, account_id: str, owner_id: str, *, is_admin: bool = False) -> dict:
        """Account profile and lifecycle changes stay with the owner or an administrator."""
        account = self.get_account(account_id, owner_id, is_admin=is_admin, include_archived=True)
        if not is_admin and str(account.get("owner_id") or "") != str(owner_id):
            raise ValueError("只有账号所有者或管理员可以修改账号资料。")
        return account

    def ensure_series_for_account(self, series_id: str, account_id: str) -> None:
        """Reject guessed or cross-account column references before any write."""
        clean_series_id = str(series_id or "").strip()
        clean_account_id = str(account_id or "").strip()
        if not clean_series_id:
            return
        if not clean_account_id:
            raise ValueError("栏目必须归属于当前运营账号。")
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT id FROM account_series WHERE id=? AND account_id=?",
                (clean_series_id, clean_account_id),
            ).fetchone()
        finally:
            conn.close()
        if not row:
            raise ValueError("栏目不存在或不属于当前运营账号。")

    def set_account_archived(self, account_id: str, owner_id: str, archived: bool, *, is_admin: bool = False) -> dict:
        account = self.require_account_owner(account_id, owner_id, is_admin=is_admin)
        if archived:
            next_status = "archived"
        else:
            intake_status = str((account.get("intake") or {}).get("status") or "draft")
            next_status = "completed" if intake_status == "completed" else "onboarding"
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE content_accounts SET status=?, updated_at=? WHERE id=?",
                (next_status, _now(), account_id),
            )
        return self.get_account(account_id, owner_id, is_admin=is_admin, include_archived=archived)

    def default_account(self, owner_id: str, *, is_admin: bool = False, project_id: str = "") -> dict | None:
        items = self.list_accounts(owner_id, is_admin=is_admin, project_id=project_id)
        return items[0] if items else None

    def list_account_members(self, account_id: str, owner_id: str, *, is_admin: bool = False) -> list[dict]:
        self.get_account(account_id, owner_id, is_admin=is_admin)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT account_id, owner_id, role, created_at FROM account_members WHERE account_id=? ORDER BY CASE role WHEN 'owner' THEN 0 ELSE 1 END, created_at",
                (account_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_account_member(
        self,
        account_id: str,
        member_owner_id: str,
        operator_id: str,
        *,
        role: str = "operator",
        is_admin: bool = False,
    ) -> dict:
        if not is_admin:
            raise ValueError("Only administrators can manage operating account access.")
        account = self.get_account(account_id, operator_id, is_admin=True)
        member_id = str(member_owner_id or "").strip()
        if not member_id:
            raise ValueError("需要选择有效用户。")
        member_role = str(role or "operator").strip().lower()
        if member_role not in {"operator", "editor", "viewer"}:
            member_role = "operator"
        now = _now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO account_members(account_id, owner_id, role, created_at) VALUES(?, ?, ?, ?)",
                (account_id, member_id, member_role, now),
            )
            if member_id == str(account.get("owner_id") or ""):
                conn.execute(
                    "UPDATE account_members SET role='owner' WHERE account_id=? AND owner_id=?",
                    (account_id, member_id),
                )
            else:
                conn.execute(
                    "UPDATE account_members SET role=? WHERE account_id=? AND owner_id=?",
                    (member_role, account_id, member_id),
                )
            row = conn.execute(
                "SELECT account_id, owner_id, role, created_at FROM account_members WHERE account_id=? AND owner_id=?",
                (account_id, member_id),
            ).fetchone()
        if not row:
            raise ValueError("The operating account member could not be saved.")
        return dict(row)

    def remove_account_member(self, account_id: str, member_owner_id: str, operator_id: str, *, is_admin: bool = False) -> dict:
        if not is_admin:
            raise ValueError("Only administrators can manage operating account access.")
        account = self.get_account(account_id, operator_id, is_admin=True)
        member_id = str(member_owner_id or "").strip()
        if not member_id:
            raise ValueError("需要选择有效用户。")
        if member_id == str(account.get("owner_id") or ""):
            raise ValueError("The account owner cannot be removed from the account.")
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT account_id, owner_id, role, created_at FROM account_members WHERE account_id=? AND owner_id=?",
                (account_id, member_id),
            ).fetchone()
            if not row:
                raise ValueError("该用户未获当前运营账号授权。")
            conn.execute("DELETE FROM account_members WHERE account_id=? AND owner_id=?", (account_id, member_id))
        return dict(row)

    def create_account(self, owner_id: str, payload: dict, *, is_admin: bool = False) -> dict:
        project_id = str(payload.get("project_id") or "yunyu").strip()[:80]
        project_name = str(payload.get("project_name") or project_id).strip()[:100] or project_id
        name = str(payload.get("name") or "").strip()[:100]
        if not name:
            raise ValueError("请先填写账号名称。")
        platform = str(payload.get("platform") or "douyin").strip()[:30]
        visibility = str(payload.get("visibility") or "private").strip()
        if visibility not in {"private", "team"}:
            visibility = "private"
        now = _now()
        merchant_id = f"merchant-{hashlib.sha1(project_id.encode()).hexdigest()[:16]}"
        account_id = f"account-{uuid4().hex}"
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO merchant_projects(id, project_id, name, owner_id, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?)",
                (merchant_id, project_id, project_name, owner_id, now, now),
            )
            conn.execute(
                "UPDATE merchant_projects SET name=?, updated_at=? WHERE project_id=?",
                (project_name, now, project_id),
            )
            conn.execute(
                "INSERT INTO content_accounts(id, merchant_project_id, owner_id, name, platform, visibility, status, profile_json, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, 'onboarding', '{}', ?, ?)",
                (account_id, merchant_id, owner_id, name, platform, visibility, now, now),
            )
            conn.execute("INSERT INTO account_members(account_id, owner_id, role, created_at) VALUES(?, ?, 'owner', ?)", (account_id, owner_id, now))
            conn.execute(
                "INSERT INTO account_intake_versions(id, account_id, version, status, completed_step, payload_json, created_at, updated_at) VALUES(?, ?, 1, 'draft', 0, '{}', ?, ?)",
                (f"intake-{account_id}-v1", account_id, now, now),
            )
        return self.get_account(account_id, owner_id, is_admin=is_admin)

    def update_account(self, account_id: str, owner_id: str, payload: dict, *, is_admin: bool = False) -> dict:
        account = self.require_account_owner(account_id, owner_id, is_admin=is_admin)
        updates: list[str] = []
        params: list[Any] = []
        for key in ("name", "platform", "visibility"):
            if key in payload and str(payload.get(key) or "").strip():
                value = str(payload[key]).strip()[:100]
                if key == "visibility" and value not in {"private", "team"}:
                    continue
                updates.append(f"{key}=?")
                params.append(value)
        if "profile" in payload and isinstance(payload["profile"], dict):
            updates.append("profile_json=?")
            params.append(_json(payload["profile"]))
        if updates:
            params.extend([_now(), account_id])
            with self._lock, self._connect() as conn:
                conn.execute(f"UPDATE content_accounts SET {', '.join(updates)}, updated_at=? WHERE id=?", params)
        return self.get_account(account_id, owner_id, is_admin=is_admin)

    def save_account_intake(self, account_id: str, owner_id: str, payload: dict, *, is_admin: bool = False) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("前采档案格式不正确。")
        account = self.get_account(account_id, owner_id, is_admin=is_admin)
        current = account.get("intake") or {}
        merged = dict(current.get("payload") or {})
        incoming = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
        if not isinstance(incoming, dict) or len(_json(incoming).encode("utf-8")) > MAX_ACCOUNT_INTAKE_BYTES:
            raise ValueError("前采档案内容过大，请拆分后再保存。")
        for key, value in incoming.items():
            if key not in {"account_id", "step", "completed_step", "status", "payload"}:
                merged[key] = value
        if len(_json(merged).encode("utf-8")) > MAX_ACCOUNT_INTAKE_BYTES:
            raise ValueError("前采档案内容过大，请删减后再保存。")
        required_fields = {
            "identity": ("business", "offer"),
            "positioning": ("positioning", "style"),
            "audience": ("audience", "conversion_path"),
            "history": ("history", "baseline"),
            "benchmarks": ("benchmarks", "constraints"),
        }
        sections = tuple(required_fields)
        completed_step = 0
        for index, section in enumerate(sections, start=1):
            value = merged.get(section)
            if isinstance(value, dict) and all(str(value.get(field) or "").strip() for field in required_fields[section]):
                completed_step = index
            else:
                break
        # The client can navigate between steps freely, but it cannot promote a
        # skipped or empty step by sending a larger completed_step value.
        completed_step = min(len(sections), completed_step)
        status = "completed" if completed_step == len(sections) else "draft"
        now = _now()
        with self._lock, self._connect() as conn:
            latest = conn.execute("SELECT COALESCE(MAX(version), 0) FROM account_intake_versions WHERE account_id=?", (account_id,)).fetchone()[0]
            version = int(latest or 0) + 1
            conn.execute(
                "INSERT INTO account_intake_versions(id, account_id, version, status, completed_step, payload_json, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (f"intake-{account_id}-v{version}", account_id, version, status, completed_step, _json(merged), now, now),
            )
            conn.execute("UPDATE content_accounts SET status=?, profile_json=?, updated_at=? WHERE id=?", (status, _json(merged), now, account_id))
        return self.get_account(account_id, owner_id, is_admin=is_admin)

    def list_series(self, account_id: str, owner_id: str, *, is_admin: bool = False) -> list[dict]:
        self.get_account(account_id, owner_id, is_admin=is_admin)
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM account_series WHERE account_id=? ORDER BY updated_at DESC", (account_id,)).fetchall()
        return [self._row(row) or {} for row in rows]

    def create_series(self, account_id: str, owner_id: str, payload: dict, *, is_admin: bool = False) -> dict:
        self.get_account(account_id, owner_id, is_admin=is_admin)
        name = str(payload.get("name") or "").strip()[:100]
        if not name:
            raise ValueError("请填写栏目名称。")
        now = _now()
        series_id = f"series-{uuid4().hex}"
        with self._lock, self._connect() as conn:
            conn.execute("INSERT INTO account_series(id, account_id, name, description, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?)", (series_id, account_id, name, str(payload.get("description") or "")[:500], now, now))
            row = conn.execute("SELECT * FROM account_series WHERE id=?", (series_id,)).fetchone()
        return self._row(row) or {"id": series_id, "name": name}

    def account_context(self, account_id: str, owner_id: str, *, is_admin: bool = False) -> dict:
        account = self.get_account(account_id, owner_id, is_admin=is_admin)
        with self._connect() as conn:
            observations = conn.execute("SELECT * FROM account_observations WHERE account_id=? AND status='open' ORDER BY created_at DESC LIMIT 20", (account_id,)).fetchall()
            states = conn.execute("SELECT state_key, state_json FROM account_states WHERE account_id=?", (account_id,)).fetchall()
        return {
            "account": account,
            "intake": account.get("intake") or {},
            "series": self.list_series(account_id, owner_id, is_admin=is_admin),
            "observations": [self._row(row, ("evidence_json",)) or {} for row in observations],
            "states": {str(row["state_key"]): _loads(row["state_json"], {}) for row in states},
        }

    def list_observations(self, account_id: str, owner_id: str, *, is_admin: bool = False, include_closed: bool = True) -> list[dict]:
        self.get_account(account_id, owner_id, is_admin=is_admin)
        sql = "SELECT * FROM account_observations WHERE account_id=?"
        params: list[Any] = [account_id]
        if not include_closed:
            sql += " AND status='open'"
        sql += " ORDER BY created_at DESC LIMIT 200"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row(row, ("evidence_json",)) or {} for row in rows]

    def create_observation(self, account_id: str, owner_id: str, payload: dict, *, is_admin: bool = False) -> dict:
        self.get_account(account_id, owner_id, is_admin=is_admin)
        statement = str(payload.get("statement") or "").strip()[:2000]
        if not statement:
            raise ValueError("观察内容不能为空。")
        kind = str(payload.get("kind") or "retro")[:40]
        direction = str(payload.get("direction") or "unknown")[:20]
        status = str(payload.get("status") or "open")[:20]
        if direction not in {"higher", "lower", "matched", "unknown"}:
            direction = "unknown"
        if status not in {"open", "verified", "refuted", "absorbed"}:
            status = "open"
        source_content_id = str(payload.get("source_content_id") or "")[:100]
        if source_content_id:
            self.get_content_item(source_content_id, owner_id, account_id)
        now = _now()
        observation_id = f"observation-{uuid4().hex}"
        resolved_at = now if status != "open" else ""
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO account_observations(
                id, account_id, kind, statement, direction, status, evidence_json,
                source_content_id, created_at, resolved_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    observation_id,
                    account_id,
                    kind,
                    statement,
                    direction,
                    status,
                    _json(payload.get("evidence") if isinstance(payload.get("evidence"), dict) else {}),
                    source_content_id,
                    now,
                    resolved_at,
                ),
            )
        return self.list_observations(account_id, owner_id, is_admin=is_admin)[0]

    def update_observation(self, observation_id: str, account_id: str, owner_id: str, payload: dict, *, is_admin: bool = False) -> dict:
        self.get_account(account_id, owner_id, is_admin=is_admin)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM account_observations WHERE id=? AND account_id=?", (observation_id, account_id)).fetchone()
        if not row:
            raise ValueError("账号观察不存在或无权访问。")
        updates: list[str] = []
        params: list[Any] = []
        if "statement" in payload:
            statement = str(payload.get("statement") or "").strip()[:2000]
            if not statement:
                raise ValueError("观察内容不能为空。")
            updates.append("statement=?")
            params.append(statement)
        if "direction" in payload:
            direction = str(payload.get("direction") or "unknown")
            if direction not in {"higher", "lower", "matched", "unknown"}:
                raise ValueError("偏差方向不正确。")
            updates.append("direction=?")
            params.append(direction)
        if "status" in payload:
            status = str(payload.get("status") or "open")
            if status not in {"open", "verified", "refuted", "absorbed"}:
                raise ValueError("观察状态不正确。")
            updates.extend(["status=?", "resolved_at=?"])
            params.extend([status, _now() if status != "open" else ""])
        if "evidence" in payload and isinstance(payload.get("evidence"), dict):
            updates.append("evidence_json=?")
            params.append(_json(payload["evidence"]))
        if updates:
            params.append(observation_id)
            with self._lock, self._connect() as conn:
                conn.execute(f"UPDATE account_observations SET {', '.join(updates)} WHERE id=? AND account_id=?", [*params, account_id])
        with self._connect() as conn:
            updated = conn.execute("SELECT * FROM account_observations WHERE id=? AND account_id=?", (observation_id, account_id)).fetchone()
        return self._row(updated, ("evidence_json",)) or {}

    def ensure_account_ready(self, account_id: str, owner_id: str, *, is_admin: bool = False) -> dict:
        context = self.account_context(account_id, owner_id, is_admin=is_admin)
        intake = context.get("intake") or {}
        if intake.get("status") != "completed":
            raise ValueError("请先完成当前运营账号的前采档案，再开始内容创作。")
        return context

    def create_thread(self, owner_id: str, title: str = "新对话", project_id: str = "yunyu", account_id: str = "", series_id: str = "") -> dict:
        self.ensure_series_for_account(series_id, account_id)
        now = _now()
        thread_id = f"thread-{uuid4().hex}"
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO agent_threads(id, owner_id, project_id, account_id, series_id, title, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (thread_id, owner_id, project_id, account_id, series_id, (title.strip() or "新对话")[:80], now, now),
            )
        return self.get_thread(thread_id, owner_id, account_id)

    def get_thread(self, thread_id: str, owner_id: str, account_id: str = "") -> dict:
        with self._connect() as conn:
            sql = "SELECT * FROM agent_threads WHERE id=? AND owner_id=?"
            params: list[Any] = [thread_id, owner_id]
            if account_id:
                sql += " AND account_id=?"
                params.append(account_id)
            else:
                sql += " AND COALESCE(account_id, '')=''"
            row = conn.execute(sql, params).fetchone()
        if not row:
            raise ValueError("对话不存在或无权访问。")
        return self._row(row) or {}

    def list_threads(self, owner_id: str, include_archived: bool = False, account_id: str = "") -> list[dict]:
        sql = "SELECT * FROM agent_threads WHERE owner_id=?"
        params: list[Any] = [owner_id]
        if not include_archived:
            sql += " AND archived=0"
        if account_id:
            sql += " AND account_id=?"
            params.append(account_id)
        else:
            sql += " AND COALESCE(account_id, '')=''"
        sql += " ORDER BY updated_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row(row) or {} for row in rows]

    def update_thread(self, thread_id: str, owner_id: str, *, title: str | None = None, archived: bool | None = None, account_id: str = "") -> dict:
        self.get_thread(thread_id, owner_id, account_id)
        updates = ["updated_at=?"]
        params: list[Any] = [_now()]
        if title is not None:
            updates.append("title=?")
            params.append((title.strip() or "新对话")[:80])
        if archived is not None:
            updates.append("archived=?")
            params.append(1 if archived else 0)
        params.extend([thread_id, owner_id])
        where = " WHERE id=? AND owner_id=?"
        if account_id:
            where += " AND account_id=?"
            params.append(account_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE agent_threads SET {', '.join(updates)}{where}", params)
        return self.get_thread(thread_id, owner_id, account_id)

    def add_message(self, thread_id: str, owner_id: str, role: str, content: str, metadata: dict | None = None, account_id: str = "") -> dict:
        self.get_thread(thread_id, owner_id, account_id)
        if len(str(content or "").encode("utf-8")) > MAX_AGENT_INPUT_BYTES:
            raise ValueError("消息内容过大，请缩短后再提交。")
        message_id = f"msg-{uuid4().hex}"
        now = _now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO agent_messages(id, thread_id, owner_id, role, content, metadata_json, created_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
                (message_id, thread_id, owner_id, role, content, _json(metadata or {}), now),
            )
            if account_id:
                conn.execute("UPDATE agent_threads SET updated_at=? WHERE id=? AND owner_id=? AND account_id=?", (now, thread_id, owner_id, account_id))
            else:
                conn.execute("UPDATE agent_threads SET updated_at=? WHERE id=? AND owner_id=?", (now, thread_id, owner_id))
        return {"id": message_id, "thread_id": thread_id, "role": role, "content": content, "metadata": metadata or {}, "created_at": now}

    def list_messages(self, thread_id: str, owner_id: str, limit: int = 100, account_id: str = "") -> list[dict]:
        self.get_thread(thread_id, owner_id, account_id)
        with self._connect() as conn:
            sql = "SELECT * FROM agent_messages WHERE thread_id=? AND owner_id=?"
            params: list[Any] = [thread_id, owner_id]
            if account_id:
                sql += " AND thread_id IN (SELECT id FROM agent_threads WHERE id=? AND owner_id=? AND account_id=?)"
                params.extend([thread_id, owner_id, account_id])
            sql += " ORDER BY created_at DESC LIMIT ?"
            params.append(max(1, min(limit, 500)))
            rows = conn.execute(sql, params).fetchall()
        return [self._row(row, ("metadata_json",)) or {} for row in reversed(rows)]

    def create_run(
        self,
        thread_id: str,
        owner_id: str,
        action: str,
        input_text: str,
        *,
        template_id: str = "",
        template_name: str = "",
        account_id: str = "",
        series_id: str = "",
    ) -> dict:
        self.get_thread(thread_id, owner_id, account_id)
        if len(str(input_text or "").encode("utf-8")) > MAX_AGENT_INPUT_BYTES:
            raise ValueError("Agent 输入内容过大，请缩短后再提交。")
        self.ensure_series_for_account(series_id, account_id)
        run_id = f"run-{uuid4().hex}"
        now = _now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO agent_runs(
                id, thread_id, owner_id, account_id, series_id, action, status, input_text,
                template_id, template_name, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?)""",
                (run_id, thread_id, owner_id, account_id, series_id, action, input_text, template_id[:80], template_name[:100], now, now),
            )
        return self.get_run(run_id, owner_id, account_id)

    def get_run(self, run_id: str, owner_id: str, account_id: str = "") -> dict:
        with self._connect() as conn:
            sql = "SELECT * FROM agent_runs WHERE id=? AND owner_id=?"
            params: list[Any] = [run_id, owner_id]
            if account_id:
                sql += " AND account_id=?"
                params.append(account_id)
            else:
                sql += " AND COALESCE(account_id, '')=''"
            row = conn.execute(sql, params).fetchone()
        if not row:
            raise ValueError("运行不存在或无权访问。")
        return self._row(row) or {}

    def set_run_status(self, run_id: str, owner_id: str, status: str, error_text: str = "", account_id: str = "") -> dict:
        self.get_run(run_id, owner_id, account_id)
        completed = _now() if status in {"completed", "failed", "cancelled"} else ""
        where = " WHERE id=? AND owner_id=?"
        params: list[Any] = [status, error_text[:2000], _now(), completed, run_id, owner_id]
        if account_id:
            where += " AND account_id=?"
            params.append(account_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE agent_runs SET status=?, error_text=?, updated_at=?, completed_at=?{where}", params)
        return self.get_run(run_id, owner_id, account_id)

    def request_cancel(self, run_id: str, owner_id: str, account_id: str = "") -> dict:
        self.get_run(run_id, owner_id, account_id)
        where = " WHERE id=? AND owner_id=?"
        params: list[Any] = [_now(), run_id, owner_id]
        if account_id:
            where += " AND account_id=?"
            params.append(account_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE agent_runs SET cancel_requested=1, updated_at=?{where}", params)
        return self.get_run(run_id, owner_id, account_id)

    def is_cancel_requested(self, run_id: str, owner_id: str, account_id: str = "") -> bool:
        return bool(self.get_run(run_id, owner_id, account_id).get("cancel_requested"))

    def append_event(self, run_id: str, owner_id: str, event_type: str, payload: dict | None = None, account_id: str = "") -> dict:
        self.get_run(run_id, owner_id, account_id)
        now = _now()
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO agent_run_events(run_id, owner_id, event_type, payload_json, created_at) VALUES(?, ?, ?, ?, ?)",
                (run_id, owner_id, event_type, _json(payload or {}), now),
            )
            sequence = int(cursor.lastrowid)
        return {"sequence": sequence, "run_id": run_id, "type": event_type, "payload": payload or {}, "created_at": now}

    def record_tool_event(self, run_id: str, owner_id: str, tool_name: str, state: str, payload: dict | None = None, account_id: str = "") -> dict:
        self.get_run(run_id, owner_id, account_id)
        tool_id = f"tool-{hashlib.sha1(f'{run_id}:{tool_name}'.encode()).hexdigest()}"
        now = _now()
        summary = _json(payload or {})[:2000]
        with self._lock, self._connect() as conn:
            if state == "started":
                conn.execute(
                    """INSERT INTO agent_tool_runs(id, run_id, owner_id, tool_name, status, input_summary, output_summary, created_at)
                    VALUES(?, ?, ?, ?, 'running', ?, '', ?)
                    ON CONFLICT(id) DO UPDATE SET status='running', input_summary=excluded.input_summary, completed_at=''""",
                    (tool_id, run_id, owner_id, tool_name[:100], summary, now),
                )
            else:
                conn.execute(
                    "UPDATE agent_tool_runs SET status='completed', output_summary=?, completed_at=? WHERE id=? AND owner_id=?",
                    (summary, now, tool_id, owner_id),
                )
        return {"id": tool_id, "run_id": run_id, "tool": tool_name, "status": "running" if state == "started" else "completed"}

    def list_events(self, run_id: str, owner_id: str, after: int = 0, limit: int = 250, account_id: str = "") -> list[dict]:
        self.get_run(run_id, owner_id, account_id)
        with self._connect() as conn:
            sql = "SELECT * FROM agent_run_events WHERE run_id=? AND owner_id=? AND sequence>?"
            params: list[Any] = [run_id, owner_id, max(0, int(after))]
            if account_id:
                sql += " AND run_id IN (SELECT id FROM agent_runs WHERE id=? AND owner_id=? AND account_id=?)"
                params.extend([run_id, owner_id, account_id])
            sql += " ORDER BY sequence LIMIT ?"
            params.append(max(1, min(limit, 1000)))
            rows = conn.execute(sql, params).fetchall()
        return [
            {"sequence": row["sequence"], "run_id": row["run_id"], "type": row["event_type"], "payload": _loads(row["payload_json"], {}), "created_at": row["created_at"]}
            for row in rows
        ]

    def create_artifact(self, thread_id: str, run_id: str, owner_id: str, kind: str, title: str, content: str, metadata: dict | None = None, account_id: str = "", series_id: str = "") -> dict:
        self.get_thread(thread_id, owner_id, account_id)
        self.get_run(run_id, owner_id, account_id)
        artifact_id = f"artifact-{uuid4().hex}"
        now = _now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO agent_artifacts(id, thread_id, run_id, owner_id, account_id, series_id, kind, title, content, metadata_json, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (artifact_id, thread_id, run_id, owner_id, account_id, series_id, kind, title[:100], content, _json(metadata or {}), now),
            )
        return {"id": artifact_id, "thread_id": thread_id, "run_id": run_id, "kind": kind, "title": title[:100], "content": content, "metadata": metadata or {}, "created_at": now}

    def list_artifacts(self, owner_id: str, thread_id: str = "", account_id: str = "") -> list[dict]:
        sql = "SELECT * FROM agent_artifacts WHERE owner_id=?"
        params: list[Any] = [owner_id]
        if thread_id:
            sql += " AND thread_id=?"
            params.append(thread_id)
        if account_id:
            sql += " AND account_id=?"
            params.append(account_id)
        else:
            sql += " AND COALESCE(account_id, '')=''"
        sql += " ORDER BY created_at DESC LIMIT 200"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row(row, ("metadata_json",)) or {} for row in rows]

    def add_memory(self, owner_id: str, content: str, *, scope: str = "personal", category: str = "preference", project_id: str = "yunyu", source_type: str = "conversation", source_id: str = "", pinned: bool = False, confidence: float = 0.8, account_id: str = "") -> dict:
        text = re.sub(r"\s+", " ", str(content or "")).strip()[:1000]
        if not text:
            raise ValueError("记忆内容不能为空。")
        memory_owner = "*" if scope == "project" else owner_id
        memory_account_id = "" if scope == "project" else account_id
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM agent_memories WHERE owner_id=? AND project_id=? AND scope=? AND content=? AND account_id=?",
                (memory_owner, project_id, scope, text, memory_account_id),
            ).fetchone()
        now = _now()
        if existing:
            with self._lock, self._connect() as conn:
                conn.execute("UPDATE agent_memories SET updated_at=?, pinned=MAX(pinned, ?) WHERE id=?", (now, 1 if pinned else 0, existing["id"]))
            return self.get_memory(str(existing["id"]), owner_id, project_id, account_id)
        memory_id = f"memory-{uuid4().hex}"
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO agent_memories
                (id, owner_id, project_id, account_id, scope, category, content, source_type, source_id, pinned, confidence, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (memory_id, memory_owner, project_id, memory_account_id, scope, category, text, source_type, source_id, 1 if pinned else 0, max(0.0, min(1.0, confidence)), now, now),
            )
        return self.get_memory(memory_id, owner_id, project_id, account_id)

    def get_memory(self, memory_id: str, owner_id: str, project_id: str = "yunyu", account_id: str = "") -> dict:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT * FROM agent_memories
                WHERE id=? AND project_id=?
                  AND (account_id=? OR (scope='project' AND account_id=''))
                  AND (owner_id=? OR (owner_id='*' AND scope='project'))""",
                (memory_id, project_id, account_id, owner_id),
            ).fetchone()
        if not row:
            raise ValueError("记忆不存在或无权访问。")
        return self._row(row) or {}

    def list_memories(self, owner_id: str, project_id: str = "yunyu", query: str = "", account_id: str = "") -> list[dict]:
        params: list[Any] = [project_id, account_id, owner_id]
        sql = """SELECT * FROM agent_memories
            WHERE project_id=?
              AND (account_id=? OR (scope='project' AND account_id=''))
              AND (owner_id=? OR (owner_id='*' AND scope='project'))"""
        if query.strip():
            sql += " AND content LIKE ?"
            params.append(f"%{query.strip()[:100]}%")
        sql += " ORDER BY pinned DESC, updated_at DESC LIMIT 200"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row(row) or {} for row in rows]

    def update_memory(self, memory_id: str, owner_id: str, *, content: str | None = None, pinned: bool | None = None, project_id: str = "yunyu", is_admin: bool = False, account_id: str = "") -> dict:
        memory = self.get_memory(memory_id, owner_id, project_id, account_id)
        if memory.get("owner_id") == "*" and not is_admin:
            raise ValueError("项目共享记忆只能由管理员修改。")
        updates = ["updated_at=?"]
        params: list[Any] = [_now()]
        if content is not None:
            text = re.sub(r"\s+", " ", content).strip()[:1000]
            if not text:
                raise ValueError("记忆内容不能为空。")
            updates.append("content=?")
            params.append(text)
        if pinned is not None:
            updates.append("pinned=?")
            params.append(1 if pinned else 0)
        params.append(memory_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE agent_memories SET {', '.join(updates)} WHERE id=?", params)
        return self.get_memory(memory_id, owner_id, project_id, account_id)

    def delete_memory(self, memory_id: str, owner_id: str, project_id: str = "yunyu", *, is_admin: bool = False, account_id: str = "") -> dict:
        memory = self.get_memory(memory_id, owner_id, project_id, account_id)
        if memory.get("owner_id") == "*" and not is_admin:
            raise ValueError("项目共享记忆只能由管理员删除。")
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM agent_memories WHERE id=?", (memory_id,))
        return {"ok": True, "deleted": memory_id}

    def search_context(self, owner_id: str, query: str, project_id: str = "yunyu", limit: int = 8, account_id: str = "") -> dict:
        terms = _query_terms(query)
        memories = self.list_memories(owner_id, project_id, account_id=account_id)
        memories = sorted(memories, key=lambda item: _score_text(item.get("content", ""), terms) + (3 if item.get("pinned") else 0), reverse=True)
        memories = [item for item in memories if _score_text(item.get("content", ""), terms) > 0 or item.get("pinned")][:limit]
        knowledge = self.search_knowledge(query, limit=limit)
        return {"memories": memories, "knowledge": knowledge}

    def sync_obsidian(self, vault: Path | None = None) -> dict:
        root = Path(os.getenv("YUNYU_OBSIDIAN_VAULT", "").strip() or (vault or DEFAULT_OBSIDIAN_VAULT))
        sync_id = f"sync-{uuid4().hex}"
        indexed = 0
        skipped = 0
        indexed_bytes = 0
        scan_complete = True
        error_text = ""
        status = "completed"
        try:
            if not root.exists() or not root.is_dir():
                raise ValueError(f"Obsidian 知识库不存在：{root}")
            root = root.resolve(strict=True)
            seen: set[str] = set()
            purge: set[str] = set()
            inspected = 0
            for path in root.rglob("*.md"):
                inspected += 1
                if inspected > MAX_OBSIDIAN_DOCUMENTS:
                    scan_complete = False
                    skipped += 1
                    break
                try:
                    relative = path.relative_to(root).as_posix()
                except ValueError:
                    skipped += 1
                    continue
                try:
                    # Reject a link anywhere below the vault, not only the leaf.
                    current = root
                    if any((current := current / part).is_symlink() for part in Path(relative).parts):
                        purge.add(relative)
                        skipped += 1
                        continue
                    resolved_path = path.resolve(strict=True)
                    resolved_relative = resolved_path.relative_to(root).as_posix()
                except (OSError, ValueError):
                    purge.add(relative)
                    skipped += 1
                    continue
                if relative != resolved_relative or not resolved_path.is_file() or root not in resolved_path.parents:
                    purge.add(relative)
                    skipped += 1
                    continue
                top_level = relative.split("/", 1)[0]
                if top_level not in OBSIDIAN_INCLUDED_PREFIXES or top_level in OBSIDIAN_EXCLUDED_PREFIXES:
                    purge.add(relative)
                    skipped += 1
                    continue
                try:
                    stat_before = resolved_path.stat()
                except OSError:
                    purge.add(relative)
                    skipped += 1
                    continue
                if stat_before.st_size > MAX_OBSIDIAN_DOCUMENT_BYTES or stat_before.st_nlink > 1:
                    purge.add(relative)
                    skipped += 1
                    continue
                if indexed_bytes + stat_before.st_size > MAX_OBSIDIAN_TOTAL_BYTES:
                    scan_complete = False
                    skipped += 1
                    break
                try:
                    with resolved_path.open("rb") as source:
                        raw = source.read(MAX_OBSIDIAN_DOCUMENT_BYTES + 1)
                    stat_after = resolved_path.stat()
                except OSError:
                    purge.add(relative)
                    skipped += 1
                    continue
                if len(raw) > MAX_OBSIDIAN_DOCUMENT_BYTES or _stat_identity(stat_before) != _stat_identity(stat_after):
                    purge.add(relative)
                    skipped += 1
                    continue
                indexed_bytes += len(raw)
                content = raw.decode("utf-8", errors="replace")
                if _contains_sensitive_knowledge(relative, content):
                    purge.add(relative)
                    skipped += 1
                    continue
                digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
                seen.add(relative)
                with self._connect() as conn:
                    existing = conn.execute("SELECT content_hash FROM knowledge_documents WHERE relative_path=?", (relative,)).fetchone()
                if existing and existing["content_hash"] == digest:
                    continue
                title = _markdown_title(content) or path.stem
                category = relative.split("/", 1)[0]
                with self._lock, self._connect() as conn:
                    conn.execute(
                        """INSERT INTO knowledge_documents(id, relative_path, category, title, content, content_hash, source_mtime, indexed_at)
                        VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(relative_path) DO UPDATE SET category=excluded.category, title=excluded.title,
                        content=excluded.content, content_hash=excluded.content_hash, source_mtime=excluded.source_mtime, indexed_at=excluded.indexed_at""",
                        (f"knowledge-{hashlib.sha1(relative.encode()).hexdigest()}", relative, category, title, content, digest, resolved_path.stat().st_mtime, _now()),
                    )
                indexed += 1
            with self._lock, self._connect() as conn:
                for relative in purge:
                    conn.execute("DELETE FROM knowledge_documents WHERE relative_path=?", (relative,))
                # A capped scan has not proven that the omitted documents were
                # removed. Never turn a resource safeguard into data loss.
                if scan_complete:
                    rows = conn.execute("SELECT relative_path FROM knowledge_documents").fetchall()
                    for row in rows:
                        if row["relative_path"] not in seen:
                            conn.execute("DELETE FROM knowledge_documents WHERE relative_path=?", (row["relative_path"],))
        except Exception as exc:
            status = "failed"
            error_text = str(exc)
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO knowledge_syncs(id, vault_path, status, indexed_count, skipped_count, error_text, created_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
                (sync_id, str(root), status, indexed, skipped, error_text[:2000], _now()),
            )
        if status == "failed":
            raise ValueError(error_text)
        return self.knowledge_status()

    def knowledge_status(self) -> dict:
        with self._connect() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM knowledge_documents").fetchone()[0])
            latest = conn.execute("SELECT * FROM knowledge_syncs ORDER BY created_at DESC LIMIT 1").fetchone()
        return {
            "document_count": total,
            "latest_sync": dict(latest) if latest else {},
            "included": list(OBSIDIAN_INCLUDED_PREFIXES),
            "excluded": list(OBSIDIAN_EXCLUDED_PREFIXES),
            "read_only": True,
        }

    def search_knowledge(self, query: str, limit: int = 8) -> list[dict]:
        terms = _query_terms(query)
        if not terms:
            return []
        clauses: list[str] = []
        params: list[Any] = [MAX_OBSIDIAN_DOCUMENT_BYTES]
        for term in terms:
            pattern = f"%{term}%"
            clauses.append("(title LIKE ? OR relative_path LIKE ? OR content LIKE ?)")
            params.extend([pattern, pattern, pattern])
        params.append(MAX_KNOWLEDGE_SEARCH_CANDIDATES)
        with self._connect() as conn:
            rows = conn.execute(
                f"""SELECT id, relative_path, category, title, content, indexed_at
                FROM knowledge_documents
                WHERE length(content) <= ? AND ({' OR '.join(clauses)})
                LIMIT ?""",
                params,
            ).fetchall()
        scored: list[tuple[int, dict]] = []
        for row in rows:
            title_score = _score_text(row["title"], terms) * 5
            path_score = _score_text(row["relative_path"], terms) * 2
            body_score = _score_text(row["content"], terms)
            score = title_score + path_score + body_score
            if score <= 0:
                continue
            scored.append(
                (
                    score,
                    {
                        "id": row["id"],
                        "relative_path": row["relative_path"],
                        "category": row["category"],
                        "title": row["title"],
                        "excerpt": _excerpt(row["content"], terms),
                        "indexed_at": row["indexed_at"],
                    },
                )
            )
        scored.sort(key=lambda item: (item[0], item[1]["title"]), reverse=True)
        return [item[1] for item in scored[: max(1, min(limit, 30))]]

    def create_content_item(self, owner_id: str, payload: dict) -> dict:
        item_id = f"content-{uuid4().hex}"
        now = _now()
        self.ensure_series_for_account(str(payload.get("series_id") or ""), str(payload.get("account_id") or ""))
        platform = str(payload.get("platform") or "douyin")[:30]
        title = str(payload.get("title") or "未命名内容").strip()[:120]
        body = str(payload.get("body") or "").strip()
        status = str(payload.get("status") or "draft")
        if status not in {"draft", "predicted", "shot", "published", "retrospected"}:
            status = "draft"
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO content_items(
                id, owner_id, project_id, account_id, series_id, platform, title, body, status,
                published_url, published_at, metadata_json, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item_id,
                    owner_id,
                    str(payload.get("project_id") or "yunyu")[:80],
                    str(payload.get("account_id") or "")[:100],
                    str(payload.get("series_id") or "")[:100],
                    platform,
                    title,
                    body,
                    status,
                    str(payload.get("published_url") or "")[:500],
                    str(payload.get("published_at") or "")[:60],
                    _json(payload.get("metadata") or {}),
                    now,
                    now,
                ),
            )
        return self.get_content_item(item_id, owner_id, str(payload.get("account_id") or ""))

    def get_content_item(self, item_id: str, owner_id: str, account_id: str = "") -> dict:
        with self._connect() as conn:
            sql = "SELECT * FROM content_items WHERE id=? AND owner_id=?"
            params: list[Any] = [item_id, owner_id]
            if account_id:
                sql += " AND account_id=?"
                params.append(account_id)
            else:
                sql += " AND COALESCE(account_id, '')=''"
            row = conn.execute(sql, params).fetchone()
        if not row:
            raise ValueError("内容记录不存在或无权访问。")
        return self._row(row, ("metadata_json",)) or {}

    def get_content_item_detail(self, item_id: str, owner_id: str, account_id: str = "") -> dict:
        item = self.get_content_item(item_id, owner_id, account_id)
        return {
            **item,
            "predictions": self.list_predictions(owner_id, item_id, account_id),
            "metrics": self.list_metrics(owner_id, item_id, account_id),
            "retrospectives": self.list_retrospectives(owner_id, item_id, account_id),
        }

    def update_content_item(self, item_id: str, owner_id: str, payload: dict, account_id: str = "") -> dict:
        current = self.get_content_item(item_id, owner_id, account_id)
        updates: list[str] = []
        params: list[Any] = []
        if "platform" in payload:
            updates.append("platform=?")
            params.append(str(payload.get("platform") or "douyin")[:30])
        if "title" in payload:
            updates.append("title=?")
            params.append((str(payload.get("title") or "").strip() or "未命名内容")[:120])
        if "body" in payload:
            updates.append("body=?")
            params.append(str(payload.get("body") or "").strip())
        if "status" in payload:
            status = str(payload.get("status") or "draft")
            if status not in {"draft", "predicted", "shot", "published", "retrospected"}:
                raise ValueError("内容状态不正确。")
            updates.append("status=?")
            params.append(status)
        for field, limit in (("published_url", 500), ("published_at", 60)):
            if field in payload:
                updates.append(f"{field}=?")
                params.append(str(payload.get(field) or "")[:limit])
        if "metadata" in payload:
            metadata = dict(current.get("metadata") or {})
            if isinstance(payload.get("metadata"), dict):
                metadata.update(payload["metadata"])
            updates.append("metadata_json=?")
            params.append(_json(metadata))
        if not updates:
            return current
        updates.append("updated_at=?")
        params.append(_now())
        params.extend([item_id, owner_id])
        if account_id:
            params.append(account_id)
        where = "WHERE id=? AND owner_id=?" + (" AND account_id=?" if account_id else "")
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE content_items SET {', '.join(updates)} {where}", params)
        return self.get_content_item_detail(item_id, owner_id, account_id)

    def import_content_rows(self, owner_id: str, rows: list[dict], source_name: str, project_id: str = "yunyu", account_id: str = "", series_id: str = "") -> dict:
        now = _now()
        created_ids: list[str] = []
        skipped = 0
        updated = 0
        source = str(source_name or "数据导入")[:180]

        def identity_key(platform: Any, title: Any, published_at: Any, body: Any = "") -> str | None:
            """Stable business identity; the uploaded filename is deliberately excluded."""
            clean_platform = str(platform or "unknown").strip().lower()[:30] or "unknown"
            clean_title = re.sub(r"\s+", " ", str(title or "").strip()).lower()[:120]
            clean_date = str(published_at or "").strip()[:60]
            if re.match(r"^\d{4}-\d{2}-\d{2}", clean_date):
                clean_date = clean_date[:10]
            if not clean_title or clean_title == "未命名内容":
                clean_title = re.sub(r"\s+", " ", str(body or "").strip()).lower()[:240]
            # A date/platform pair alone is not a safe identity: a business may
            # publish several pieces on the same day. Avoid merging unrelated
            # untitled posts; they remain importable but cannot be deduplicated.
            if not clean_title:
                return None
            return hashlib.sha1(_json([clean_platform, clean_title, clean_date]).encode("utf-8")).hexdigest()

        with self._lock, self._connect() as conn:
            existing_keys: dict[str, str] = {}
            seen_keys: set[str] = set()
            existing_sql = "SELECT id, metadata_json, platform, title, body, published_at FROM content_items WHERE owner_id=?"
            existing_params: list[Any] = [owner_id]
            if account_id:
                existing_sql += " AND account_id=?"
                existing_params.append(account_id)
            else:
                existing_sql += " AND COALESCE(account_id, '')=''"
            for record in conn.execute(existing_sql, existing_params).fetchall():
                metadata = _loads(record["metadata_json"], {})
                if metadata.get("import_key"):
                    # New imports use the stable key. Keep legacy keys for
                    # compatibility, while also deriving one from row data.
                    existing_keys[str(metadata["import_key"])] = str(record["id"])
                # Only records previously created by the importer participate
                # in importer deduplication. A manual content item with the
                # same title/date must never be overwritten by an upload.
                if metadata.get("source") == "file_import" or metadata.get("import_key"):
                    derived = identity_key(record["platform"], record["title"], record["published_at"], record["body"])
                    if derived:
                        existing_keys.setdefault(derived, str(record["id"]))
            for raw in rows:
                if not isinstance(raw, dict):
                    continue
                platform = str(raw.get("platform") or "unknown")[:30]
                title = (str(raw.get("title") or "").strip() or "未命名内容")[:120]
                published_at = str(raw.get("published_at") or "")[:60]
                body = str(raw.get("body") or raw.get("title") or "").strip()
                import_key = identity_key(platform, title, published_at, body)
                metrics = {
                    key: raw.get(key)
                    for key in (
                        "views", "likes", "comments", "favorites", "shares",
                        "messages", "wechat", "visits", "orders", "revenue",
                    )
                    if raw.get(key) not in (None, "")
                }
                if import_key and import_key in seen_keys:
                    skipped += 1
                    continue
                if import_key:
                    seen_keys.add(import_key)
                existing_id = existing_keys.get(import_key) if import_key else None
                if existing_id:
                    # Re-importing an export updates the content and its latest
                    # imported metrics instead of silently skipping fresh data.
                    metadata_row = conn.execute(
                        "SELECT metadata_json FROM content_items WHERE id=? AND owner_id=?" + (" AND account_id=?" if account_id else " AND COALESCE(account_id, '')=''"),
                        (existing_id, owner_id, account_id) if account_id else (existing_id, owner_id),
                    ).fetchone()
                    metadata = _loads(metadata_row["metadata_json"], {}) if metadata_row else {}
                    metadata.update({"source": "file_import", "source_name": source, "import_key": import_key, "updated_at": now})
                    account_clause = " AND account_id=?" if account_id else " AND COALESCE(account_id, '')=''"
                    update_params: list[Any] = [platform, title, body, "published" if published_at else "draft", published_at, _json(metadata), now, existing_id, owner_id]
                    if account_id:
                        update_params.append(account_id)
                    conn.execute(
                        """UPDATE content_items SET platform=?, title=?, body=?,
                        status=?, published_at=?, metadata_json=?, updated_at=? WHERE id=? AND owner_id=?""" + account_clause,
                        update_params,
                    )
                    if metrics:
                        metric = conn.execute(
                            "SELECT id, metrics_json FROM content_metrics WHERE content_id=? AND owner_id=? AND source='file_import'" + account_clause + " ORDER BY captured_at DESC, created_at DESC LIMIT 1",
                            (existing_id, owner_id, account_id) if account_id else (existing_id, owner_id),
                        ).fetchone()
                        if metric:
                            merged_metrics = _loads(metric["metrics_json"], {})
                            merged_metrics.update(metrics)
                            conn.execute("UPDATE content_metrics SET captured_at=?, metrics_json=?, created_at=? WHERE id=? AND owner_id=?" + account_clause, (published_at or now, _json(merged_metrics), now, metric["id"], owner_id, account_id) if account_id else (published_at or now, _json(merged_metrics), now, metric["id"], owner_id))
                        else:
                            conn.execute(
                                """INSERT INTO content_metrics(id, content_id, owner_id, account_id, series_id, captured_at, metrics_json, source, created_at)
                                VALUES(?, ?, ?, ?, ?, ?, ?, 'file_import', ?)""",
                                (f"metric-{uuid4().hex}", existing_id, owner_id, account_id[:100], series_id[:100], published_at or now, _json(metrics), now),
                            )
                    updated += 1
                    continue
                item_id = f"content-{uuid4().hex}"
                metadata = {"source": "file_import", "source_name": source}
                if import_key:
                    metadata["import_key"] = import_key
                conn.execute(
                    """INSERT INTO content_items(
                    id, owner_id, project_id, account_id, series_id, platform, title, body, status,
                    published_at, metadata_json, created_at, updated_at)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        item_id,
                        owner_id,
                        project_id[:80],
                        account_id[:100],
                        series_id[:100],
                        platform,
                        title,
                        body,
                        "published" if published_at else "draft",
                        published_at,
                        _json(metadata),
                        now,
                        now,
                    ),
                )
                if metrics:
                    conn.execute(
                        """INSERT INTO content_metrics(
                        id, content_id, owner_id, account_id, series_id, captured_at, metrics_json, source, created_at)
                        VALUES(?, ?, ?, ?, ?, ?, ?, 'file_import', ?)""",
                        (f"metric-{uuid4().hex}", item_id, owner_id, account_id[:100], series_id[:100], published_at or now, _json(metrics), now),
                    )
                created_ids.append(item_id)
                if import_key:
                    existing_keys[import_key] = item_id
        return {"created": len(created_ids), "updated": updated, "skipped": skipped, "content_ids": created_ids[:200]}

    def list_content_items(self, owner_id: str, account_id: str = "") -> list[dict]:
        account_clause = " AND i.account_id=?" if account_id else " AND COALESCE(i.account_id, '')=''"
        params: list[Any] = [owner_id]
        if account_id:
            params.append(account_id)
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT i.*,
                (SELECT p.scores_json FROM content_predictions p
                 WHERE p.content_id=i.id AND p.owner_id=i.owner_id
                 ORDER BY p.created_at DESC LIMIT 1) AS latest_prediction_json
                FROM content_items i WHERE i.owner_id=?{account_clause} ORDER BY i.updated_at DESC LIMIT 500""".format(account_clause=account_clause),
                params,
            ).fetchall()
        return [self._row(row, ("metadata_json", "latest_prediction_json")) or {} for row in rows]

    def get_calibration_status(self, owner_id: str, account_id: str = "") -> dict:
        clause = " AND account_id=?" if account_id else " AND COALESCE(account_id, '')=''"
        params: list[Any] = [owner_id]
        if account_id:
            params.append(account_id)
        pending_clause = " AND i.account_id=?" if account_id else " AND COALESCE(i.account_id, '')=''"
        with self._connect() as conn:
            calibration_samples = int(
                conn.execute(
                    f"SELECT COUNT(DISTINCT content_id) FROM content_retrospectives WHERE owner_id=?{clause}",
                    params,
                ).fetchone()[0]
            )
            pending_retros = int(
                conn.execute(
                    f"""SELECT COUNT(*) FROM content_items i
                    WHERE i.owner_id=? AND i.status='published'{pending_clause}
                    AND NOT EXISTS (
                        SELECT 1 FROM content_retrospectives r
                        WHERE r.owner_id=i.owner_id AND r.content_id=i.id
                    )""",
                    [owner_id, account_id] if account_id else [owner_id],
                ).fetchone()[0]
            )
            predictions = int(conn.execute(f"SELECT COUNT(*) FROM content_predictions WHERE owner_id=?{clause}", params).fetchone()[0])
            content_counts = {
                row["status"]: int(row["total"])
                for row in conn.execute(
                    f"SELECT status, COUNT(*) AS total FROM content_items WHERE owner_id=?{clause} GROUP BY status",
                    params,
                ).fetchall()
            }
            metric_rows = conn.execute(
                f"SELECT metrics_json FROM content_metrics WHERE owner_id=?{clause} ORDER BY captured_at DESC LIMIT 20",
                params,
            ).fetchall()
            rubric = conn.execute(
                "SELECT rubric_key, version, name, status FROM rubric_versions WHERE rubric_key='cheat-opinion-video-v0' ORDER BY version DESC LIMIT 1"
            ).fetchone()
        plays: list[float] = []
        for row in metric_rows:
            metrics = _loads(row["metrics_json"], {})
            for key in ("views", "plays", "播放", "播放量"):
                value = metrics.get(key)
                if isinstance(value, (int, float)) and value >= 0:
                    plays.append(float(value))
                    break
        confidence = _calibration_confidence(calibration_samples)
        return {
            "calibration_samples": calibration_samples,
            "confidence_label": confidence["label"],
            "confidence_guidance": confidence["guidance"],
            "pending_retros": pending_retros,
            "prediction_count": predictions,
            "baseline_plays": int(statistics.median(plays)) if plays else None,
            "content_counts": content_counts,
            "rubric": dict(rubric) if rubric else {},
            "skill_source_ref": CHEAT_SOURCE_REF,
        }

    def update_content_status(self, item_id: str, owner_id: str, status: str, *, published_url: str = "", published_at: str = "", account_id: str = "") -> dict:
        self.get_content_item(item_id, owner_id, account_id)
        if status not in {"draft", "predicted", "shot", "published", "retrospected"}:
            raise ValueError("内容状态不正确。")
        params: list[Any] = [status, published_url[:1000], published_at[:80], _now(), item_id, owner_id]
        where = "WHERE id=? AND owner_id=?"
        if account_id:
            where += " AND account_id=?"
            params.append(account_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE content_items SET status=?, published_url=?, published_at=?, updated_at=? {where}",
                params,
            )
        return self.get_content_item(item_id, owner_id, account_id)

    def create_prediction(self, item_id: str, owner_id: str, payload: dict) -> dict:
        account_id = str(payload.get("account_id") or "")
        item = self.get_content_item(item_id, owner_id, account_id)
        if item.get("published_at") and not payload.get("reconstructed"):
            raise ValueError("内容已经发布，不能补写普通盲预测；只能创建明确标注的 reconstructed 版本。")
        rubric_key = str(payload.get("rubric_key") or "douyin-local-spoken")
        with self._connect() as conn:
            rubric = conn.execute("SELECT * FROM rubric_versions WHERE rubric_key=? ORDER BY version DESC LIMIT 1", (rubric_key,)).fetchone()
        if not rubric:
            raise ValueError("评分规则不存在。")
        prediction_id = f"prediction-{uuid4().hex}"
        series_id = str(item.get("series_id") or "")
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO content_predictions(id, content_id, owner_id, account_id, series_id, rubric_key, rubric_version, scores_json, prediction_text, reconstructed, created_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (prediction_id, item_id, owner_id, account_id, series_id, rubric_key, rubric["version"], _json(payload.get("scores") or {}), str(payload.get("prediction_text") or "")[:8000], 1 if payload.get("reconstructed") else 0, _now()),
            )
        if not item.get("published_at"):
            self.update_content_status(item_id, owner_id, "predicted", account_id=account_id)
        return self.get_prediction(prediction_id, owner_id, account_id)

    def get_prediction(self, prediction_id: str, owner_id: str, account_id: str = "") -> dict:
        with self._connect() as conn:
            sql = "SELECT * FROM content_predictions WHERE id=? AND owner_id=?"
            params: list[Any] = [prediction_id, owner_id]
            if account_id:
                sql += " AND account_id=?"
                params.append(account_id)
            else:
                sql += " AND COALESCE(account_id, '')=''"
            row = conn.execute(sql, params).fetchone()
        if not row:
            raise ValueError("预测不存在或无权访问。")
        return self._row(row, ("scores_json",)) or {}

    def list_predictions(self, owner_id: str, item_id: str = "", account_id: str = "") -> list[dict]:
        sql = "SELECT * FROM content_predictions WHERE owner_id=?"
        params: list[Any] = [owner_id]
        if item_id:
            self.get_content_item(item_id, owner_id, account_id)
            sql += " AND content_id=?"
            params.append(item_id)
        if account_id:
            sql += " AND account_id=?"
            params.append(account_id)
        else:
            sql += " AND COALESCE(account_id, '')=''"
        sql += " ORDER BY created_at DESC LIMIT 500"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row(row, ("scores_json",)) or {} for row in rows]

    def add_metrics(self, item_id: str, owner_id: str, metrics: dict, source: str = "manual") -> dict:
        account_id = str(metrics.get("account_id") or "")
        item = self.get_content_item(item_id, owner_id, account_id)
        series_id = str(item.get("series_id") or "")
        metric_id = f"metrics-{uuid4().hex}"
        now = _now()
        clean = {str(key)[:80]: value for key, value in metrics.items() if isinstance(value, (int, float, str, bool))}
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO content_metrics(id, content_id, owner_id, account_id, series_id, captured_at, metrics_json, source, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (metric_id, item_id, owner_id, account_id, series_id, str(metrics.get("captured_at") or now), _json(clean), source[:40], now),
            )
        return {"id": metric_id, "content_id": item_id, "metrics": clean, "source": source, "created_at": now}

    def list_metrics(self, owner_id: str, item_id: str = "", account_id: str = "") -> list[dict]:
        sql = "SELECT * FROM content_metrics WHERE owner_id=?"
        params: list[Any] = [owner_id]
        if item_id:
            self.get_content_item(item_id, owner_id, account_id)
            sql += " AND content_id=?"
            params.append(item_id)
        if account_id:
            sql += " AND account_id=?"
            params.append(account_id)
        else:
            sql += " AND COALESCE(account_id, '')=''"
        sql += " ORDER BY captured_at DESC LIMIT 1000"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row(row, ("metrics_json",)) or {} for row in rows]

    def create_retrospective(self, item_id: str, owner_id: str, result_text: str, learnings: list[str], account_id: str = "") -> dict:
        self.get_content_item(item_id, owner_id, account_id)
        retro_id = f"retro-{uuid4().hex}"
        now = _now()
        item = self.get_content_item(item_id, owner_id, account_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO content_retrospectives(id, content_id, owner_id, account_id, series_id, result_text, learnings_json, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (retro_id, item_id, owner_id, account_id, str(item.get("series_id") or ""), result_text[:12000], _json([str(item)[:500] for item in learnings[:20]]), now),
            )
        self.update_content_status(item_id, owner_id, "retrospected", account_id=account_id)
        return {"id": retro_id, "content_id": item_id, "result_text": result_text[:12000], "learnings": learnings[:20], "created_at": now}

    def list_retrospectives(self, owner_id: str, item_id: str = "", account_id: str = "") -> list[dict]:
        sql = "SELECT * FROM content_retrospectives WHERE owner_id=?"
        params: list[Any] = [owner_id]
        if item_id:
            self.get_content_item(item_id, owner_id, account_id)
            sql += " AND content_id=?"
            params.append(item_id)
        if account_id:
            sql += " AND account_id=?"
            params.append(account_id)
        else:
            sql += " AND COALESCE(account_id, '')=''"
        sql += " ORDER BY created_at DESC LIMIT 500"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row(row, ("learnings_json",)) or {} for row in rows]

    def list_rubrics(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM rubric_versions ORDER BY rubric_key, version DESC").fetchall()
        return [self._row(row, ("dimensions_json", "validation_json")) or {} for row in rows]

    def create_rubric_version(self, rubric_key: str, payload: dict, reviewer_configured: bool) -> dict:
        with self._connect() as conn:
            current = conn.execute("SELECT * FROM rubric_versions WHERE rubric_key=? ORDER BY version DESC LIMIT 1", (rubric_key,)).fetchone()
        if not current:
            raise ValueError("评分规则不存在。")
        version = int(current["version"]) + 1
        status = "pending_validation" if reviewer_configured else "pending_review"
        rubric_id = f"rubric-{rubric_key}-v{version}"
        dimensions = payload.get("dimensions") or _loads(current["dimensions_json"], [])
        validation, samples = self._rescore_rubric_samples(rubric_key, current, dimensions)
        validation.update(
            {
                "history_rescore_required": True,
                "independent_review_required": True,
                "reviewer_configured": bool(reviewer_configured),
                "review_status": "waiting_independent_model" if reviewer_configured else "waiting_admin_review",
            }
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO rubric_versions(id, rubric_key, version, name, dimensions_json, status, validation_json, created_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                (rubric_id, rubric_key, version, str(payload.get("name") or current["name"])[:100], _json(dimensions), status, _json(validation), _now()),
            )
            for sample in samples:
                conn.execute(
                    """INSERT INTO rubric_rescore_samples(
                    id, rubric_id, prediction_id, owner_id, previous_score, rescored_score, status, details_json, created_at)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"rescore-{uuid4().hex}",
                        rubric_id,
                        sample["prediction_id"],
                        sample["owner_id"],
                        sample["previous_score"],
                        sample["rescored_score"],
                        sample["status"],
                        _json(sample["details"]),
                        _now(),
                    ),
                )
        return next(item for item in self.list_rubrics() if item["id"] == rubric_id)

    def _rescore_rubric_samples(self, rubric_key: str, current: sqlite3.Row, dimensions: Any) -> tuple[dict, list[dict]]:
        labels = [str(item).strip() for item in dimensions if str(item).strip()] if isinstance(dimensions, list) else []
        old_labels = [str(item).strip() for item in _loads(current["dimensions_json"], []) if str(item).strip()]
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, owner_id, scores_json FROM content_predictions WHERE rubric_key=? ORDER BY created_at ASC",
                (rubric_key,),
            ).fetchall()
        samples: list[dict] = []
        complete: list[tuple[str, float, float]] = []
        incomplete = 0
        for row in rows:
            scores = _loads(row["scores_json"], {})
            if not isinstance(scores, dict):
                scores = {}
            old_score, old_missing = _score_for_dimensions(scores, old_labels)
            new_score, new_missing = _score_for_dimensions(scores, labels)
            sample_status = "complete" if not new_missing else "needs_evidence"
            if sample_status != "complete":
                incomplete += 1
            else:
                complete.append((str(row["id"]), old_score, new_score))
            samples.append(
                {
                    "prediction_id": str(row["id"]),
                    "owner_id": str(row["owner_id"]),
                    "previous_score": old_score,
                    "rescored_score": new_score,
                    "status": sample_status,
                    "details": {
                        "previous_dimensions": old_labels,
                        "new_dimensions": labels,
                        "missing_dimensions": new_missing,
                    },
                }
            )
        consistency = _ranking_consistency(complete)
        validation = {
            "historical_sample_count": len(rows),
            "rescored_sample_count": len(complete),
            "incomplete_sample_count": incomplete,
            "rescore_status": "no_samples" if not rows else "needs_evidence" if incomplete else "complete",
            "ranking_consistency": consistency,
        }
        return validation, samples

    def get_rubric_validation(self, rubric_key: str, version: int) -> dict:
        with self._connect() as conn:
            rubric = conn.execute(
                "SELECT * FROM rubric_versions WHERE rubric_key=? AND version=?",
                (rubric_key, int(version)),
            ).fetchone()
            if not rubric:
                raise ValueError("评分规则版本不存在。")
            rows = conn.execute(
                "SELECT status, COUNT(*) AS total FROM rubric_rescore_samples WHERE rubric_id=? GROUP BY status",
                (rubric["id"],),
            ).fetchall()
        validation = self._row(rubric, ("dimensions_json", "validation_json")) or {}
        validation["sample_status_counts"] = {str(row["status"]): int(row["total"]) for row in rows}
        return validation

    def list_skills(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM skill_registry ORDER BY key").fetchall()
        return [self._row(row) or {} for row in rows]

    def list_presets(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM agent_presets WHERE enabled=1 ORDER BY name").fetchall()
        return [self._row(row) or {} for row in rows]

    def get_workflow_draft(self, owner_id: str, project_id: str = "yunyu", account_id: str = "") -> dict:
        storage_project_id = f"{project_id}::{account_id}" if account_id else project_id
        with self._connect() as conn:
            row = conn.execute(
                "SELECT draft_json, updated_at FROM workflow_drafts WHERE owner_id=? AND project_id=?",
                (owner_id, storage_project_id),
            ).fetchone()
        return {
            "owner_id": owner_id,
            "project_id": project_id,
            "draft": _loads(row["draft_json"], {}) if row else {},
            "updated_at": str(row["updated_at"] or "") if row else "",
        }

    def save_workflow_draft(self, owner_id: str, project_id: str, updates: dict, account_id: str = "") -> dict:
        if not isinstance(updates, dict):
            raise ValueError("生产草稿格式不正确。")
        allowed = {
            "mode", "active_step", "script", "content_id", "artifact_id",
            "copy_template_id", "voice_template_id", "editing_template_id", "video_template_id",
            "voice_engine", "voice_profile", "voice_volume", "audio_versions", "selected_audio",
            "material_category", "music_enabled", "music_file", "music_volume", "auto_audio_mix",
            "hook_duration", "hook_clip_duration", "body_clip_min_duration", "body_clip_max_duration",
            "asr_engine", "outro_padding", "watermark_text", "watermark_position",
            "subtitle_font_size", "subtitle_margin_v", "batch_topic", "batch_prompt", "batch_scripts",
            "video_result", "latest_run_id", "updated_from",
        }
        clean = {key: value for key, value in updates.items() if key in allowed}
        storage_project_id = f"{project_id}::{account_id}" if account_id else project_id
        current = self.get_workflow_draft(owner_id, project_id, account_id).get("draft") or {}
        merged = {**current, **clean}
        encoded = _json(merged)
        if len(encoded.encode("utf-8")) > 256_000:
            raise ValueError("生产草稿过大，请清理批量文案或历史版本后再保存。")
        now = _now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO workflow_drafts(owner_id, project_id, draft_json, updated_at)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(owner_id, project_id) DO UPDATE SET
                draft_json=excluded.draft_json, updated_at=excluded.updated_at""",
                (owner_id, storage_project_id, encoded, now),
            )
        return self.get_workflow_draft(owner_id, project_id, account_id)

    def create_production_run(
        self,
        owner_id: str,
        project_id: str,
        kind: str,
        payload: dict,
        source_run_id: str = "",
        account_id: str = "",
        series_id: str = "",
    ) -> dict:
        clean_kind = str(kind or "").strip()
        if clean_kind not in {"audio", "video", "batch"}:
            raise ValueError("生产任务类型不正确。")
        self.ensure_series_for_account(series_id, account_id)
        encoded = _json(payload if isinstance(payload, dict) else {})
        if len(encoded.encode("utf-8")) > 512_000:
            raise ValueError("生产任务内容过大。")
        clean_source_run_id = str(source_run_id or "").strip()[:80]
        run_id = f"production-{uuid4().hex}"
        now = _now()
        if clean_source_run_id:
            conn = self._connect()
            try:
                source = conn.execute(
                    "SELECT owner_id, account_id FROM production_runs WHERE id=?",
                    (clean_source_run_id,),
                ).fetchone()
            finally:
                conn.close()
            if not source or str(source["owner_id"]) != str(owner_id) or str(source["account_id"] or "") != str(account_id or ""):
                raise ValueError("生产任务来源不存在或不属于当前运营账号。")
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO production_runs(
                id, owner_id, project_id, account_id, series_id, kind, status, phase, payload_json,
                source_run_id, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, 'queued', 'queued', ?, ?, ?, ?)""",
                (run_id, owner_id, project_id[:80], account_id[:100], series_id[:100], clean_kind, encoded, clean_source_run_id, now, now),
            )
        return self.get_production_run(run_id, owner_id, account_id)

    def get_production_run(self, run_id: str, owner_id: str, account_id: str = "") -> dict:
        with self._connect() as conn:
            sql = "SELECT * FROM production_runs WHERE id=? AND owner_id=?"
            params: list[Any] = [run_id, owner_id]
            if account_id:
                sql += " AND account_id=?"
                params.append(account_id)
            row = conn.execute(sql, params).fetchone()
        if not row:
            raise ValueError("生产任务不存在或无权访问。")
        return self._row(row, ("payload_json", "result_json")) or {}

    def list_production_runs(self, owner_id: str, project_id: str = "yunyu", limit: int = 30, account_id: str = "") -> list[dict]:
        clause = " AND account_id=?" if account_id else ""
        params: list[Any] = [owner_id, project_id]
        if account_id:
            params.append(account_id)
        params.append(max(1, min(int(limit), 100)))
        with self._connect() as conn:
            rows = conn.execute(
                f"""SELECT * FROM production_runs WHERE owner_id=? AND project_id=?{clause}
                ORDER BY created_at DESC LIMIT ?""",
                params,
            ).fetchall()
        return [self._row(row, ("payload_json", "result_json")) or {} for row in rows]

    def update_production_run(
        self,
        run_id: str,
        owner_id: str,
        *,
        status: str | None = None,
        phase: str | None = None,
        result: dict | None = None,
        error_text: str | None = None,
        account_id: str = "",
    ) -> dict:
        self.get_production_run(run_id, owner_id, account_id)
        updates = ["updated_at=?"]
        params: list[Any] = [_now()]
        if status is not None:
            if status not in {"queued", "running", "completed", "failed", "cancelled"}:
                raise ValueError("生产任务状态不正确。")
            updates.append("status=?")
            params.append(status)
            if status in {"completed", "failed", "cancelled"}:
                updates.append("completed_at=?")
                params.append(_now())
        if phase is not None:
            updates.append("phase=?")
            params.append(str(phase)[:60])
        if result is not None:
            updates.append("result_json=?")
            params.append(_json(result))
        if error_text is not None:
            updates.append("error_text=?")
            params.append(str(error_text)[:1000])
        where = " WHERE id=? AND owner_id=?"
        params.extend([run_id, owner_id])
        if account_id:
            where += " AND account_id=?"
            params.append(account_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE production_runs SET {', '.join(updates)}{where}", params)
        return self.get_production_run(run_id, owner_id, account_id)

    def append_production_event(self, run_id: str, owner_id: str, event_type: str, payload: dict, account_id: str = "") -> dict:
        run = self.get_production_run(run_id, owner_id, account_id)
        resolved_account_id = account_id or str(run.get("account_id") or "")
        now = _now()
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """INSERT INTO production_run_events(run_id, owner_id, account_id, series_id, event_type, payload_json, created_at)
                VALUES(?, ?, ?, ?, ?, ?, ?)""",
                (run_id, owner_id, resolved_account_id, str(run.get("series_id") or ""), str(event_type)[:80], _json(payload or {}), now),
            )
            sequence = int(cursor.lastrowid)
        return {"sequence": sequence, "run_id": run_id, "event_type": event_type, "payload": payload or {}, "created_at": now}

    def list_production_events(self, run_id: str, owner_id: str, after: int = 0, account_id: str = "") -> list[dict]:
        self.get_production_run(run_id, owner_id, account_id)
        with self._connect() as conn:
            sql = """SELECT sequence, run_id, event_type, payload_json, created_at
                FROM production_run_events WHERE run_id=? AND owner_id=? AND sequence>?"""
            params: list[Any] = [run_id, owner_id, max(0, int(after))]
            if account_id:
                sql += " AND account_id=?"
                params.append(account_id)
            sql += " ORDER BY sequence ASC"
            rows = conn.execute(sql, params).fetchall()
        return [self._row(row, ("payload_json",)) or {} for row in rows]

    def get_preferences(self, owner_id: str) -> dict:
        with self._connect() as conn:
            row = conn.execute("SELECT preferences_json, updated_at FROM user_preferences WHERE owner_id=?", (owner_id,)).fetchone()
        return {
            "preferences": _loads(row["preferences_json"], {}) if row else {},
            "updated_at": str(row["updated_at"] or "") if row else "",
        }

    def save_preferences(self, owner_id: str, preferences: dict) -> dict:
        allowed = {
            "layout_density", "sidebar_mode", "default_page", "artifact_panel_default",
            "reduce_motion", "theme", "agent_response_style", "default_platform",
            "auto_memory", "show_advanced_details",
        }
        clean = {key: value for key, value in preferences.items() if key in allowed}
        now = _now()
        with self._lock, self._connect() as conn:
            current = conn.execute("SELECT preferences_json FROM user_preferences WHERE owner_id=?", (owner_id,)).fetchone()
            merged = _loads(current["preferences_json"], {}) if current else {}
            merged.update(clean)
            conn.execute(
                """INSERT INTO user_preferences(owner_id, preferences_json, updated_at) VALUES(?, ?, ?)
                ON CONFLICT(owner_id) DO UPDATE SET preferences_json=excluded.preferences_json, updated_at=excluded.updated_at""",
                (owner_id, _json(merged), now),
            )
        return {"preferences": merged, "updated_at": now}


def _query_terms(query: str) -> list[str]:
    text = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", " ", str(query or "").lower())
    terms = [item for item in text.split() if len(item) > 1]
    if not terms and text.strip():
        terms = [text.strip()]
    chinese = re.findall(r"[\u4e00-\u9fff]{2,8}", text)
    for term in chinese:
        if term not in terms:
            terms.append(term)
    return terms[:20]


def _contains_sensitive_knowledge(relative_path: str, content: str) -> bool:
    path_text = relative_path.lower()
    if any(token in path_text for token in ("客户隐私", "密码", "密钥", "secret", "token", "credential", "身份证")):
        return True
    patterns = (
        r"-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY-----",
        r"(?i)(?:api[_ -]?key|app[_ -]?secret|access[_ -]?token|password)\s*[:=]\s*\S{8,}",
        r"(?<!\d)1[3-9]\d{9}(?!\d)",
        r"(?<!\d)\d{17}[0-9Xx](?!\d)",
    )
    return any(re.search(pattern, content) for pattern in patterns)


def _stat_identity(stat_result: os.stat_result) -> tuple[int, int, int, int]:
    """Detect a source file replacement between validation and reading."""
    return (
        int(stat_result.st_dev),
        int(stat_result.st_ino),
        int(stat_result.st_size),
        int(stat_result.st_mtime_ns),
    )


def _score_text(text: str, terms: list[str]) -> int:
    haystack = str(text or "").lower()
    return sum(min(haystack.count(term.lower()), 10) for term in terms)


def _excerpt(content: str, terms: list[str], width: int = 260) -> str:
    text = re.sub(r"\s+", " ", content).strip()
    positions = [text.lower().find(term.lower()) for term in terms if text.lower().find(term.lower()) >= 0]
    start = max(0, (min(positions) if positions else 0) - 60)
    excerpt = text[start : start + width]
    return ("…" if start else "") + excerpt + ("…" if start + width < len(text) else "")


def _markdown_title(content: str) -> str:
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()[:160]
    return ""


def _calibration_confidence(samples: int) -> dict[str, str]:
    if samples <= 0:
        return {"label": "极低", "guidance": "当前预测用于建立纪律和采集数据，不用于承诺流量。"}
    if samples <= 2:
        return {"label": "低", "guidance": "只参考方向，不相信具体中枢。"}
    if samples <= 5:
        return {"label": "偏低", "guidance": "区间排序可参考，中枢仍可能有较大偏差。"}
    if samples <= 10:
        return {"label": "中", "guidance": "可作为发布决策依据之一。"}
    if samples <= 20:
        return {"label": "较高", "guidance": "区间与中枢已具备稳定参考价值。"}
    return {"label": "高", "guidance": "可进入数据驱动的 rubric 升级阶段。"}
