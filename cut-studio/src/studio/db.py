"""SQLite metadata and cross-modal vector storage."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from .config import _open_private, _private_lock

if TYPE_CHECKING:
    from numpy import float32
    from numpy.typing import ArrayLike, NDArray


_SCHEMA_VERSION = 5
_SCHEMA_V1 = """
CREATE TABLE roots (
    id TEXT PRIMARY KEY NOT NULL,
    label TEXT NOT NULL,
    path TEXT UNIQUE NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
    allow_api INTEGER NOT NULL DEFAULT 0 CHECK(allow_api IN (0,1))
);
CREATE TABLE files (
    id TEXT PRIMARY KEY NOT NULL,
    root_id TEXT NOT NULL REFERENCES roots(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    event TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL CHECK(media_type IN ('video','image')),
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    duration REAL NOT NULL DEFAULT 0,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    fps REAL NOT NULL DEFAULT 0,
    shot_at TEXT,
    online INTEGER NOT NULL DEFAULT 1 CHECK(online IN (0,1)),
    fingerprint TEXT NOT NULL,
    UNIQUE (root_id, path)
);
CREATE TABLE clips (
    id TEXT PRIMARY KEY NOT NULL,
    file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    in_sec REAL NOT NULL,
    out_sec REAL NOT NULL,
    media_role TEXT NOT NULL CHECK(media_role IN ('broll_video','kenburns_photo','overlay_sticker')),
    media_role_source TEXT NOT NULL DEFAULT 'auto' CHECK(media_role_source IN ('auto','user')),
    caption TEXT NOT NULL DEFAULT '',
    ocr_text TEXT NOT NULL DEFAULT '',
    perspective TEXT,
    shot TEXT,
    light TEXT,
    domain_group TEXT,
    subject_x REAL NOT NULL DEFAULT 0.5 CHECK(subject_x BETWEEN 0 AND 1),
    usable INTEGER NOT NULL DEFAULT 1 CHECK(usable IN (0,1)),
    open_tags_json TEXT NOT NULL DEFAULT '[]',
    tag_source TEXT,
    vec_row INTEGER REFERENCES vectors(id) ON DELETE SET NULL,
    CHECK(in_sec >= 0 AND out_sec >= in_sec),
    UNIQUE (file_id, in_sec)
);
CREATE TABLE clip_tags (
    clip_id TEXT NOT NULL REFERENCES clips(id) ON DELETE CASCADE,
    tag TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('metadata','vlm','alias','user')),
    state TEXT NOT NULL CHECK(state IN ('auto','confirmed','rejected')),
    PRIMARY KEY (clip_id, tag)
);
CREATE TABLE custom_tags (
    name TEXT PRIMARY KEY NOT NULL,
    domain_group TEXT,
    aliases TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE TABLE custom_voice_endpoints (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    protocol TEXT NOT NULL CHECK(protocol IN ('custom_openai','custom_sovits','custom_http')),
    base_url TEXT NOT NULL,
    api_key TEXT NOT NULL DEFAULT '',
    model_name TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE TABLE voice_profiles (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    provider TEXT NOT NULL CHECK(provider IN (
        'mlx_qwen3','aliyun_bailian','minimax','fish_audio','doubao','custom_endpoint','edge_preset'
    )),
    endpoint_id TEXT REFERENCES custom_voice_endpoints(id) ON DELETE RESTRICT,
    model_name TEXT NOT NULL DEFAULT '',
    ref_audio_path TEXT,
    ref_text TEXT NOT NULL DEFAULT '',
    external_voice_id TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE projects (
    id TEXT PRIMARY KEY NOT NULL,
    title TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    timeline_json TEXT NOT NULL,
    output_path TEXT
);
CREATE TABLE vectors (
    id INTEGER PRIMARY KEY,
    clip_id TEXT NOT NULL UNIQUE REFERENCES clips(id) ON DELETE CASCADE,
    space TEXT NOT NULL,
    dimensions INTEGER NOT NULL CHECK(dimensions > 0),
    embedding BLOB NOT NULL CHECK(length(embedding) = dimensions * 2)
);
CREATE INDEX files_by_event ON files(event, online);
CREATE INDEX clips_by_domain_role ON clips(domain_group, media_role, usable);
CREATE INDEX clips_by_role ON clips(media_role, usable);
CREATE INDEX clip_tags_by_review_state ON clip_tags(tag, state, clip_id);
CREATE INDEX vectors_by_space ON vectors(space, clip_id);
CREATE INDEX voice_profiles_by_endpoint ON voice_profiles(endpoint_id);
CREATE INDEX projects_by_date ON projects(updated_at DESC);
"""

_MIGRATION_V2 = """
ALTER TABLE roots ADD COLUMN default_domain TEXT;
ALTER TABLE roots ADD COLUMN default_tags_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE roots ADD COLUMN unmatched_policy TEXT NOT NULL DEFAULT 'include'
    CHECK(unmatched_policy IN ('include', 'pending'));
ALTER TABLE clips ADD COLUMN domain_group_source TEXT NOT NULL DEFAULT 'auto'
    CHECK(domain_group_source IN ('auto', 'user'));
CREATE TABLE custom_domains (
    id TEXT PRIMARY KEY NOT NULL,
    label TEXT UNIQUE NOT NULL,
    keywords_json TEXT NOT NULL DEFAULT '[]',
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at TEXT NOT NULL
);
CREATE TABLE root_rules (
    id TEXT PRIMARY KEY NOT NULL,
    root_id TEXT NOT NULL REFERENCES roots(id) ON DELETE CASCADE,
    rel_path TEXT NOT NULL,
    entry_type TEXT NOT NULL CHECK(entry_type IN ('dir', 'file')),
    action TEXT NOT NULL CHECK(action IN ('include', 'exclude', 'pending')),
    domain_group TEXT,
    tags_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL,
    UNIQUE (root_id, rel_path)
);
CREATE INDEX root_rules_by_root ON root_rules(root_id, entry_type, action);

CREATE TABLE unindexed_clip_paths (
    clip_id TEXT PRIMARY KEY NOT NULL,
    source_path TEXT NOT NULL
);
CREATE TABLE project_clip_ids (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    clip_id TEXT NOT NULL,
    PRIMARY KEY (project_id, clip_id)
);
CREATE INDEX project_clip_ids_by_clip ON project_clip_ids(clip_id, project_id);

CREATE VIEW timeline_clip_ids AS
    SELECT p.id AS project_id, clip.atom AS clip_id
    FROM projects p
    JOIN json_tree(CASE WHEN json_valid(p.timeline_json) THEN p.timeline_json ELSE '{}' END) ref
    JOIN json_each(CASE
        WHEN ref.key = 'clip_id' AND ref.type = 'text' THEN json_array(ref.atom)
        WHEN ref.key = 'clip_ids' AND ref.type = 'array' THEN ref.value
        ELSE '[]'
    END) clip
    WHERE ref.key IN ('clip_id', 'clip_ids') AND clip.type = 'text';
CREATE VIEW project_clip_refs AS
    SELECT p.id AS project_id, p.title, r.clip_id
    FROM project_clip_ids r JOIN projects p ON p.id = r.project_id;

-- Parse each timeline when it is written so bulk index changes can use the clip ID index.
INSERT OR IGNORE INTO project_clip_ids SELECT project_id, clip_id FROM timeline_clip_ids;
CREATE TRIGGER add_timeline_clip_ids AFTER INSERT ON projects
BEGIN
    INSERT OR IGNORE INTO project_clip_ids
    SELECT project_id, clip_id FROM timeline_clip_ids WHERE project_id = NEW.id;
END;
CREATE TRIGGER update_timeline_clip_ids AFTER UPDATE OF timeline_json ON projects
WHEN NEW.timeline_json <> OLD.timeline_json
BEGIN
    DELETE FROM project_clip_ids WHERE project_id = NEW.id;
    INSERT OR IGNORE INTO project_clip_ids
    SELECT project_id, clip_id FROM timeline_clip_ids WHERE project_id = NEW.id;
END;

-- Capture project references while their index rows and both parent paths still exist.
CREATE TRIGGER preserve_root_clip_paths BEFORE DELETE ON roots
BEGIN
    INSERT OR REPLACE INTO unindexed_clip_paths (clip_id, source_path)
    SELECT c.id, rtrim(OLD.path, '/') || '/' || f.path
    FROM files f
    JOIN clips c ON c.file_id = f.id
    WHERE f.root_id = OLD.id AND EXISTS (SELECT 1 FROM project_clip_ids WHERE clip_id = c.id);
END;
CREATE TRIGGER preserve_file_clip_paths BEFORE DELETE ON files
WHEN EXISTS (SELECT 1 FROM roots WHERE id = OLD.root_id)
BEGIN
    INSERT OR REPLACE INTO unindexed_clip_paths (clip_id, source_path)
    SELECT c.id, rtrim(r.path, '/') || '/' || OLD.path
    FROM clips c
    JOIN roots r ON r.id = OLD.root_id
    WHERE c.file_id = OLD.id AND EXISTS (SELECT 1 FROM project_clip_ids WHERE clip_id = c.id);
END;
CREATE TRIGGER preserve_clip_path BEFORE DELETE ON clips
WHEN EXISTS (SELECT 1 FROM files WHERE id = OLD.file_id)
BEGIN
    INSERT OR REPLACE INTO unindexed_clip_paths (clip_id, source_path)
    SELECT OLD.id, rtrim(r.path, '/') || '/' || f.path
    FROM files f
    JOIN roots r ON r.id = f.root_id
    WHERE f.id = OLD.file_id AND EXISTS (SELECT 1 FROM project_clip_ids WHERE clip_id = OLD.id);
END;
"""


_MIGRATION_V3 = """
CREATE TABLE llm_endpoints (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    protocol TEXT NOT NULL CHECK(protocol IN ('openai_compatible', 'gemini_native', 'anthropic')),
    base_url TEXT NOT NULL,
    api_key TEXT NOT NULL DEFAULT '',
    model_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE copy_drafts (
    id TEXT PRIMARY KEY NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL CHECK(mode IN ('polish', 'expand', 'clone')),
    platform TEXT NOT NULL CHECK(platform IN ('douyin', 'channels', 'xiaohongshu')),
    style TEXT NOT NULL CHECK(style IN ('story', 'tips', 'pain_contrast')),
    target_sec INTEGER NOT NULL DEFAULT 60 CHECK(target_sec IN (30, 45, 60, 90)),
    source_text TEXT NOT NULL DEFAULT '',
    reference_text TEXT NOT NULL DEFAULT '',
    reference_url TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT '{}',
    selected_hook_index INTEGER NOT NULL DEFAULT 0,
    endpoint_id TEXT,
    updated_at TEXT NOT NULL
);
CREATE INDEX copy_drafts_by_updated ON copy_drafts(updated_at DESC);
"""


_MIGRATION_V4 = """
ALTER TABLE roots ADD COLUMN detached INTEGER NOT NULL DEFAULT 0;
ALTER TABLE files ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0;
ALTER TABLE projects ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
ALTER TABLE projects ADD COLUMN output_revision INTEGER;
ALTER TABLE projects ADD COLUMN render_token TEXT;
CREATE TABLE project_exports (
    project_id TEXT NOT NULL REFERENCES projects(id), path TEXT NOT NULL, revision INTEGER,
    PRIMARY KEY (project_id, path)
);
INSERT INTO project_exports(project_id,path)
    SELECT id,output_path FROM projects WHERE output_path IS NOT NULL;
CREATE TRIGGER register_export AFTER UPDATE OF output_path ON projects
WHEN NEW.output_path IS NOT NULL AND NEW.output_revision IS NOT NULL BEGIN
    INSERT INTO project_exports VALUES(NEW.id, NEW.output_path, NEW.output_revision)
        ON CONFLICT(project_id,path) DO UPDATE SET revision=excluded.revision;
END;
CREATE TABLE delivery_sources (
    manifest TEXT NOT NULL, source_path TEXT NOT NULL, title TEXT NOT NULL,
    PRIMARY KEY (manifest,source_path)
);
ALTER TABLE clips ADD COLUMN retired INTEGER NOT NULL DEFAULT 0;
ALTER TABLE voice_profiles ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
ALTER TABLE clips ADD COLUMN rule_domain TEXT;
CREATE TABLE rule_tags (
    clip_id TEXT NOT NULL REFERENCES clips(id) ON DELETE CASCADE,
    tag TEXT NOT NULL, PRIMARY KEY(clip_id,tag)
);
CREATE INDEX rule_tags_by_name ON rule_tags(tag, clip_id);
CREATE VIEW effective_tags AS
    SELECT t.* FROM clip_tags t WHERE t.source='user' OR NOT EXISTS (
        SELECT 1 FROM rule_tags r WHERE r.clip_id=t.clip_id AND r.tag=t.tag)
    UNION ALL SELECT r.clip_id,r.tag,'rule','confirmed' FROM rule_tags r WHERE NOT EXISTS (
        SELECT 1 FROM clip_tags t WHERE t.clip_id=r.clip_id AND t.tag=r.tag AND t.source='user');
CREATE TABLE beat_audio (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    beat_id TEXT NOT NULL, version TEXT NOT NULL, duration REAL NOT NULL, peaks TEXT NOT NULL,
    PRIMARY KEY (project_id, beat_id, version)
);
"""


# v4 shipped with and without additive extensions. Probe both before v5.
# Each workspace has an independent SQLite shard (and thus its own unique
# tag/domain constraints). Only the root shard serves as the directory.
_MIGRATION_V5 = """
CREATE TABLE workspaces(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, canonical TEXT UNIQUE NOT NULL,
    industry TEXT NOT NULL DEFAULT 'generic', persona TEXT NOT NULL DEFAULT '',
    subtitle_theme TEXT NOT NULL DEFAULT 'classic', allow_remote INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1, archived INTEGER NOT NULL DEFAULT 0,
    pending INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'live',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO workspaces(id,name,canonical,pending) SELECT 'default',
    CASE WHEN old THEN '历史待归类' ELSE '云屿摄影' END,
    CASE WHEN old THEN '历史待归类' ELSE '云屿摄影' END, old
    FROM (SELECT EXISTS(SELECT 1 FROM roots UNION ALL SELECT 1 FROM projects
                        UNION ALL SELECT 1 FROM copy_drafts UNION ALL SELECT 1 FROM voice_profiles) AS old);
CREATE TABLE root_owners(path TEXT PRIMARY KEY, physical TEXT, workspace_id TEXT NOT NULL);
INSERT INTO root_owners SELECT path,NULL,'default' FROM roots;
CREATE TABLE migration_issues(project_id TEXT PRIMARY KEY, issue TEXT NOT NULL);
CREATE TABLE workspace_tokens(token TEXT PRIMARY KEY, id TEXT, version INTEGER, digest TEXT, expires INTEGER);
CREATE TABLE v21_state(id INTEGER PRIMARY KEY CHECK (id=1), media INTEGER, vectors INTEGER);
INSERT INTO v21_state VALUES(1,0,0);
ALTER TABLE files ADD COLUMN content_hash TEXT;
ALTER TABLE files ADD COLUMN manual_hidden INTEGER NOT NULL DEFAULT 0;
ALTER TABLE files ADD COLUMN reusable INTEGER NOT NULL DEFAULT 0;
ALTER TABLE clips ADD COLUMN consent_version INTEGER NOT NULL DEFAULT 0;
ALTER TABLE clips ADD COLUMN approved_hash TEXT;
ALTER TABLE files ADD COLUMN approved_hash TEXT;
CREATE TABLE v21_snapshots(id TEXT PRIMARY KEY, kind TEXT, body TEXT, expires INTEGER);
CREATE TABLE v21_receipts(key TEXT PRIMARY KEY, payload_hash TEXT, response TEXT);
CREATE TABLE admission_log(id TEXT PRIMARY KEY, intent TEXT, changes TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE edit_history(id TEXT PRIMARY KEY, project_id TEXT, old TEXT, new TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE preserved_exports(project_id TEXT,path TEXT,revision INTEGER,PRIMARY KEY(project_id,path));
CREATE TABLE preserved_sources(manifest TEXT,source_path TEXT,PRIMARY KEY(manifest,source_path));
CREATE INDEX files_content_hash ON files(content_hash);
CREATE INDEX files_by_root_path ON files(root_id,path);
CREATE TRIGGER approval_version AFTER UPDATE OF publish_consent,contains_minor,event_id,minor_guardian_consent,
    redacted_asset_hash,approved_hash ON clips BEGIN
    UPDATE clips SET consent_version=OLD.consent_version+1 WHERE id=NEW.id;
END;
DROP VIEW timeline_clip_ids;
CREATE VIEW timeline_clip_ids AS
    SELECT p.id AS project_id, clip.atom AS clip_id
    FROM projects p JOIN json_tree(CASE WHEN json_valid(p.timeline_json) THEN p.timeline_json ELSE '{}' END) ref
    JOIN json_each(CASE
        WHEN ref.key = 'clip_id' AND ref.type = 'text' THEN json_array(ref.atom)
        WHEN ref.key = 'clip_ids' AND ref.type = 'array' THEN ref.value ELSE '[]' END) clip
    WHERE ref.key IN ('clip_id', 'clip_ids') AND clip.type = 'text'
    AND ref.fullkey NOT LIKE '%.candidates[%'
    AND ref.fullkey NOT LIKE '%widget%candidate%[%';
DELETE FROM project_clip_ids;
INSERT OR IGNORE INTO project_clip_ids SELECT project_id, clip_id FROM timeline_clip_ids;
"""
for _table in ('clips','files','roots','clip_tags','rule_tags','vectors','custom_domains'):
    for _op in ('INSERT','DELETE','UPDATE'):
        _set = 'vectors=vectors+1, media=media+1' if _table == 'vectors' else 'media=media+1'
        _MIGRATION_V5 += f"""
        CREATE TRIGGER generation_{_table}_{_op} AFTER {_op} ON {_table}
        BEGIN UPDATE v21_state SET {_set} WHERE id=1; END;
        """


def _execute_script(connection, sql):
    # sqlite3.executescript() implicitly commits an existing transaction.
    statement = ""
    for character in sql:
        statement += character
        if character == ";" and sqlite3.complete_statement(statement):
            connection.execute(statement)
            statement = ""
    if statement.strip():
        raise RuntimeError("数据库迁移脚本不完整")


def _counts(connection):
    return {name: connection.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            for name in ("roots","files","clips","clip_tags","vectors","projects","voice_profiles",
                         "custom_tags","custom_domains","copy_drafts","project_exports","delivery_sources")
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone()}


def _upgrade(connection, version):
    from .timeline import TimelineSpec
    before = _counts(connection)
    for script in (_SCHEMA_V1, _MIGRATION_V2, _MIGRATION_V3, _MIGRATION_V4)[version:]:
        _execute_script(connection, script)
    for statement in _extensions(connection):
        connection.execute(statement)
    _execute_script(connection, _MIGRATION_V5)
    if not _counts(connection).items() >= before.items():
        raise RuntimeError("升级前后行数不一致，已回滚")
    for project in connection.execute("SELECT id,timeline_json FROM projects"):
        try:
            TimelineSpec.model_validate_json(project[1])
        except ValueError:
            # Older partial records must remain byte-for-byte recoverable.
            connection.execute("INSERT INTO migration_issues VALUES(?,?)", (project[0], "旧工程格式需要修复"))
    if connection.execute("PRAGMA foreign_key_check").fetchone() or connection.execute(
            "PRAGMA quick_check").fetchone()[0] != "ok":
        raise RuntimeError("升级后引用或完整性检查失败，已回滚")
    connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")

_CONSENT_COLUMNS = {
    "event_id": "TEXT",
    "publish_consent": "TEXT NOT NULL DEFAULT 'unknown' CHECK(publish_consent IN ('unknown','approved','denied'))",
    "contains_minor": "INTEGER NOT NULL DEFAULT 0 CHECK(contains_minor IN (0,1))",
    "minor_guardian_consent": "TEXT NOT NULL DEFAULT 'na' CHECK(minor_guardian_consent IN ('na','unknown','approved'))",
    "redacted_asset_hash": "TEXT",
}
_EXTENSIONS = {
    "files": {**_CONSENT_COLUMNS, "video_metadata_json": "TEXT"},
    "clips": _CONSENT_COLUMNS,
    "llm_endpoints": {"region": "TEXT NOT NULL DEFAULT 'cn' CHECK(region IN ('cn','overseas','local'))"},
}


def _extensions(conn: sqlite3.Connection) -> list[str]:
    statements = []
    for table, fields in _EXTENSIONS.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, definition in fields.items():
            if name not in existing:
                statements.append(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    schema = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='clips'").fetchone()[0]
    if "'aroll_video'" not in schema:
        # Rebuild just this table to extend its CHECK. Keep rowids, feedback,
        # circular vector links, user indexes and the BEFORE DELETE trigger.
        if "'broll_video'" not in schema:
            raise RuntimeError("无法识别 clips 素材类型约束")
        dependent = [row[0] for row in conn.execute(
            "SELECT sql FROM sqlite_master WHERE tbl_name='clips' AND type IN ('index','trigger') AND sql IS NOT NULL"
        )]
        columns = ",".join('"' + row[1].replace('"', '""') + '"' for row in conn.execute("PRAGMA table_info(clips)"))
        statements[:0] = [
            schema.replace("CREATE TABLE clips", "CREATE TABLE clips_new", 1)
                  .replace("'broll_video'", "'broll_video','aroll_video'", 1),
            f"INSERT INTO clips_new(rowid,{columns}) SELECT rowid,{columns} FROM clips",
            "DROP TABLE clips",
            "ALTER TABLE clips_new RENAME TO clips",
            *dependent,
        ]
    return statements


class Conflict(RuntimeError):
    """The requested edit no longer matches durable state."""


class Database:
    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.path = self.data_dir / "studio.db"
        self._initialized = False
        self.workspace_id = "default"
        self.catalog = self
        self.model_dir = self.data_dir

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=5)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
        except BaseException:
            connection.close()
            raise
        return connection

    def initialize(self) -> None:
        """Initialize a private database and apply its schema once per store instance."""
        if self._initialized:
            return
        self.data_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        with _private_lock(self.data_dir / ".db-init.lock"):
            if self._initialized:
                return
            descriptor = _open_private(self.path, os.O_RDWR | os.O_CREAT)
            os.close(descriptor)
            for suffix in ("-wal", "-shm", "-journal"):
                try:
                    os.close(_open_private(self.path.with_name(self.path.name + suffix), os.O_RDONLY))
                except FileNotFoundError:
                    pass
            with closing(self._connect()) as connection:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if version > _SCHEMA_VERSION:
                    raise RuntimeError("工作台数据库由较新版本创建。")
                journal = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
                if journal != "wal":
                    raise RuntimeError("工作台数据库无法启用 WAL 日志。")
                if version < _SCHEMA_VERSION:
                    connection.execute("PRAGMA foreign_keys = OFF")
                    connection.execute("PRAGMA legacy_alter_table = ON")
                    with connection:
                        connection.execute("BEGIN IMMEDIATE")
                        if version:
                            from tempfile import NamedTemporaryFile
                            with NamedTemporaryFile(dir=self.data_dir, prefix=f"pre-v{version}-", suffix=".db",
                                                    delete=False) as backup:
                                # Reserve writes from before snapshot through user_version.
                                with closing(self._connect()) as reader, closing(sqlite3.connect(backup.name)) as snapshot:
                                    reader.backup(snapshot)
                                    if snapshot.execute("PRAGMA quick_check").fetchone()[0] != "ok" or (
                                            snapshot.execute("PRAGMA foreign_key_check").fetchone() or
                                            _counts(snapshot) != _counts(connection)):
                                        raise RuntimeError("备份校验失败，未升级数据库")
                        _upgrade(connection, version)
                with closing(self._connect()) as check:
                    if check.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA_VERSION:
                        raise RuntimeError("数据库版本核对失败")
                    check.execute("SELECT * FROM v21_state WHERE id=1").fetchone()
            self._initialized = True

    @contextmanager
    def connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        """Yield a read snapshot or a serialized write transaction."""
        self.initialize()
        with closing(self._connect()) as connection:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            else:
                connection.execute("PRAGMA query_only = ON")
                connection.execute("BEGIN")
            with connection:
                yield connection

    def put_vector(
        self, connection: sqlite3.Connection, clip_id: str, vector: ArrayLike, space: str
    ) -> int:
        """Write a unit vector and link its row to the clip in the caller's transaction."""
        import numpy as np

        values = np.asarray(vector, dtype=np.float32)
        if values.ndim != 1 or not values.size or not np.isfinite(values).all() or not space:
            raise ValueError("素材向量必须是一维、非空、有限的数组，并指定模型空间。")
        norm = np.linalg.norm(values.astype(np.float64))
        if norm == 0:
            raise ValueError("素材向量的长度不能为零。")
        contents = (values.astype(np.float64) / norm).astype("<f2").tobytes()
        row = connection.execute(
            """
            INSERT INTO vectors (clip_id, space, dimensions, embedding)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (clip_id) DO UPDATE SET
                space = excluded.space, dimensions = excluded.dimensions, embedding = excluded.embedding
            RETURNING id
            """,
            (clip_id, space, values.size, contents),
        ).fetchone()
        vector_id = int(row["id"])
        connection.execute("UPDATE clips SET vec_row = ? WHERE id = ?", (vector_id, clip_id))
        return vector_id

    def vectors(
        self,
        connection: sqlite3.Connection,
        *,
        space: str,
        clip_ids: Iterable[str] | None = None,
    ) -> tuple[tuple[str, ...], NDArray[float32]]:
        """Return clip IDs and corresponding normalized float32 rows sorted by clip ID."""
        import numpy as np

        sql = """
            SELECT v.clip_id, v.dimensions, v.embedding
            FROM vectors v
            JOIN clips c ON c.id = v.clip_id AND c.vec_row = v.id
            WHERE v.space = ?
        """
        parameters = (space,)
        if clip_ids is not None:
            sql += " AND v.clip_id IN (SELECT value FROM json_each(?))"
            parameters += (json.dumps(list(clip_ids)),)
        rows = connection.execute(sql + " ORDER BY v.clip_id", parameters).fetchall()
        if not rows:
            return (), np.empty((0, 0), dtype=np.float32)
        if any(row["dimensions"] != rows[0]["dimensions"] for row in rows):
            raise ValueError("同一模型空间中的素材向量维度不一致。")
        matrix = np.stack([np.frombuffer(row["embedding"], dtype="<f2") for row in rows])
        matrix = matrix.astype(np.float32)
        matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
        return tuple(row["clip_id"] for row in rows), matrix
