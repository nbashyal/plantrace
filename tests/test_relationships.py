import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.config import Settings
from app.db import create_pool
from app.models.evidence import WorkItemIdentity
from app.retrieval.corpus import load_corpus
from app.retrieval.segmentation import execution_eligible
from app.services import relationships
from app.services.relationships import get_related_targets, get_target_history


def microsoft(repository, number):
    return WorkItemIdentity(owner="microsoft", repository=repository, number=number)


UI = microsoft("vscode", 248725)
ENV = microsoft("vscode-python-environments", 938)
PET261 = microsoft("python-environment-tools", 261)
PET263 = microsoft("python-environment-tools", 263)
PR940 = microsoft("vscode-python-environments", 940)
PLAN = microsoft("vscode", 271045)


def november(day):
    return datetime(2025, 11, day, tzinfo=UTC)


def history(target, cutoff, **pagination):
    async def read():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            return await get_target_history(conn, target, cutoff, **pagination)

    return asyncio.run(read())


def test_ui_closure_and_redirection_without_future_body():
    before = history(UI, november(8), limit=25)
    after = history(UI, november(12), limit=25)
    assert before.timeline_coverage == after.timeline_coverage == "partial"
    assert before.total_events == 12 and after.total_events == 14
    assert before.snapshot is after.snapshot is None
    assert before.events == after.events[2:]
    closed, comment = after.events[:2]
    assert closed.event_type == "closed" and closed.updated_at is None
    assert closed.occurred_at == comment.occurred_at
    assert comment.event_key == "commented:3517618748"
    assert "focus on [#270210]" in comment.body
    assert comment.related_target is None
    assert comment.source_url.endswith("/248725#issuecomment-3517618748")
    assert history(UI, closed.occurred_at, limit=25).events == before.events
    assert "Tokenize VS Code UI" not in after.model_dump_json()
    assert "2025-12-26" not in after.model_dump_json()


def test_environment_closure_and_direct_references():
    before = history(ENV, november(5))
    after = history(ENV, november(8))
    assert before.total_events == 2 and after.total_events == 4
    assert before.snapshot is after.snapshot is None
    assert before.events == after.events[2:]
    assert before.events[0].related_target == microsoft("vscode-python-environments", 940)
    assert before.events[0].related_url.endswith("/pull/940")
    assert after.events[0].event_type == "closed"
    assert after.events[1].event_key == "commented:3492360091"
    assert "still need to be completed on the PET side" in after.events[1].body


def test_title_only_pr_and_exclusive_snapshot_revision():
    result = history(PET261, november(26))
    assert result.target == PET261 and result.total_events == 5
    assert result.snapshot.kind == "pull_request"
    assert result.snapshot.body is None and result.snapshot.title
    assert result.events[1].event_key == "commented:3576129533"
    assert "python-environment-tools/pull/263" in result.events[1].body
    at_revision = history(PET261, result.snapshot.updated_at)
    assert at_revision.snapshot is None and at_revision.events == result.events
    assert history(PET261, result.snapshot.updated_at + timedelta(microseconds=1)) == (
        result.model_copy(update={"cutoff": result.snapshot.updated_at + timedelta(microseconds=1)})
    )


def test_merge_and_lifecycle_boundaries():
    before = history(PET263, november(25), limit=25)
    after = history(PET263, november(26), limit=25)
    assert before.total_events == 19 and after.total_events == 23
    assert before.snapshot is None
    assert not any(e.event_type == "merged" for e in before.events)
    closed, merged, _, milestone = after.events[:4]
    assert (closed.event_type, merged.event_type) == ("closed", "merged")
    assert merged.occurred_at == closed.occurred_at == after.snapshot.updated_at
    assert milestone.milestone_title == "November 2025"
    assert before.events == after.events[4:]
    assert history(PET263, merged.occurred_at).snapshot is None
    assert {"state", "state_reason", "closed_at", "merged_at"}.isdisjoint(after.snapshot.model_dump())
    assert all(e.occurred_at < after.cutoff for e in after.events)
    assert all(e.updated_at is None or e.updated_at < after.cutoff for e in after.events)


