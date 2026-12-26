"""Canonical evidence and its source revision, independent of retrieval ranking."""

from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, Field, computed_field, field_validator, model_validator


MAX_PASSAGE_CHARS = 2000
SourceType = Literal["plan_intro", "plan_section", "checklist_item", "work_item", "comment"]


class WorkItemIdentity(BaseModel, frozen=True):
    owner: str
    repository: str
    number: int


class SourceRevision(BaseModel, frozen=True):
    source_url: str
    content_hash: str  # Original database hash, distinct from the passage hash.
    created_at: AwareDatetime
    updated_at: AwareDatetime | None
    observed_at: AwareDatetime

    @field_validator("created_at", "updated_at", "observed_at")
    @classmethod
    def normalize_utc(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None


class PlanSnapshot(SourceRevision):
    snapshot_id: int
    reporting_period: date
    parser_version: str
    retrospective: Literal[True] = True


class WorkItemSnapshot(SourceRevision):
    snapshot_id: int
    target: WorkItemIdentity
    kind: Literal["issue", "pull_request"]
    title: str

    def title_parts(self) -> list[str]:
        """Exact title-only passages allowed without body coordinates."""
        remaining = self.title.strip()
        parts = []
        while len(remaining) > MAX_PASSAGE_CHARS:
            boundary = remaining.rfind(" ", 0, MAX_PASSAGE_CHARS + 1)
            stop = boundary if boundary > 0 else MAX_PASSAGE_CHARS
            parts.append(remaining[:stop].rstrip())
            remaining = remaining[stop:].lstrip()
        if remaining:
            parts.append(remaining)
        return parts


class CommentRevision(SourceRevision):
    target: WorkItemIdentity
    event_key: str


class ChecklistContext(BaseModel, frozen=True):
    description: str
    checked: bool
    deferred: bool
    annotations: tuple[str, ...]
    parent_line_number: int | None
    parent_description: str | None
    linked_targets: tuple[WorkItemIdentity, ...]


class Evidence(BaseModel, frozen=True):
    """One bounded passage. Body coordinates are inclusive and one-based."""

    source_type: SourceType
    source: PlanSnapshot | WorkItemSnapshot | CommentRevision
    retrieval_text: str = Field(min_length=1, max_length=MAX_PASSAGE_CHARS)
    heading_path: tuple[str, ...] = ()
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    checklist: ChecklistContext | None = None
    part: int = Field(default=1, ge=1)
    segmentation_version: Literal["v1"] = "v1"

    @model_validator(mode="after")
    def validate_provenance(self) -> Self:
        expected = {"work_item": WorkItemSnapshot, "comment": CommentRevision}
        if not isinstance(self.source, expected.get(self.source_type, PlanSnapshot)):
            raise ValueError("Source revision does not match evidence type")
        if (self.source_type == "checklist_item") != (self.checklist is not None):
            raise ValueError("Checklist context belongs on every checklist item only")
        if self.start_line is None or self.end_line is None:
            if not isinstance(self.source, WorkItemSnapshot) or self.start_line != self.end_line:
                raise ValueError("Only title-only passages may omit body coordinates")
            parts = self.source.title_parts()
            if self.heading_path or self.part > len(parts) or self.retrieval_text != parts[self.part - 1]:
                raise ValueError("Passage must match the corresponding source title part")
        elif self.start_line > self.end_line or (self.checklist and self.start_line != self.end_line):
            raise ValueError("Invalid source line range")
        return self

    @computed_field
    @property
    def content_hash(self) -> str:
        return sha256(self.retrieval_text.encode("utf-8")).hexdigest()

    @computed_field
    @property
    def evidence_id(self) -> str:
        # Re-observing a revision does not change its identity. Include the part
        # because even identical fragments can occur on the same source line.
        revision = self.source.model_dump_json(exclude={"observed_at"})
        key = (
            f"{self.segmentation_version}:{self.source_type}:{revision}:"
            f"{self.start_line}:{self.end_line}:{self.part}:{self.content_hash}"
        )
        return sha256(key.encode("utf-8")).hexdigest()


class SearchHit(BaseModel):
    evidence: Evidence
    score: float
    rank: int


class ChecklistResult(BaseModel):
    """Total matching observations before pagination and one page of evidence."""

    total_matches: int
    items: list[Evidence]
    has_more: bool
