from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel


class PlanSource(BaseModel):
    source_url: str
    snapshot_id: int
    observed_at: datetime
    content_hash: str
    parser_version: str | None


class MonthlyMetrics(BaseModel):
    """Unavailable months have null counts. Extracted empty plans have zero counts."""

    month: date
    status: Literal["available", "missing_plan", "missing_extraction"]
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