@pytest.mark.parametrize("cutoff, total", [
    (november(26), 23), (datetime(2026, 3, 1, tzinfo=UTC), 28),
])
def test_eligible_pagination_and_tied_order(cutoff, total):
    pages = [history(PET263, cutoff, offset=n) for n in (0, 10, 20, 30)]
    assert [page.total_events for page in pages] == [total] * 4
    assert [page.has_more for page in pages] == [True, True, False, False]
    assert [len(page.events) for page in pages] == [10, 10, total - 20, 0]
    events = [e for page in pages for e in page.events]
    assert len({e.event_key for e in events}) == total
    assert events == sorted(events, key=lambda e: (-e.occurred_at.timestamp(), e.event_key))
    assert history(PET263, cutoff, limit=25).events == events[:25]
    assert history(PET263, cutoff, limit=1, offset=1).events == events[1:2]
    assert history(PET263, cutoff) == pages[0]


def test_edited_comment_matches_canonical_source_and_eligibility():
    async def read():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            return await load_corpus(conn)

    key = "commented:3077947572"
    doc = next(d for d in asyncio.run(read()) if getattr(d.source, "event_key", None) == key)
    edited = datetime(2025, 7, 16, 21, 32, 56, tzinfo=UTC)
    assert doc.source.updated_at == edited
    for cutoff in (edited.replace(hour=12, minute=0, second=0), edited, edited + timedelta(microseconds=1)):
        result = history(UI, cutoff)
        matches = [e for e in result.events if e.event_key == key]
        assert bool(matches) == execution_eligible(doc, cutoff) == (cutoff > edited)
    (comment,) = matches
    assert result.target == doc.source.target
    assert comment.occurred_at == doc.source.created_at
    assert comment.updated_at == edited
    assert comment.content_hash == doc.source.content_hash
    assert comment.source_url == doc.source.source_url


def test_coverage_and_identity_isolation():
    unknown = history(microsoft("vscode", 999999999), november(26))
    unenriched = history(microsoft("vscode", 251621), november(26))
    assert unknown.status == "unknown_target" and unenriched.status == "unenriched"
    for result in (unknown, unenriched):
        assert result.total_events is result.timeline_coverage is result.snapshot is None
        assert result.events == [] and not result.has_more
    assert history(microsoft("vscode", 263), november(26)).status == "unknown_target"
    assert history(PET263.model_copy(update={"owner": "other"}), november(26)).status == "unknown_target"
    missing = history(microsoft("vscode-python-environments", 940), november(8))
    assert missing.status == "enriched" and missing.timeline_coverage == "unknown"
    assert missing.snapshot is not None and missing.total_events == 0
    empty = history(UI, datetime(2025, 5, 12, 14, tzinfo=UTC))
    assert empty.status == "enriched" and empty.timeline_coverage == "partial"
    assert empty.total_events == 0 and empty.events == [] and not empty.has_more


def test_normalize_cutoff():
    local = datetime.fromisoformat("2025-11-11T19:00:00-05:00")
    result = history(UI, local)
    assert result.cutoff.tzinfo is UTC
    assert result == history(UI, november(12))


@pytest.mark.parametrize("cutoff", [None, datetime(2025, 11, 8), "2025-11-08"])
def test_invalid_cutoff(cutoff):
    with pytest.raises(ValueError, match="timezone-aware"):
        history(UI, cutoff)


@pytest.mark.parametrize("invalid", [
    {"limit": 0}, {"limit": 26}, {"limit": True}, {"limit": 1.5},
    {"offset": -1}, {"offset": False}, {"offset": 0.5},
])
def test_invalid_pagination(invalid):
    with pytest.raises(ValueError):
        history(UI, november(12), **invalid)


def related(target, cutoff, **pagination):
    async def read():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            return await get_related_targets(conn, target, cutoff, **pagination)

    return asyncio.run(read())


