"""Current GitHub state is separate from historical investigation evidence."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel

from app.models.citations import Kind
from app.models.evidence import WorkItemIdentity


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
