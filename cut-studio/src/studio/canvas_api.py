"""隔离试装。沿用客户分片连接，新增表按需创建，禁用功能后仍参与客户清理。"""
from __future__ import annotations

import json
import re
from hashlib import sha256
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from .db import Database

Key = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")]
ClipId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
WriteId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
OpeningId = Literal["A", "B", "C"]
Coord = Annotated[float, Field(ge=-1_000_000, le=1_000_000)]
Pair = Annotated[list[Coord], Field(min_length=2, max_length=2)]
RESERVED = frozenset(["source", "A", "B", "C", "body"])
STYLES = ("反差悬念", "结果前置", "痛点共鸣")
NOT_PLAIN_TEXT = re.compile(
    r"(?:\b(?:file|blob|data|javascript):|\bhttps?://|/(?:Users|home|private|Volumes)/|"
    r"[\x00-\x08\x0b\x0c\x0e-\x1f]|<\s*(?:script|iframe|object|svg|img)\b|"
    r"\b(?:api[_ -]?key|authorization|access[_ -]?token|secret)\s*[=:]|"
    r"\bbearer\s+[A-Za-z0-9_.~-]+|\bsk-[a-zA-Z0-9_-]{12,}|[A-Za-z0-9+/]{160})", re.I)


def plain(value: str) -> str:
    if NOT_PLAIN_TEXT.search(value):
        raise ValueError("请只填写纯文字，删除链接、密钥、内嵌媒体或代码标记")
    return value


def fail(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"code": code, "message": message})


def encode(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Opening(StrictModel):
    id: OpeningId
    style: Literal["反差悬念", "结果前置", "痛点共鸣"]
    text: str = Field(max_length=500)
    clip_id: ClipId | None

    validate_text = field_validator("text")(plain)


class Node(StrictModel):
    id: Key
    kind: Literal["note", "shot", "group", "text", "asset"]
    text: str = Field(max_length=1000)
    clip_id: ClipId | None = None

    validate_text = field_validator("text")(plain)


class Link(StrictModel):
    source: Key
    target: Key
    role: Literal["reference", "annotation", "input"]


class Viewport(StrictModel):
    x: Coord
    y: Coord
    zoom: float = Field(ge=0.05, le=8)


class Extra(StrictModel):
    nodes: list[Node] = Field(default_factory=list, max_length=80)
    positions: dict[Key, Pair] = Field(default_factory=dict, max_length=85)
    links: list[Link] = Field(default_factory=list, max_length=150)
    sequence: list[Key] = Field(default_factory=list, max_length=85)
    viewport: Viewport | None = None

    @model_validator(mode="after")
    def check_graph(self):
        keys = {node.id for node in self.nodes}
        if len(keys) != len(self.nodes) or keys & (RESERVED | {"constructor", "prototype"}):
            raise ValueError("节点编号重复或与固定节点重名")
        keys |= RESERVED
        if not set(self.positions).issubset(keys) or not set(self.sequence).issubset(keys):
            raise ValueError("坐标或顺序中引用了不存在的节点")
        if len(set(self.sequence)) != len(self.sequence):
            raise ValueError("顺序中同一节点只允许出现一次")
        for link in self.links:
            if link.source not in keys or link.target not in keys or link.source == link.target:
                raise ValueError("连线端点无效")
        if len(encode(self.model_dump(exclude_none=True)).encode("utf-8")) > 32768:
            raise ValueError("画布元数据上限为 32 KiB")
        return self


class Fields(StrictModel):
    title: str = Field(min_length=1, max_length=100)
    brief: str = Field(max_length=3000)
    body: str = Field(max_length=6500)
    pick: OpeningId
    cards: list[Opening] = Field(min_length=3, max_length=3)
    extra: Extra | None = None

    validate_text = field_validator("title", "brief", "body")(plain)

    @model_validator(mode="after")
    def check_cards(self):
        if not self.title.strip():
            raise ValueError("请填写标题")
        if [(v.id, v.style) for v in self.cards] != list(zip("ABC", STYLES)):
            raise ValueError("请按固定编号与风格保存三个开场")
        if len(encode(self.data()).encode("utf-8")) > 65536:
            raise ValueError("一份画布最多 64 KiB")
        return self

    def data(self):
        # 保留必填的 clip_id: null，元数据中的可选字段则省略 null。
        value = self.model_dump()
        if self.extra is not None:
            value["extra"] = self.extra.model_dump(exclude_none=True)
        return value


class Create(StrictModel):
    request_id: WriteId
    fields: Fields


class Update(Create):
    base_revision: int = Field(ge=1, le=2**53 - 1)


def has_boards(conn):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='canvas_boards_v1'"
    ).fetchone())


def count_boards(conn):
    if not has_boards(conn):
        return 0
    return conn.execute("SELECT COUNT(*) FROM canvas_boards_v1").fetchone()[0]


def remove_boards(conn):
    if has_boards(conn):
        conn.execute("DELETE FROM canvas_boards_v1")


def bindings(value):
    nodes = (value.get("extra") or {}).get("nodes", [])
    return {(node["id"], node["clip_id"]) for node in [*value["cards"], *nodes] if node.get("clip_id")}


def clip_ids(value):
    return {clip for _, clip in bindings(value)}


