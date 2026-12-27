"""Reviewer-facing projections of registered evidence."""

from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field

from app.models.evidence import WorkItemIdentity
from app.models.execution import RelationshipType
from app.models.insights import Alias
from app.models.metrics import MonthlyMetrics, PeriodComparison, RecurrenceSummary


PlanURL = Annotated[str, Field(pattern=r"^https://github\.com/microsoft/vscode/issues/[1-9][0-9]*$")]
Kind = Literal["issue", "pull_request"]


class PlanCitation(BaseModel):
    source_url: PlanURL
    snapshot_id: int
    observed_at: AwareDatetime
    retrospective: Literal[True] = True


class CitedMonth(MonthlyMetrics):
    sources: list[PlanCitation]


class CitedComparison(PeriodComparison):
    baseline: CitedMonth
    current: CitedMonth


class CitedRecurrence(RecurrenceSummary):
    current_sources: list[PlanCitation]
    previous_sources: list[PlanCitation]


class NumericalEvidence(BaseModel):
    alias: Alias
    type: Literal["monthly_metrics", "period_comparison", "target_recurrence"]
    values: CitedMonth | CitedComparison | CitedRecurrence


class Excerpt(BaseModel):
    text: str
    part: int
    start_line: int | None
    end_line: int | None


class PlanningEvidence(PlanCitation):
    alias: Alias
    type: Literal["plan_intro", "plan_section", "checklist_item"]
    month: date
    excerpt: Excerpt
    heading_path: tuple[str, ...]
    parent_line_number: int | None
    linked_targets: tuple[WorkItemIdentity, ...]


class ExecutionSource(BaseModel):
    alias: Alias
    source_url: str
    target: WorkItemIdentity
    kind: Kind


class PassageEvidence(ExecutionSource):
    type: Literal["work_item", "comment"]
    excerpts: tuple[Excerpt, ...]
    created_at: AwareDatetime
    updated_at: AwareDatetime | None
    snapshot_id: int | None = None


class EventEvidence(ExecutionSource):
    type: Literal["execution_event"]
    event_type: Literal["closed", "reopened", "merged", "commented", "milestoned", "demilestoned"]
    occurred_at: AwareDatetime
    updated_at: AwareDatetime | None
    excerpt: str | None = None
    milestone_title: str | None = None


class RelationshipEvidence(BaseModel):
    alias: Alias
    type: Literal["relationship"]
    event_type: RelationshipType
    occurred_at: AwareDatetime
    updated_at: AwareDatetime | None
    source: WorkItemIdentity
    source_url: str
    source_kind: Kind
    destination: WorkItemIdentity
    destination_url: str
    destination_kind: Kind
    timeline_owner: Literal["source", "destination"]
    direction: Literal["incoming", "outgoing"]


ResolvedEvidence = PlanningEvidence | NumericalEvidence | PassageEvidence | EventEvidence | RelationshipEvidence
