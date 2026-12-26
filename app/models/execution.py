from typing import Literal

from pydantic import AwareDatetime, BaseModel

from app.models.evidence import WorkItemIdentity, WorkItemSnapshot


TargetStatus = Literal["unknown_target", "unenriched", "enriched"]
RelationshipType = Literal["cross-referenced", "blocked_by", "unblocked_by", "blocks", "unblocks"]


class ExecutionSnapshot(WorkItemSnapshot):
    """Eligible title and body. Lifecycle evidence comes from dated events."""

    body: str | None


class ExecutionEvent(BaseModel):
    """The target and event key identify the event across stored revisions."""

    event_key: str
    event_type: Literal[
        "closed", "reopened", "merged", "commented", "milestoned", "demilestoned", RelationshipType,
    ]
    occurred_at: AwareDatetime
    updated_at: AwareDatetime | None
    observed_at: AwareDatetime
    source_url: str
    content_hash: str
    body: str | None
    milestone_title: str | None
    related_target: WorkItemIdentity | None
    related_url: str | None


class TargetHistory(BaseModel):
    """Counts describe eligible stored events only. Coverage describes the
    collected timeline. Observation time is separate from source-time eligibility.
    """

    target: WorkItemIdentity
    cutoff: AwareDatetime
    status: TargetStatus
    snapshot: ExecutionSnapshot | None
    timeline_coverage: Literal["unknown", "partial", "complete"] | None
    events: list[ExecutionEvent]
    total_events: int | None
    limit: int
    offset: int
    has_more: bool


class RelationshipEvent(BaseModel):
    """A dated action. URLs retain their stored roles on the owning timeline."""

    source: WorkItemIdentity
    destination: WorkItemIdentity
    direction: Literal["incoming", "outgoing"]
    event_type: RelationshipType
    owning_target: WorkItemIdentity
    event_key: str
    occurred_at: AwareDatetime
    updated_at: AwareDatetime | None
    source_url: str
    related_url: str
    content_hash: str


class RelatedTarget(BaseModel):
    target: WorkItemIdentity
    relationships: list[RelationshipEvent]


class RelatedTargets(BaseModel):
    """One page of distinct neighbors. A missing target has an unknown count."""

    target: WorkItemIdentity
    cutoff: AwareDatetime
    status: TargetStatus
    total_neighbors: int | None
    neighbors: list[RelatedTarget]
    limit: int
    offset: int
    has_more: bool
