"""Explicit assignment of isolated legacy metadata. Never rename or remove source media."""
from __future__ import annotations

from contextlib import ExitStack, closing
import json
from pathlib import Path
import sqlite3

from fastapi import Request
from pydantic import BaseModel, Field, model_validator

from .config import validate_root
from .db import Conflict
from .indexer import _identifier
from .storage import storage_process_lock
from .timeline import Identifier, TimelineSpec
from .v21_schema import Intent
from .workspaces import Mismatch, Workspace, _canonical, _workspace, shard


class LegacyRoot(BaseModel):
    id: Identifier
    label: str
    subtrees: list[str]
    projects: int
    files: int


class LegacyReport(BaseModel):
    roots: list[LegacyRoot]
    conflicts: list[str]


class Assignment(Intent):
    version: int
    confirm_name: str
    root_id: Identifier | None = None
    rel_dir: str | None = Field(default=None, max_length=4096)
    target_id: Identifier | None = None

    @model_validator(mode="after")
    def complete(self):
        if sum(v is not None for v in (self.root_id, self.rel_dir, self.target_id)) not in (0, 3):
            raise ValueError("拆分须同时提供原根、子目录和目标空间")
        if self.rel_dir and any(v in ("", ".", "..") for v in self.rel_dir.split("/")):
            raise ValueError("请选择相对目录")
        return self


def _preview(conn):
    items = []
    warnings = [f"{row[0]} · {row[1]}" for row in conn.execute("SELECT * FROM migration_issues")]
    for root in conn.execute("SELECT * FROM roots ORDER BY rowid"):
        files = list(conn.execute("SELECT path FROM files WHERE root_id=?", (root["id"],)))
        folders = {parent.as_posix() for f in files for parent in Path(f[0]).parents if parent.parts}
        projects = conn.execute("""SELECT COUNT(DISTINCT p.project_id) FROM project_clip_ids p
                JOIN clips c ON p.clip_id=c.id JOIN files f ON f.id=c.file_id WHERE f.root_id=?""",
                                (root["id"],)).fetchone()[0]
        if folders and any("/" not in row[0] for row in files):
            warnings.append(f"{root['label']} · 根层有散文件，仅可整根确认")
        items.append(LegacyRoot(id=root["id"], label=root["label"], files=len(files),
                                projects=projects, subtrees=sorted(folders)))
    for project in conn.execute("""SELECT p.title,count(DISTINCT f.root_id) AS n,count(f.id) AS known,
                                 count(*) AS total FROM project_clip_ids x JOIN projects p ON x.project_id=p.id
                                 LEFT JOIN clips c ON x.clip_id=c.id LEFT JOIN files f ON c.file_id=f.id GROUP BY p.id"""):
        if project["n"] > 1 or project["known"] < project["total"]:
            warnings.append(f"{project['title']} · 跨根或缺少依赖，请先核对完整工程归属")
    return LegacyReport(roots=items, conflicts=warnings)


def _insert(conn, table, values):
    keys = ",".join(f'"{k}"' for k in values)
    conn.execute(f'INSERT INTO {table}({keys}) VALUES({",".join("?" for k in values)})', tuple(values.values()))


def _parts(path, selected):
    """Split the old root into the chosen subtree and its disjoint siblings."""
    parts = Path(path).parts
    if not parts or path.startswith("/") or ".." in parts:
        raise Conflict("历史文件路径异常，请修复后再分配")
    for i, key in enumerate(selected):
        if i + 1 >= len(parts):
            raise Conflict("祖先目录存在散文件，请改选覆盖这些文件的共同目录")
        if _canonical(parts[i]) != _canonical(key):
            return Path(*parts[:i+1])
        if parts[i] != key:
            raise Conflict("目录拼写存在别名冲突，请先核对")
    return Path(*selected)


