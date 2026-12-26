from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel


CoverageStatus = Literal["available", "missing_plan", "missing_extraction"]


class PlanSource(BaseModel):
    source_url: str
    snapshot_id: int
    observed_at: datetime
    content_hash: str
    parser_version: str | None


class MonthlyMetrics(BaseModel):
    """Unavailable months have null counts. Extracted empty plans have zero counts."""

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
    overall_completion_rate: float | None = None
    non_deferred_completion_rate: float | None = None
    deferral_rate: float | None = None
    non_deferred_blocked_rate: float | None = None


class PeriodComparison(BaseModel):
    """Signed changes from baseline to current. Rate changes use percentage points."""

    baseline: MonthlyMetrics
    current: MonthlyMetrics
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


class TargetReference(BaseModel):
    snapshot_id: int
    line_number: int


class RecurringTarget(BaseModel):
    owner: str
    repository: str
    number: int
    current_references: list[TargetReference]
    previous_references: list[TargetReference]


class TargetRecurrence(BaseModel):
    """A null overlap means coverage is incomplete. An empty list means no overlap."""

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
    recurrence_rate: float | None
    recurring_targets: list[RecurringTarget] | None
