from typing import Literal

from pydantic import AwareDatetime, BaseModel

from app.models.evidence import WorkItemIdentity, WorkItemSnapshot


class ExecutionSnapshot(WorkItemSnapshot):
    """Eligible title and body. Lifecycle evidence comes from dated events."""

    body: str | None


class ExecutionEvent(BaseModel):
    """The target and event key identify the event across stored revisions."""

    event_key: str
    event_type: Literal[
        "closed", "reopened", "merged", "commented", "cross-referenced",
        "milestoned", "demilestoned", "blocked_by", "unblocked_by", "blocks", "unblocks",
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
    status: Literal["unknown_target", "unenriched", "enriched"]
    snapshot: ExecutionSnapshot | None
    timeline_coverage: Literal["unknown", "partial", "complete"] | None
    events: list[ExecutionEvent]
    total_events: int | None
    limit: int
    offset: int
    has_more: bool