@pytest.mark.parametrize("target, expected", [
    (ENV, [(PR940, "incoming"), (PET261, "outgoing"), (PLAN, "incoming")]),
    (PET261, [(PET263, "outgoing"), (PR940, "incoming"), (ENV, "incoming")]),
    (PET263, [
        (PR940, "incoming"), (microsoft("vscode-python", 25551), "incoming"),
        (PET261, "incoming"), (microsoft("vscode-python-environments", 667), "incoming"),
    ]),
])
def test_real_cross_references(target, expected):
    result = related(target, november(8))
    assert result.status == "enriched" and result.target == target
    assert result.total_neighbors == len(expected) and not result.has_more
    assert [n.target for n in result.neighbors] == [identity for identity, _ in expected]
    for neighbor, (identity, direction) in zip(result.neighbors, expected, strict=True):
        (event,) = neighbor.relationships
        assert event.direction == direction
        assert event.event_type == "cross-referenced"
        assert event.source == (identity if direction == "incoming" else target)
        assert event.destination == event.owning_target
        assert event.destination == (target if direction == "incoming" else identity)
        assert event.occurred_at < result.cutoff and event.updated_at < result.cutoff


def test_reverse_lookup_from_unenriched_target_preserves_provenance():
    reverse = related(PLAN, november(8))
    assert reverse.status == "unenriched" and reverse.total_neighbors == 2
    assert [n.target for n in reverse.neighbors] == [UI, ENV]
    (outgoing,) = reverse.neighbors[1].relationships
    (incoming,) = related(ENV, november(8)).neighbors[2].relationships
    assert outgoing == incoming.model_copy(update={"direction": "outgoing"})
    assert outgoing.source == PLAN and outgoing.destination == ENV
    original = next(e for e in history(ENV, november(8)).events if e.related_target == PLAN)
    assert outgoing.event_key == original.event_key
    assert outgoing.source_url == original.source_url
    assert outgoing.related_url == original.related_url
    assert outgoing.content_hash == original.content_hash


def test_two_hops_require_separate_calls_then_dated_history():
    first = related(ENV, november(8))
    assert PET263 not in [n.target for n in first.neighbors]
    intermediate = next(n.target for n in first.neighbors if n.target == PET261)
    second = related(intermediate, november(8))
    endpoint = next(n.target for n in second.neighbors if n.target == PET263)
    assert not any(e.event_type == "merged" for e in history(endpoint, november(25)).events)
    assert any(e.event_type == "merged" for e in history(endpoint, november(26)).events)


def test_october_reference_boundary_and_no_text_inference():
    when = datetime(2025, 10, 7, 13, 56, 30, tzinfo=UTC)
    source = microsoft("vscode", 270210)
    before = related(UI, when - timedelta(microseconds=1), limit=25)
    exact = related(UI, when, limit=25)
    after = related(UI, when + timedelta(microseconds=1), limit=25)
    assert before.neighbors == exact.neighbors == after.neighbors[1:]
    assert before.total_neighbors == exact.total_neighbors == 7
    assert after.total_neighbors == 8 and after.neighbors[0].target == source
    (event,) = after.neighbors[0].relationships
    assert event.occurred_at == when and event.event_type == "cross-referenced"
    assert event.source == source and event.destination == UI
    # The November 11 comment mentions #270210 but adds no structured edge.
    assert related(UI, november(8)).neighbors == related(UI, november(12)).neighbors


def test_neighbor_pagination_and_future_edges():
    full = related(UI, november(8), limit=25)
    first = related(UI, november(8))
    rest = related(UI, november(8), offset=5)
    assert full.total_neighbors == first.total_neighbors == rest.total_neighbors == 9
    assert first.limit == 5 and first.has_more and not rest.has_more
    assert first.neighbors + rest.neighbors == full.neighbors
    assert first == related(UI, november(8))
    beyond = related(UI, november(8), offset=9)
    assert beyond.total_neighbors == 9 and not beyond.neighbors and not beyond.has_more
    assert related(ENV, november(8)).total_neighbors == 3
    assert related(ENV, november(17)).neighbors[0].target == microsoft("vscode", 277757)


def test_same_number_isolation_missing_and_empty_neighborhoods():
    cutoff = datetime(2025, 12, 1, tzinfo=UTC)
    linked = related(microsoft("python-environment-tools", 227), cutoff)
    empty = related(microsoft("vscode-python-environments", 227), cutoff)
    assert linked.status == empty.status == "unenriched"
    assert [n.target for n in linked.neighbors] == [PET263]
    assert empty.total_neighbors == 0 and empty.neighbors == []
    unknown = related(PET263.model_copy(update={"owner": "other"}), cutoff)
    assert unknown.status == "unknown_target" and unknown.total_neighbors is None
    assert not unknown.neighbors and not unknown.has_more
    early = related(ENV, datetime(2025, 10, 1, tzinfo=UTC))
    assert early.status == "enriched" and early.total_neighbors == 0