def missing_files(library, value):
    # 批量读会核查文件在线状态。NAS 检查必须留在数据库写事务之外。
    ids = clip_ids(value)
    if not ids:
        return set()
    batch = library.get_clips(sorted(ids))
    return ids - {c["id"] for c in batch if c["online"]}


def unavailable(conn, ids):
    if not ids:
        return []
    visible = conn.execute("""
        SELECT c.id FROM clips c
          JOIN files f ON c.file_id=f.id JOIN roots r ON r.id=f.root_id
          WHERE c.retired=0 AND r.enabled=1 AND r.detached=0 AND f.online=1
            AND f.hidden=0 AND f.manual_hidden=0 AND c.id IN (SELECT value FROM json_each(?))
    """, (encode(sorted(ids)),))
    return sorted(ids - {r[0] for r in visible})


def find_board(conn, board_id):
    if has_boards(conn):
        row = conn.execute("SELECT * FROM canvas_boards_v1 WHERE id=?", (board_id,)).fetchone()
        if row:
            return row
    fail(404, "CANVAS_NOT_FOUND", "当前客户没有这份画布")


def present(conn, row, missing=()):
    value = json.loads(row["body_json"])
    return dict(id=row["id"], revision=row["revision"], schema_version=1,
                unavailable_clip_ids=sorted(set(missing).union(unavailable(conn, clip_ids(value)))), **value)


def write(db: Database, library, request: Create | Update, board_id=None):
    data = request.fields.data()
    text = encode(data)
    digest = sha256(text.encode()).hexdigest()
    refs = bindings(data)
    missing = missing_files(library, data)
    with db.connect(write=True) as conn:
        if board_id is None:
            # 只在首次有效新建时增加表。正式版须使用宿主的版本化迁移。
            conn.execute("""CREATE TABLE IF NOT EXISTS canvas_boards_v1(
                id TEXT PRIMARY KEY, revision INTEGER NOT NULL, body_json TEXT NOT NULL,
                created_request TEXT UNIQUE NOT NULL, last_request TEXT NOT NULL,
                last_digest TEXT NOT NULL, modified_at TEXT NOT NULL)""")
            row = conn.execute("SELECT * FROM canvas_boards_v1 WHERE created_request=?",
                               (request.request_id,)).fetchone()
            if row:
                if row["revision"] == 1 and row["last_digest"] == digest:
                    return present(conn, row, missing)
                fail(409, "CANVAS_CONFLICT", "新建请求已经使用，请刷新画布列表")
            board_id = uuid4().hex
        else:
            row = find_board(conn, board_id)
            if row["last_request"] == request.request_id:
                if row["revision"] == request.base_revision + 1 and row["last_digest"] == digest:
                    return present(conn, row, missing)
                fail(409, "CANVAS_CONFLICT", "重试内容与已提交版本不一致")
            if row["revision"] != request.base_revision:
                fail(409, "CANVAS_CONFLICT", "其他窗口已保存。请另存副本，或重新载入后继续")
            # 允许保留失联引用，新增引用必须仍在本客户的可见素材库中。
            refs -= bindings(json.loads(row["body_json"]))
        additions = {clip for _, clip in refs}
        if additions & missing or unavailable(conn, additions):
            fail(422, "CANVAS_BAD_CLIP", "新增素材不可用，请从当前客户的素材库重新选择")
        if isinstance(request, Update):
            changed = conn.execute("""UPDATE canvas_boards_v1
                SET revision=revision+1, body_json=?, last_request=?, last_digest=?,
                modified_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=? AND revision=?""",
                (text, request.request_id, digest, board_id, request.base_revision))
            if changed.rowcount != 1:
                fail(409, "CANVAS_CONFLICT", "画布版本已变化")
        else:
            conn.execute("""INSERT INTO canvas_boards_v1 VALUES
                (?,1,?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'))""",
                (board_id, text, request.request_id, request.request_id, digest))
        return present(conn, find_board(conn, board_id), missing)


def build_canvas_router(db: Database, library):
    def current_workspace(request: Request):
        if (request.state.contract != "2.1" or
                request.headers.get("x-workspace-id") != db.workspace_id or
                request.state.workspace["id"] != db.workspace_id):
            fail(422, "WORKSPACE_MISMATCH", "请显式指定当前客户")

    router = APIRouter(prefix="/api/canvas/boards", dependencies=[Depends(current_workspace)])

    @router.get("")
    def boards() -> list[dict]:
        with db.connect() as conn:
            if not has_boards(conn):
                return []
            rows = conn.execute("""SELECT id, revision, json_extract(body_json,'$.title') AS title
                FROM canvas_boards_v1 ORDER BY modified_at DESC, rowid DESC""")
            return [dict(row) for row in rows]

    @router.post("", status_code=201)
    def create(payload: Create) -> dict:
        return write(db, library, payload)

    @router.get("/{board_id}")
    def retrieve(board_id: WriteId) -> dict:
        with db.connect() as conn:
            result = present(conn, find_board(conn, board_id))
        result["unavailable_clip_ids"] = sorted(missing_files(library, result).union(result["unavailable_clip_ids"]))
        return result

    @router.put("/{board_id}")
    def update(board_id: WriteId, payload: Update) -> dict:
        return write(db, library, payload, board_id)

    return router
