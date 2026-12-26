from datetime import date, timedelta

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.models.metrics import (
    CoverageStatus,
    MonthlyMetrics,
    PeriodComparison,
    PlanSource,
    RecurringTarget,
    TargetRecurrence,
    TargetReference,
)


# Rank before filtering by month so a corrected period cannot revive an old snapshot.
_PLAN_SOURCES_SQL = """
WITH latest AS (
    SELECT DISTINCT ON (plan_id) plan_id, id, period, observed_at, content_hash
    FROM plan_snapshots
    ORDER BY plan_id, observed_at DESC, id DESC
), sources AS (
    SELECT s.period, p.source_url, s.id AS snapshot_id, s.observed_at, s.content_hash,
           e.parser_version
    FROM latest s
    JOIN iteration_plans p ON p.id = s.plan_id
    LEFT JOIN snapshot_extractions e ON e.snapshot_id = s.id
    WHERE s.period = ANY(%s::date[]) AND p.repository = %s
)
"""

_MONTHLY_SQL = _PLAN_SOURCES_SQL + """
, counts AS (
    SELECT count(*) AS total_rows,
           count(*) FILTER (WHERE checked) AS checked_rows,
           count(*) FILTER (WHERE deferred) AS deferred_rows,
           count(*) FILTER (WHERE NOT deferred) AS non_deferred_rows,
           count(*) FILTER (WHERE checked AND NOT deferred) AS checked_non_deferred_rows,
           count(*) FILTER (WHERE 'blocked' = ANY(annotations)) AS blocked_rows,
           count(*) FILTER (WHERE NOT deferred AND 'blocked' = ANY(annotations))
               AS blocked_non_deferred_rows
    FROM sources JOIN plan_items USING (snapshot_id)
)
SELECT (SELECT jsonb_agg(s ORDER BY s.snapshot_id) FROM sources s) AS sources,
       counts.*,
       checked_rows::float8 / NULLIF(total_rows, 0) AS overall_completion_rate,
       checked_non_deferred_rows::float8 / NULLIF(non_deferred_rows, 0)
           AS non_deferred_completion_rate,
       deferred_rows::float8 / NULLIF(total_rows, 0) AS deferral_rate,
       blocked_non_deferred_rows::float8 / NULLIF(non_deferred_rows, 0)
           AS non_deferred_blocked_rate
FROM counts
"""


def _coverage(sources: list[PlanSource]) -> CoverageStatus:
    if not sources:
        return "missing_plan"
    if any(source.parser_version is None for source in sources):
        return "missing_extraction"
    return "available"


async def get_monthly_metrics(conn: AsyncConnection, month: date) -> MonthlyMetrics:
    """Count checklist observations in the latest microsoft/vscode plans for the month."""
    month = month.replace(day=1)
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(_MONTHLY_SQL, ([month], "microsoft/vscode"))
        row = await cur.fetchone()

    assert row is not None  # The ungrouped aggregate always produces one row.
    sources = [PlanSource.model_validate(s) for s in row.pop("sources") or []]
    status = _coverage(sources)
    if status != "available":
        return MonthlyMetrics(month=month, status=status, sources=sources)
    return MonthlyMetrics(month=month, status=status, sources=sources, **row)


def _count_delta(before: int | None, after: int | None) -> int | None:
    return None if before is None or after is None else after - before


def _delta_pp(before: float | None, after: float | None) -> float | None:
    return None if before is None or after is None else (after - before) * 100