def test_neighbor_request_validation():
    local = datetime.fromisoformat("2025-11-07T19:00:00-05:00")
    result = related(ENV, local)
    assert result.cutoff.tzinfo is UTC and result == related(ENV, november(8))
    with pytest.raises(ValueError, match="timezone-aware"):
        related(ENV, datetime(2025, 11, 8))
    for invalid in ({"limit": 0}, {"limit": 26}, {"limit": True}, {"offset": -1}, {"offset": 0.5}):
        with pytest.raises(ValueError):
            related(ENV, november(8), **invalid)


@pytest.fixture
def synthetic_relationships(monkeypatch):
    """Read-only SQL fixtures. The public baseline has no blocking events."""
    fixtures = """
    WITH work_items(id, owner, repository, number) AS (
        VALUES (1, 'example', 'a', 1), (2, 'example', 'b', 1), (3, 'example', 'c', 1)
    ), work_item_sync_state(work_item_id, timeline_coverage) AS (
        VALUES (1, 'partial'), (2, 'partial')
    ), work_item_events AS (
        SELECT id, work_item_id, related_work_item_id, event_type, event_key,
               timestamptz '2025-11-01 00:00Z' + day_offset * interval '1 day' AS occurred_at,
               updated_at AS github_updated_at, 'https://example.org/owner' AS source_url,
               'https://example.org/related' AS related_url, lpad(id::text, 64, '0') AS content_hash
        FROM (VALUES
            (1, 1, 2, 'blocks',       'shared', 0, NULL::timestamptz),
            (2, 2, 1, 'blocked_by',   'shared', 0, NULL),
            (3, 1, 2, 'unblocks',     'remove', 1, NULL),
            (4, 2, 1, 'unblocked_by', 'remove', 2, NULL),
            (5, 1, 1, 'blocks',       'loop',   3, NULL),
            (6, 1, 3, 'blocks',       'shared', 0, '2025-11-06 00:00Z'),
            (7, 2, 1, 'blocks',       'other',  8, NULL)
        ) v(id, work_item_id, related_work_item_id, event_type, event_key, day_offset, updated_at)
    ),
    """
    sql = fixtures + relationships._RELATED_SQL.lstrip().removeprefix("WITH ")
    monkeypatch.setattr(relationships, "_RELATED_SQL", sql)
    return [WorkItemIdentity(owner="example", repository=r, number=1) for r in "abc"]


def test_synthetic_block_actions_and_reverse_lookup(synthetic_relationships):
    a, b, _ = synthetic_relationships
    forward = related(a, november(6), limit=1)
    reverse = related(b, november(6))
    assert forward.total_neighbors == 1 and not forward.has_more
    assert forward.neighbors[0].target == b
    events = forward.neighbors[0].relationships
    assert [e.event_type for e in events] == ["unblocked_by", "unblocks", "blocks", "blocked_by"]
    assert [e.owning_target for e in events] == [b, a, a, b]
    assert all(e.source == a and e.destination == b and e.direction == "outgoing" for e in events)
    assert reverse.neighbors[0].relationships == [
        e.model_copy(update={"direction": "incoming"}) for e in events
    ]


def test_synthetic_revision_selection_before_endpoint_filtering(synthetic_relationships):
    a, b, c = synthetic_relationships
    assert related(c, november(6)).total_neighbors == 0
    after = related(a, november(7), limit=1)
    assert after.total_neighbors == 2 and after.has_more
    assert len(after.neighbors[0].relationships) == 3
    assert related(a, november(7), offset=1).neighbors[0].target == c
    assert len(related(b, november(7)).neighbors[0].relationships) == 3
    assert related(c, november(7)).neighbors[0].relationships[0].updated_at == november(6)
    assert related(a, november(10)).neighbors[0].relationships[0].direction == "incoming"
