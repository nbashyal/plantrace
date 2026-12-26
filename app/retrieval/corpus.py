"""Load the small baseline in a consistent, read-only transaction."""

from collections import defaultdict

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.models.evidence import CommentRevision, Evidence, PlanSnapshot, WorkItemSnapshot
from app.retrieval.segmentation import segment_comment, segment_plan, segment_work_item


_PLANS = """
SELECT s.id AS snapshot_id, s.period AS reporting_period, p.source_url, s.body,
       p.github_created_at AS created_at, s.github_updated_at AS updated_at,
       s.observed_at, s.content_hash, x.parser_version
FROM plan_snapshots s
JOIN iteration_plans p ON p.id = s.plan_id
LEFT JOIN snapshot_extractions x ON x.snapshot_id = s.id
ORDER BY s.period, s.id
"""

_ITEMS = """
SELECT i.snapshot_id, i.line_number, i.heading_path, i.description, i.checked,
       i.deferred, i.annotations, i.parent_line_number, parent.description AS parent_description,
       ARRAY(
           SELECT jsonb_build_object('owner', w.owner, 'repository', w.repository, 'number', w.number)
           FROM plan_item_links l JOIN work_items w ON w.id = l.work_item_id
           WHERE l.plan_item_id = i.id
           ORDER BY w.owner, w.repository, w.number
       ) AS linked_targets
FROM plan_items i
LEFT JOIN plan_items parent ON parent.snapshot_id = i.snapshot_id
                           AND parent.line_number = i.parent_line_number
ORDER BY i.snapshot_id, i.line_number
"""

_WORK_ITEMS = """
SELECT s.id AS snapshot_id, s.kind, s.source_url, s.title, s.body,
       s.github_created_at AS created_at, s.github_updated_at AS updated_at,
       s.observed_at, s.content_hash,
       jsonb_build_object('owner', w.owner, 'repository', w.repository, 'number', w.number) AS target
FROM work_item_snapshots s JOIN work_items w ON w.id = s.work_item_id
ORDER BY s.id
"""

_COMMENTS = """
SELECT e.event_key, e.source_url, e.body, e.occurred_at AS created_at,
       e.github_updated_at AS updated_at, e.observed_at, e.content_hash,
       jsonb_build_object('owner', w.owner, 'repository', w.repository, 'number', w.number) AS target
FROM work_item_events e JOIN work_items w ON w.id = e.work_item_id
WHERE e.event_type = 'commented'
ORDER BY e.occurred_at, e.id
"""


async def load_corpus(conn: AsyncConnection) -> list[Evidence]:
    """Read all stored revisions on an idle connection. Never overwrite history."""
    async with conn.transaction(), conn.cursor(row_factory=dict_row) as cursor:
        await cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        items = defaultdict(list)
        await cursor.execute(_ITEMS)
        async for row in cursor:
            items[row["snapshot_id"]].append(row)
        await cursor.execute(_PLANS)
        plans = await cursor.fetchall()
        await cursor.execute(_WORK_ITEMS)
        snapshots = await cursor.fetchall()
        await cursor.execute(_COMMENTS)
        comments = await cursor.fetchall()

    documents = []
    for row in plans:
        if row["parser_version"] is None:
            raise ValueError(f"Missing extraction for plan snapshot {row['snapshot_id']}")
        plan = PlanSnapshot.model_validate(row)
        documents.extend(segment_plan(plan, row["body"], items[plan.snapshot_id]))
    for row in snapshots:
        snapshot = WorkItemSnapshot.model_validate(row)
        documents.extend(segment_work_item(snapshot, row["body"]))
    for row in comments:
        comment = CommentRevision.model_validate(row)
        documents.extend(segment_comment(comment, row["body"] or ""))
    return documents