async def compare_periods(
    conn: AsyncConnection, baseline: date, current: date
) -> PeriodComparison:
    baseline = baseline.replace(day=1)
    current = current.replace(day=1)
    if baseline >= current:
        raise ValueError("Baseline month must precede current month")

    before = await get_monthly_metrics(conn, baseline)
    after = await get_monthly_metrics(conn, current)
    return PeriodComparison(
        baseline=before,
        current=after,
        total_rows_delta=_count_delta(before.total_rows, after.total_rows),
        checked_rows_delta=_count_delta(before.checked_rows, after.checked_rows),
        deferred_rows_delta=_count_delta(before.deferred_rows, after.deferred_rows),
        non_deferred_rows_delta=_count_delta(before.non_deferred_rows, after.non_deferred_rows),
        checked_non_deferred_rows_delta=_count_delta(
            before.checked_non_deferred_rows, after.checked_non_deferred_rows
        ),
        blocked_rows_delta=_count_delta(before.blocked_rows, after.blocked_rows),
        blocked_non_deferred_rows_delta=_count_delta(
            before.blocked_non_deferred_rows, after.blocked_non_deferred_rows
        ),
        overall_completion_rate_delta_pp=_delta_pp(
            before.overall_completion_rate, after.overall_completion_rate
        ),
        non_deferred_completion_rate_delta_pp=_delta_pp(
            before.non_deferred_completion_rate, after.non_deferred_completion_rate
        ),
        deferral_rate_delta_pp=_delta_pp(before.deferral_rate, after.deferral_rate),
        non_deferred_blocked_rate_delta_pp=_delta_pp(
            before.non_deferred_blocked_rate, after.non_deferred_blocked_rate
        ),
    )


_RECURRENCE_SQL = _PLAN_SOURCES_SQL + """
SELECT DISTINCT s.*, i.line_number, w.owner, w.repository, w.number
FROM sources s
LEFT JOIN plan_items i ON i.snapshot_id = s.snapshot_id
LEFT JOIN plan_item_links l ON l.plan_item_id = i.id
LEFT JOIN work_items w ON w.id = l.work_item_id
ORDER BY s.period, s.snapshot_id, i.line_number, w.owner, w.repository, w.number
"""


async def get_recurring_targets(conn: AsyncConnection, month: date) -> TargetRecurrence:
    """Compare distinct linked targets with the immediately preceding calendar month."""
    current_month = month.replace(day=1)
    previous_month = (current_month - timedelta(days=1)).replace(day=1)
    months = [previous_month, current_month]
    sources: dict[date, dict[int, PlanSource]] = {period: {} for period in months}
    targets: dict[date, dict[tuple[str, str, int], list[TargetReference]]] = {
        period: {} for period in months
    }

    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(_RECURRENCE_SQL, (months, "microsoft/vscode"))
        async for row in cur:
            period = row["period"]
            snapshot_id = row["snapshot_id"]
            if snapshot_id not in sources[period]:
                sources[period][snapshot_id] = PlanSource.model_validate(row)
            if row["number"] is None:
                continue  # Keep the plan's coverage even if it has no linked items.
            key = (row["owner"], row["repository"], row["number"])
            targets[period].setdefault(key, []).append(
                TargetReference(snapshot_id=snapshot_id, line_number=row["line_number"])
            )

    current_sources = list(sources[current_month].values())
    previous_sources = list(sources[previous_month].values())
    current_status = _coverage(current_sources)
    previous_status = _coverage(previous_sources)
    current, previous = targets[current_month], targets[previous_month]
    recurring = None
    recurring_count = new_count = rate = None
    if current_status == previous_status == "available":
        recurring = [
            RecurringTarget(
                owner=key[0],
                repository=key[1],
                number=key[2],
                current_references=current[key],
                previous_references=previous[key],
            )
            for key in sorted(current.keys() & previous.keys())
        ]
        recurring_count = len(recurring)
        new_count = len(current) - recurring_count
        rate = recurring_count / len(current) if current else None

    return TargetRecurrence(
        current_month=current_month,
        previous_month=previous_month,
        current_status=current_status,
        previous_status=previous_status,
        current_sources=current_sources,
        previous_sources=previous_sources,
        current_target_count=len(current) if current_status == "available" else None,
        previous_target_count=len(previous) if previous_status == "available" else None,
        recurring_target_count=recurring_count,
        newly_referenced_target_count=new_count,
        recurrence_rate=rate,
        recurring_targets=recurring,
    )
