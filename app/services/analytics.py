from datetime import date

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.models.metrics import MonthlyMetrics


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