def _dependencies(conn, paths):
    ids = json.dumps(paths)
    conn.execute("CREATE TEMP TABLE chosen AS SELECT id FROM clips WHERE file_id IN (SELECT value FROM json_each(?))",
                 (ids,))
    conn.execute("""CREATE TEMP TABLE moving AS SELECT DISTINCT project_id FROM project_clip_ids
                    WHERE clip_id IN (SELECT id FROM chosen)""")
    for row in conn.execute("""SELECT * FROM projects WHERE id IN (SELECT project_id FROM moving)"""):
        if conn.execute("""SELECT 1 FROM project_clip_ids WHERE project_id=?
                      AND clip_id NOT IN (SELECT id FROM chosen)""", (row["id"],)).fetchone():
            raise Conflict(f"{row['title']} 引用了范围外素材，请选共同上级目录或整库确认")
        spec = TimelineSpec.model_validate_json(row["timeline_json"])
        if spec.beats or spec.voice_profile_id or spec.bgm_file or row["output_path"] or conn.execute(
                "SELECT 1 FROM project_exports WHERE project_id=?", (row["id"],)).fetchone():
            raise Conflict(f"{row['title']} 仍有配音、配乐或交付依赖，请保留在原空间并核对归属")


def _inspect_subtrees(db, req):
    """Resolve mount identities outside both the catalog lock and write transaction."""
    with db.connect() as conn:
        source = _pending(conn, "default")
        if source["version"] != req.version or source["name"] != req.confirm_name:
            raise Conflict("名称或空间版本不符，请刷新归属清单")
        root = conn.execute("SELECT path FROM roots WHERE id=?", (req.root_id,)).fetchone()
        if not root:
            raise Conflict("根已变化，请刷新归属清单")
        paths = [r[0] for r in conn.execute("SELECT path FROM files WHERE root_id=?", (req.root_id,))]
        generation = conn.execute("SELECT media FROM v21_state").fetchone()[0]
    prefix = Path(req.rel_dir)
    old = Path(root["path"])
    if old == db.data_dir / "imports":
        raise Conflict("快捷导入收件箱只可留在原空间")
    chosen = old / prefix
    if validate_root(chosen, db.data_dir) != chosen:
        raise Conflict("目录存在别名，请核对原始挂载")
    identities = {}
    for group in {_parts(path, prefix.parts) for path in paths}:
        path = old / group
        if not path.is_dir() or path.resolve() != path:
            raise Conflict("子目录离线或指向别名，请恢复目录后再确认")
        info = path.stat()
        identities[group] = f"{info.st_dev}.{info.st_ino}"
    return generation, identities


def _move(conn, req, root, snapshot):
    generation, identities = snapshot
    if conn.execute("SELECT media FROM main.v21_state").fetchone()[0] != generation:
        raise Conflict("历史目录在预检后发生变化，请重新核对")
    prefix = Path(req.rel_dir)
    old = Path(root["path"])
    chosen = old / prefix
    if conn.execute("SELECT 1 FROM delivery_sources WHERE source_path=? OR instr(source_path,?)=1",
                    (str(chosen), str(chosen)+"/")).fetchone():
        raise Conflict("此目录仍被历史交接引用，请保留在原空间")
    groups = {}
    for item in conn.execute("SELECT * FROM files WHERE root_id=?", (root["id"],)):
        groups.setdefault(_parts(item["path"], prefix.parts), []).append(dict(item))
    if prefix not in groups:
        raise Conflict("目录不在本次历史清单，请刷新")
    _dependencies(conn, [f["id"] for f in groups[prefix]])
    rules = [dict(r) for r in conn.execute("SELECT * FROM root_rules WHERE root_id=?", (root["id"],))]
    for rule in rules:
        if prefix.parts and not any(Path(rule["rel_path"]).is_relative_to(group) for group in groups):
            raise Conflict("上级目录含未分配的分拣规则，请选共同上级目录")
    conn.execute("DELETE FROM root_owners WHERE path=? AND workspace_id='default'", (str(old),))
    for group, files in groups.items():
        path = old / group
        moving = group == prefix
        target = "dst." if moving else "main."
        owner = req.target_id if moving else "default"
        physical = identities[group]
        for r in conn.execute("SELECT * FROM root_owners"):
            a, b = Path(_canonical(str(path))), Path(_canonical(r["path"]))
            if a.is_relative_to(b) or b.is_relative_to(a) or r["physical"] == physical:
                raise Conflict("目录已有归属，请先解除重叠")
        conn.execute("INSERT INTO root_owners VALUES(?,?,?)", (str(path), physical, owner))
        new_id = _identifier("root", path) if prefix.parts else root["id"]
        _insert(conn, target+"roots", dict(root) | dict(id=new_id, label=path.name, path=str(path), allow_api=0))
        for item in files:
            rel = str(Path(item["path"]).relative_to(group))
            if moving:
                _insert(conn, "dst.files", item | dict(root_id=new_id, path=rel))
            else:
                conn.execute("UPDATE main.files SET root_id=?,path=? WHERE id=?", (new_id, rel, item["id"]))
        for rule in rules:
            rel = Path(rule["rel_path"])
            if not rel.is_relative_to(group):
                continue
            if moving:
                _insert(conn, "dst.root_rules", rule | dict(root_id=new_id,rel_path=str(rel.relative_to(group))))
            else:
                conn.execute("UPDATE main.root_rules SET root_id=?,rel_path=? WHERE id=?",
                             (new_id, str(rel.relative_to(group)), rule["id"]))
    for clip in conn.execute("SELECT * FROM main.clips WHERE id IN (SELECT id FROM chosen)"):
        _insert(conn, "dst.clips", dict(clip) | {"vec_row": None})
    for table in ("clip_tags","rule_tags"):
        conn.execute(f"INSERT INTO dst.{table} SELECT * FROM main.{table} WHERE clip_id IN (SELECT id FROM chosen)")
    for vector in conn.execute("SELECT * FROM main.vectors WHERE clip_id IN (SELECT id FROM chosen)"):
        values = dict(vector)
        values.pop("id")
        _insert(conn, "dst.vectors", values)
        conn.execute("UPDATE dst.clips SET vec_row=last_insert_rowid() WHERE id=?", (vector["clip_id"],))
    conn.execute("INSERT INTO dst.projects SELECT * FROM main.projects WHERE id IN (SELECT project_id FROM moving)")
    conn.execute("DELETE FROM main.projects WHERE id IN (SELECT project_id FROM moving)")
    conn.execute("DELETE FROM main.roots WHERE id=?", (root["id"],))
    for schema in ("main","dst"):
        if conn.execute(f"PRAGMA {schema}.foreign_key_check").fetchone():
            raise Conflict("拆分后依赖不完整，已撤销本次分配")


