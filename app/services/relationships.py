from datetime import UTC, datetime

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.models.evidence import WorkItemIdentity
from app.models.execution import (
    ExecutionSnapshot,
    RelatedTarget,
    RelatedTargets,
    RelationshipEvent,
    TargetHistory,
)


# Apply execution_eligible's source-time rules before selecting revisions.
# Non-comment events may have only an occurrence timestamp.
_SUBJECT_AND_EVENTS_SQL = """
WITH subject AS (
    SELECT w.id, ss.timeline_coverage
    FROM work_items w
    LEFT JOIN work_item_sync_state ss ON ss.work_item_id = w.id
    WHERE w.owner = %(owner)s AND w.repository = %(repository)s AND w.number = %(number)s
), revisions AS (
    SELECT DISTINCT ON (e.work_item_id, e.event_key) e.*
    FROM work_item_events e
    WHERE e.occurred_at < %(cutoff)s
      AND (e.github_updated_at < %(cutoff)s
           OR (e.event_type <> 'commented' AND e.github_updated_at IS NULL))
    ORDER BY e.work_item_id, e.event_key, coalesce(e.github_updated_at, e.occurred_at) DESC, e.id DESC
)
"""

_HISTORY_SQL = _SUBJECT_AND_EVENTS_SQL + """
, snapshot AS (
    SELECT s.id AS snapshot_id, s.kind, s.title, s.body, s.source_url, s.content_hash,
           s.github_created_at AS created_at, s.github_updated_at AS updated_at, s.observed_at
    FROM work_item_snapshots s JOIN subject t ON t.id = s.work_item_id
    WHERE s.github_created_at <= s.github_updated_at AND s.github_updated_at < %(cutoff)s
    ORDER BY s.github_updated_at DESC, s.observed_at DESC, s.id DESC
    LIMIT 1
), eligible AS (
    SELECT e.event_key, e.event_type, e.occurred_at, e.github_updated_at AS updated_at,
           e.observed_at, e.source_url, e.content_hash, e.body, e.milestone_title, e.related_url,
           CASE WHEN r.id IS NOT NULL THEN jsonb_build_object(
               'owner', r.owner, 'repository', r.repository, 'number', r.number
           ) END AS related_target
    FROM revisions e JOIN subject t ON t.id = e.work_item_id
    LEFT JOIN work_items r ON r.id = e.related_work_item_id
)
SELECT t.timeline_coverage, (SELECT to_jsonb(s) FROM snapshot s) AS snapshot,
       (SELECT count(*) FROM eligible) AS total_events,
       ARRAY(SELECT to_jsonb(e) FROM eligible e
             ORDER BY e.occurred_at DESC, e.event_key
             LIMIT %(limit)s OFFSET %(offset)s) AS events
FROM subject t
"""


_RELATED_SQL = _SUBJECT_AND_EVENTS_SQL + """
SELECT t.timeline_coverage, n.owner, n.repository, n.number,
       e.work_item_id = t.id AS owns_event,
       e.event_key, e.event_type, e.occurred_at, e.github_updated_at AS updated_at,
       e.source_url, e.related_url, e.content_hash
FROM subject t
LEFT JOIN revisions e
  ON (e.work_item_id = t.id OR e.related_work_item_id = t.id)
 AND e.work_item_id <> e.related_work_item_id
 AND e.event_type IN ('cross-referenced', 'blocked_by', 'unblocked_by', 'blocks', 'unblocks')
LEFT JOIN work_items n ON n.id = CASE WHEN e.work_item_id = t.id
                                      THEN e.related_work_item_id ELSE e.work_item_id END
ORDER BY e.occurred_at DESC, n.owner, n.repository, n.number, e.work_item_id, e.event_key
"""


def _validate_request(cutoff: datetime, limit: int, offset: int) -> datetime:
    if not isinstance(cutoff, datetime) or cutoff.utcoffset() is None:
        raise ValueError("cutoff must be a timezone-aware datetime")
    if type(limit) is not int or not 1 <= limit <= 25:
        raise ValueError("limit must be an integer between 1 and 25")
    if type(offset) is not int or offset < 0:
        raise ValueError("offset must be a nonnegative integer")
    return cutoff.astimezone(UTC)


async def get_target_history(
    conn: AsyncConnection,
    target: WorkItemIdentity,
    cutoff: datetime,
    *,
    limit: int = 10,
    offset: int = 0,
) -> TargetHistory:
    """Return one page of the target's own timeline before an exclusive UTC cutoff."""
    cutoff = _validate_request(cutoff, limit, offset)
    params = target.model_dump() | {"cutoff": cutoff, "limit": limit, "offset": offset}
    async with conn.cursor(row_factory=dict_row) as cursor:
        await cursor.execute(_HISTORY_SQL, params)
        row = await cursor.fetchone()

    if row is None or row["timeline_coverage"] is None:
        return TargetHistory(
            target=target, cutoff=cutoff, status="unknown_target" if row is None else "unenriched",
            snapshot=None, timeline_coverage=None, events=[], total_events=None,
            limit=limit, offset=offset, has_more=False,
        )

    snapshot = row["snapshot"]
    return TargetHistory(
        target=target,
        cutoff=cutoff,
        status="enriched",
        snapshot=ExecutionSnapshot(target=target, **snapshot) if snapshot else None,
        timeline_coverage=row["timeline_coverage"],
        events=row["events"],
        total_events=row["total_events"],
        limit=limit,
        offset=offset,
        has_more=offset + limit < row["total_events"],
    )


def relationship_endpoints(
    owner: WorkItemIdentity, related: WorkItemIdentity, event_type: str,
) -> tuple[WorkItemIdentity, WorkItemIdentity]:
    """Cross-references and passive block events are recorded on the destination."""
    return (owner, related) if event_type in ("blocks", "unblocks") else (related, owner)


async def get_related_targets(
    conn: AsyncConnection,
    target: WorkItemIdentity,
    cutoff: datetime,
    *,
    limit: int = 5,
    offset: int = 0,
) -> RelatedTargets:
    """Return immediate neighbors ordered by newest eligible event, then identity."""
    cutoff = _validate_request(cutoff, limit, offset)
    async with conn.cursor(row_factory=dict_row) as cursor:
        await cursor.execute(_RELATED_SQL, target.model_dump() | {"cutoff": cutoff})
        rows = await cursor.fetchall()

    # A known target with no edges produces one null event via the left join.
    status = "unknown_target"
    if rows:
        status = "unenriched" if rows[0]["timeline_coverage"] is None else "enriched"

    # First occurrence fixes neighbor order. Keep all supporting events together.
    groups: dict[WorkItemIdentity, list[RelationshipEvent]] = {}
    for row in rows:
        if row["event_key"] is None:
            continue
        neighbor = WorkItemIdentity.model_validate(row)
        owner, related = (target, neighbor) if row["owns_event"] else (neighbor, target)
        source, destination = relationship_endpoints(owner, related, row["event_type"])
        event = RelationshipEvent(
            source=source,
            destination=destination,
            direction="outgoing" if source == target else "incoming",
            owning_target=owner,
            **row,
        )
        groups.setdefault(neighbor, []).append(event)

    page = list(groups.items())[offset:offset + limit]
    return RelatedTargets(
        target=target,
        cutoff=cutoff,
        status=status,
        total_neighbors=len(groups) if rows else None,
        neighbors=[RelatedTarget(target=n, relationships=events) for n, events in page],
        limit=limit,
        offset=offset,
        has_more=offset + limit < len(groups),
    )
