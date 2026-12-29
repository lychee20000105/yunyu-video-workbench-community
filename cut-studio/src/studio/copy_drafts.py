"""Copywriting options and SQLite-backed editable drafts."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Response
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, JsonValue

from .db import Database

CopyMode = Literal["polish", "expand", "clone"]
CopyPlatform = Literal["douyin", "channels", "xiaohongshu"]
CopyStyle = Literal["story", "tips", "pain_contrast"]
TargetSeconds = Literal[30, 45, 60, 90]


class CopyOptions(BaseModel):
    mode: CopyMode = "polish"
    platform: CopyPlatform = "douyin"
    style: CopyStyle = "story"
    target_sec: TargetSeconds = 60


class DraftInput(CopyOptions):
    model_config = ConfigDict(extra="forbid")

    id: str | None = Field(default=None, min_length=1, max_length=200)
    title: str = ""
    source_text: str = ""
    reference_text: str = ""
    reference_url: str = ""
    result: dict[str, JsonValue] = Field(default_factory=dict, validation_alias=AliasChoices("result", "result_json"))
    selected_hook_index: int = Field(default=0, ge=0, le=2)
    endpoint_id: str | None = None


class DraftPublic(DraftInput):
    id: str
    updated_at: str


def _draft(row) -> dict:
    data = dict(row)
    data["result"] = json.loads(data.pop("result_json"))
    return data


def list_drafts(db: Database) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM copy_drafts ORDER BY updated_at DESC, id LIMIT 100")
        return [_draft(row) for row in rows]


def save_draft(db: Database, draft: DraftInput) -> dict:
    # SQLite serializes concurrent partial edits. Only fields supplied by the editor
    # are replaced when an existing draft is saved.
    values = draft.model_dump(exclude={"id"}, exclude_unset=draft.id is not None)
    if "result" in values:
        values["result_json"] = json.dumps(values.pop("result"), ensure_ascii=False, allow_nan=False)
    with db.connect(write=True) as conn:
        values["updated_at"] = datetime.now(UTC).isoformat()
        if draft.id is None:
            values["id"] = uuid4().hex
            columns = ", ".join(values)
            params = ", ".join(f":{key}" for key in values)
            row = conn.execute(f"INSERT INTO copy_drafts ({columns}) VALUES ({params}) RETURNING *", values).fetchone()
        else:
            assignments = ", ".join(f"{key} = :{key}" for key in values)
            row = conn.execute(f"UPDATE copy_drafts SET {assignments} WHERE id = :id RETURNING *",
                               values | {"id": draft.id}).fetchone()
            if row is None:
                raise KeyError("草稿不存在")
        return _draft(row)


def delete_draft(db: Database, draft_id: str) -> None:
    with db.connect(write=True) as conn:
        if not conn.execute("DELETE FROM copy_drafts WHERE id = ?", (draft_id,)).rowcount:
            raise KeyError("草稿不存在")


def build_draft_router(db: Database) -> APIRouter:
    router = APIRouter(prefix="/api/copy/drafts", tags=["文案工坊"])

    @router.get("", description="按最后编辑时间降序返回最近 100 条草稿。")
    def drafts() -> list[DraftPublic]:
        return list_drafts(db)

    @router.post("", status_code=201, description="省略 id 新建草稿；传入已有 id 只更新已提交的字段。")
    def save(payload: DraftInput) -> DraftPublic:
        return save_draft(db, payload)

    @router.delete("/{id}", status_code=204)
    def remove(id: str) -> Response:
        delete_draft(db, id)
        return Response(status_code=204)

    return router
