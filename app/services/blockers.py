"""Join retrospective checklist references to current state without writing either back."""

import asyncio
from collections import Counter
from datetime import UTC, date, datetime

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.github import GitHubClient
from app.models.blockers import BlockedObservation, LiveBlockers, TargetStatus
from app.models.citations import PlanCitation
from app.services.analytics import get_monthly_metrics


_MAX_TARGETS = 5
_BLOCKED = """
SELECT i.snapshot_id, i.line_number, i.description, i.checked, i.deferred,
       ARRAY(
           SELECT jsonb_build_object('owner', w.owner, 'repository', w.repository, 'number', w.number)
           FROM plan_item_links l JOIN work_items w ON w.id = l.work_item_id
           WHERE l.plan_item_id = i.id
           ORDER BY w.owner, w.repository, w.number
       ) AS linked_targets
FROM plan_items i
WHERE i.snapshot_id = ANY(%s) AND 'blocked' = ANY(i.annotations)
ORDER BY i.snapshot_id, i.line_number
"""


async def blocked_plan(conn: AsyncConnection, month: date) -> tuple[list[PlanCitation], list[BlockedObservation]]:
    # Use exactly the snapshots selected by /metrics, including valid plans with zero blockers.
    metrics = await get_monthly_metrics(conn, month)
    if metrics.status == "missing_plan":
        raise LookupError("Planning month not found")
    if metrics.status == "missing_extraction":
        raise ValueError("Planning extraction unavailable")
    sources = [PlanCitation.model_validate(s, from_attributes=True) for s in metrics.sources]
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(_BLOCKED, ([s.snapshot_id for s in sources],))
        rows = [BlockedObservation.model_validate(row) async for row in cur]
    return sources, rows


async def verify_blockers(
    github: GitHubClient, month: date, sources: list[PlanCitation], rows: list[BlockedObservation],
) -> LiveBlockers:
    identities = list(dict.fromkeys(t for row in rows for t in row.linked_targets))
    results = await asyncio.gather(*(github.lookup(t) for t in identities[:_MAX_TARGETS]))
    targets = [status for status, _ in results]
    targets.extend(TargetStatus(target=t, state="skipped", reason="request_limit")
                   for t in identities[_MAX_TARGETS:])
    counts = Counter(t.state for t in targets)
    verified = counts["open"] + counts["closed"]
    unlinked = sum(not row.linked_targets for row in rows)
    limitations = [
        "Plan annotations are retrospective. GitHub states reflect each lookup time.",
        "Reassess closed items with owners. Closure alone proves neither resolution nor delivery.",
    ]
    if unlinked:
        limitations.append("Blocked observations without links cannot be checked on GitHub.")
    if counts["unavailable"] or counts["skipped"]:
        limitations.append("The closed fraction excludes unavailable and skipped targets.")
    return LiveBlockers(
        month=month, sources=sources, checked_at=datetime.now(UTC),
        github_requests=sum(started for _, started in results),
        blocked_observations=len(rows), deferred_blocked_observations=sum(r.deferred for r in rows),
        unlinked_observations=unlinked, distinct_targets=len(identities),
        open_targets=counts["open"], closed_targets=counts["closed"],
        unavailable_targets=counts["unavailable"], skipped_targets=counts["skipped"],
        closed_fraction=counts["closed"] / verified if verified else None,
        observations=rows, targets=targets, limitations=limitations,
    )
