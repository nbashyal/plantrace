"""Current GitHub state is separate from historical investigation evidence."""

from datetime import date
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from app.models.citations import Kind, PlanCitation
from app.models.evidence import WorkItemIdentity
from app.models.metrics import TargetReference


class BlockedObservation(TargetReference):
    description: str
    checked: bool
    deferred: bool
    linked_targets: list[WorkItemIdentity]


class TargetStatus(BaseModel, frozen=True):
    target: WorkItemIdentity
    state: Literal["open", "closed", "unavailable", "skipped"]
    kind: Kind | None = None
    source_url: str | None = None
    retrieved_at: AwareDatetime | None = None
    reason: Literal[
        "not_found", "access_denied", "rate_limited", "timeout", "upstream_error",
        "invalid_response", "invalid_target", "request_limit",
    ] | None = None


class LiveBlockers(BaseModel):
    """Plan annotations are retrospective. Only target statuses reflect current GitHub lookups."""

    month: date
    sources: list[PlanCitation]
    checked_at: AwareDatetime
    github_requests: int
    blocked_observations: int
    deferred_blocked_observations: int
    unlinked_observations: int
    distinct_targets: int
    open_targets: int
    closed_targets: int
    unavailable_targets: int
    skipped_targets: int
    closed_fraction: float | None = Field(description="Closed / (open + closed), null if none verified.")
    observations: list[BlockedObservation]
    targets: list[TargetStatus]
    limitations: list[str]
