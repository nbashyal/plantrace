import re
from datetime import UTC, date, datetime
from typing import Literal, Self

from pydantic import (
    AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator,
)

from app.models.evidence import Evidence, PlanSnapshot, WorkItemIdentity
from app.models.execution import ExecutionEvent, RelationshipEvent
from app.models.metrics import MonthlyMetrics, PeriodComparison, RecurrenceSummary


class InvestigationScope(BaseModel, frozen=True):
    """Reporting periods are retrospective. The cutoff bounds execution evidence."""

    month: date
    compare_to: date | None = None
    cutoff: AwareDatetime
    target: WorkItemIdentity | None = None

    @field_validator("month", "compare_to")
    @classmethod
    def reporting_month(cls, value: date | None) -> date | None:
        return value.replace(day=1) if value else None

    @field_validator("cutoff")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def chronological(self) -> Self:
        if self.compare_to is not None and self.compare_to >= self.month:
            raise ValueError("Comparison month must precede reporting month")
        return self

    def includes_plan(self, source: PlanSnapshot) -> bool:
        return source.reporting_period in (self.month, self.compare_to) and bool(
            re.fullmatch(r"https://github.com/microsoft/vscode/issues/[0-9]+", source.source_url)
        )


class ExecutionBudget(BaseModel, frozen=True):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    max_tool_calls: int = Field(default=4, ge=0)
    max_model_decisions: int = Field(default=5, ge=0)
    max_evidence_bytes: int = Field(default=64 * 1024, ge=0)
    max_graph_depth: int = Field(default=2, ge=0)
    deadline_seconds: float = Field(default=30.0, ge=0)


class OwnedEvent(BaseModel, frozen=True):
    """An execution event needs the owner from its enclosing TargetHistory."""

    owning_target: WorkItemIdentity
    event: ExecutionEvent


EvidenceRecord = (
    Evidence | MonthlyMetrics | PeriodComparison | RecurrenceSummary | OwnedEvent | RelationshipEvent
)
Rejection = Literal["invalid_arguments", "unauthorized", "duplicate", "budget_exhausted"]
Outcome = Literal["success", "empty", "unavailable", "error"] | Rejection
FinishReason = Literal["complete", "insufficient_evidence"]
TerminationReason = FinishReason | Literal[
    "tool_calls", "model_decisions", "evidence_bytes", "deadline",
    "invalid_decision", "model_error", "tool_error", "cancelled",
]


class ToolCallRecord(BaseModel, frozen=True):
    name: str = Field(min_length=1)
    arguments: dict[str, JsonValue]
    outcome: Outcome
    evidence_aliases: tuple[str, ...] = ()
    details: dict[str, JsonValue] = Field(default_factory=dict)
