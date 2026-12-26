from datetime import date

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.models.metrics import MonthlyMetrics, PeriodComparison


# Rank before filtering by month so a corrected period cannot revive an old snapshot.
_MONTHLY_SQL = """
WITH latest AS (
    SELECT DISTINCT ON (plan_id) plan_id, id, period, observed_at, content_hash
    FROM plan_snapshots
    ORDER BY plan_id, observed_at DESC, id DESC
), sources AS (
    SELECT p.source_url, s.id AS snapshot_id, s.observed_at, s.content_hash,
           e.parser_version
    FROM latest s
    JOIN iteration_plans p ON p.id = s.plan_id
    LEFT JOIN snapshot_extractions e ON e.snapshot_id = s.id
    WHERE s.period = %s AND p.repository = %s
), counts AS (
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


async def get_monthly_metrics(conn: AsyncConnection, month: date) -> MonthlyMetrics:
    """Count checklist observations in the latest microsoft/vscode plans for the month."""
    month = month.replace(day=1)
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(_MONTHLY_SQL, (month, "microsoft/vscode"))
        row = await cur.fetchone()

    assert row is not None  # The ungrouped aggregate always produces one row.
    sources = row.pop("sources") or []
    if not sources:
        return MonthlyMetrics(month=month, status="missing_plan", sources=[])
    if any(source["parser_version"] is None for source in sources):
        return MonthlyMetrics(month=month, status="missing_extraction", sources=sources)
    return MonthlyMetrics(month=month, status="available", sources=sources, **row)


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
