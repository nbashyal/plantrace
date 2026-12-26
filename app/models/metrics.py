from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


CoverageStatus = Literal["available", "missing_plan", "missing_extraction"]


class PlanSource(BaseModel):
    """Plan URL and pinned snapshot. A null parser version indicates missing extraction."""

    source_url: str
    snapshot_id: int
    observed_at: datetime
    content_hash: str
    parser_version: str | None


class MonthlyMetrics(BaseModel):
    """Each checklist line counts once, including unlinked and nested items.

    Deferred rows are under a Deferred heading. Blocked rows carry the blocked
    annotation. Checked means the checkbox is marked. Missing coverage gives null
    counts. Extracted empty plans have zero counts. Rates are unrounded fractions
    and a zero denominator gives null.
    """

    month: date
    status: CoverageStatus
    sources: list[PlanSource]
    total_rows: int | None = None
    checked_rows: int | None = None
    deferred_rows: int | None = None
    non_deferred_rows: int | None = None
    checked_non_deferred_rows: int | None = None
    blocked_rows: int | None = None
    blocked_non_deferred_rows: int | None = None
    overall_completion_rate: float | None = Field(None, description="Checked rows / total rows.")
    non_deferred_completion_rate: float | None = Field(
        None, description="Checked non-deferred rows / non-deferred rows."
    )
    deferral_rate: float | None = Field(None, description="Deferred rows / total rows.")
    non_deferred_blocked_rate: float | None = Field(
        None, description="Blocked non-deferred rows / non-deferred rows."
    )


class ComparisonSummary(BaseModel):
    """Baseline and signed changes (current minus baseline).

    Counts are in rows. Rate deltas are in percentage points. Each delta is
    null when either underlying value is unavailable or undefined.
    """

    baseline: MonthlyMetrics
    total_rows_delta: int | None
    checked_rows_delta: int | None
    deferred_rows_delta: int | None
    non_deferred_rows_delta: int | None
    checked_non_deferred_rows_delta: int | None
    blocked_rows_delta: int | None
    blocked_non_deferred_rows_delta: int | None
    overall_completion_rate_delta_pp: float | None
    non_deferred_completion_rate_delta_pp: float | None
    deferral_rate_delta_pp: float | None
    non_deferred_blocked_rate_delta_pp: float | None


class PeriodComparison(ComparisonSummary):
    current: MonthlyMetrics


class TargetReference(BaseModel):
    """One-based Markdown line within a source snapshot."""

    snapshot_id: int
    line_number: int


class RecurringTarget(BaseModel):
    owner: str
    repository: str
    number: int
    current_references: list[TargetReference]
    previous_references: list[TargetReference]


class RecurrenceSummary(BaseModel):
    """Distinct linked targets by owner, repository and number across all checklist rows.

    Recurring targets appear in both months. Newly referenced targets are absent
    from the preceding calendar month. Missing coverage makes both counts null.
    """

    current_month: date
    previous_month: date
    current_status: CoverageStatus
    previous_status: CoverageStatus
    current_sources: list[PlanSource]
    previous_sources: list[PlanSource]
    current_target_count: int | None
    previous_target_count: int | None
    recurring_target_count: int | None
    newly_referenced_target_count: int | None
    recurrence_rate: float | None = Field(
        description="Recurring / current targets. Null for missing coverage or zero current targets."
    )


class TargetRecurrence(RecurrenceSummary):
    """A null overlap means coverage is incomplete. An empty list means no overlap."""

    recurring_targets: list[RecurringTarget] | None


class MetricsResponse(BaseModel):
    metrics: MonthlyMetrics
    recurrence: RecurrenceSummary
    comparison: ComparisonSummary | None


class MetricsWithTargets(MetricsResponse):
    recurrence: TargetRecurrence
