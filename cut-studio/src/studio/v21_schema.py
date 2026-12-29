"""Strict V2.1 editing and admission intents. No compiled data is writable."""
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


ID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class NumberConfirmation(Intent):
    start_word_id: ID
    end_word_id: ID
    evidence_hash: ID
    value: str = Field(min_length=1, max_length=128)


class SourceInput(Intent):
    clip_id: ID
    audio_stream_index: int = Field(default=0, ge=0)
    single_speaker: bool = False


class SourceChange(Intent):
    source_id: ID
    base_revision: int = Field(ge=0)
    clip_id: ID
    audio_stream_index: int = Field(ge=0)


class PlanSelection(Intent):
    plan_id: ID
    base_revision: int = Field(ge=0)
    selected_ids: list[ID] = Field(min_length=1, max_length=500)


class ApplySelection(PlanSelection):
    preview_digest: ID
    idempotency_key: ID


class Admission(Intent):
    event_id: str | None = Field(default=None, min_length=1, max_length=128)
    publish_consent: Literal["approved", "denied"] | None = None
    contains_minor: Literal[True] | None = None
    manual_hidden: bool | None = None
    evidence: str | None = Field(default=None, min_length=1, max_length=500)
    reusable: bool | None = None

    @model_validator(mode="after")
    def check(self) -> Self:
        if not self.model_fields_set - {"evidence"} or any(getattr(self, k) is None for k in self.model_fields_set):
            raise ValueError("缺少有效变更")
        if (self.publish_consent == "approved" or self.reusable) and not (self.evidence or "").strip():
            raise ValueError("请登记批准依据")
        if self.event_id is not None and not self.event_id.strip():
            raise ValueError("事件不能为空")
        return self


class PreviewBatch(Intent):
    phase: Literal["preview"]
    file_ids: list[ID] | None = Field(default=None, min_length=1, max_length=50000)
    clip_ids: list[ID] | None = Field(default=None, min_length=1, max_length=50000)
    root_id: ID | None = None
    rel_dir: str = Field(default="", max_length=4096)
    recursive: bool = False
    changes: Admission
    operator: str = Field(default="local", min_length=1, max_length=128)

    @model_validator(mode="after")
    def one_source(self) -> Self:
        if sum(map(bool, [self.file_ids, self.clip_ids, self.root_id])) != 1 or (
                not self.root_id and (self.rel_dir or self.recursive)):
            raise ValueError("请选择文件、窗口或根目录中的一种")
        return self


class CommitBatch(Intent):
    phase: Literal["commit"]
    snapshot_id: ID
    confirmed_groups: list[Literal["eligible"]] = Field(min_length=1, max_length=1)
    idempotency_key: ID


class UndoBatch(Intent):
    phase: Literal["undo"]
    batch_id: ID
    idempotency_key: ID


class BatchGroup(Intent):
    id: Literal["eligible"]
    files: int
    clips: int
    usable_seconds: float


class Exclusion(Intent):
    file_id: ID
    path: str
    reasons: list[str]


class AdmissionPreview(Intent):
    snapshot_id: ID
    files: int
    clips: int
    usable_seconds: float
    affected_projects: int
    groups: list[BatchGroup]
    excluded: list[Exclusion]
    reasons: dict[str,int]


class AdmissionResult(Intent):
    batch_id: ID
    updated: int


class UndoResult(Intent):
    restored: int
    skipped: list[ID]


class Anchor(Intent):
    suggestion_id: ID
    reason: str
    safe: bool
    source_id: ID
    start_word_id: ID
    end_word_id: ID


class Shorten(Anchor):
    kind: Literal["silence"]
    src_in: float
    src_out: float
    preselected: bool


class Highlight(Anchor):
    kind: Literal["emphasis_words"]


class Card(Anchor):
    kind: Literal["widget"]
    primary_text: str


class Repeat(Anchor):
    kind: Literal["retake"]
    previous_word_id: ID | None


class Insert(Anchor):
    kind: Literal["broll"]
    clip_id: ID
    duration: float
    broll_src_in: float


class NumberConflict(Intent):
    kind: Literal["number_conflict"]
    start_word_id: ID
    end_word_id: ID
    evidence_hash: ID
    options: list[str]


class PackagePlan(Intent):
    project_id: ID
    plan_id: ID
    base_revision: int
    expires_at: int
    mode: Literal["local","llm"]
    suggestions: list[Annotated[Shorten | Highlight | Card | Repeat | Insert, Field(discriminator="kind")]]
    warnings: list[NumberConflict]
    fallback_reason: str | None


class PackageDiff(Intent):
    removed_seconds: float
    covers: int
    widgets: int
    emphasis: int
    coverage: float


class Preflight(Intent):
    can_publish: bool
    can_handoff: bool
    offline_ids: list[ID]
    warnings: list[str]
    blocked: list[str]
    conversions: list[str]