def _pending(conn, key):
    item = _workspace(conn, key)
    if key != "default" or not item["pending"] or item["archived"]:
        raise Conflict("历史归属已处理或空间已归档")
    return item


def register_legacy(app, registry):
    db = registry.db

    @app.get("/api/workspaces/{id}/legacy", tags=["workspaces"])
    def legacy(request: Request, id: Identifier) -> LegacyReport:
        if request.state.workspace["id"] != id:
            raise Mismatch()
        with db.connect() as conn:
            _pending(conn,id)
            return _preview(conn)

    @app.post("/api/workspaces/{id}/assign", tags=["workspaces"])
    def assign(request: Request, id: Identifier, payload: Assignment) -> Workspace:
        if request.state.workspace["id"] != id:
            raise Mismatch()
        if id != "default":
            raise Conflict("此空间不含待归类资料")
        snapshot = _inspect_subtrees(db, payload) if payload.target_id else None
        with registry.lock, ExitStack() as locks, closing(db._connect()) as conn:
            if payload.target_id:
                target = _workspace(conn,payload.target_id)
                if target["pending"] or target["archived"] or registry.busy(target["id"]):
                    raise Conflict("请选空闲、可用且已确认归属的目标空间")
                dest = shard(db, target["id"])
                locks.enter_context(storage_process_lock(dest))
                conn.execute("ATTACH DATABASE ? AS dst", (str(dest.path),))
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    source = _pending(conn,id)
                    if source["version"] != payload.version or source["name"] != payload.confirm_name:
                        raise Conflict("名称或空间版本不符，请刷新归属清单")
                    if payload.target_id:
                        root = conn.execute("SELECT * FROM main.roots WHERE id=?", (payload.root_id,)).fetchone()
                        if not root:
                            raise Conflict("根已变化，请刷新归属清单")
                        _move(conn,payload,root,snapshot)
                    conn.execute("""UPDATE workspaces SET pending=?,version=version+1,
                                 updated_at=CURRENT_TIMESTAMP WHERE id=?""",(int(bool(payload.target_id)),id))
                    return Workspace(**_workspace(conn,id))
            except sqlite3.IntegrityError as exc:
                raise Conflict("目标空间存在重复记录，未分配") from exc
