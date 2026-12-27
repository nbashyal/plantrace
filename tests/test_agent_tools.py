import asyncio
import json
from datetime import UTC, date, datetime
from hashlib import sha256
from unittest.mock import Mock

import pytest

from app.agent.context import InvestigationState
from app.agent.orchestrator import _context
from app.agent.tools import ToolDispatcher, tool_definitions
from app.config import Settings
from app.db import create_pool
from app.models.evidence import CommentRevision, WorkItemIdentity
from app.models.execution import ExecutionEvent, RelationshipEvent
from app.models.investigation import ExecutionBudget, InvestigationScope, OwnedEvent
from app.retrieval.corpus import load_corpus
from app.retrieval.segmentation import segment_comment
from app.services.evidence import EvidenceService
from app.services.search import SearchService


def target(repo, number):
    return {"owner": "microsoft", "repository": repo, "number": number}


ENV = target("vscode-python-environments", 938)
ENV667 = target("vscode-python-environments", 667)
PET261 = target("python-environment-tools", 261)
PET263 = target("python-environment-tools", 263)
UI = target("vscode", 248725)
PYTHON = ("get_checklist_items", {"month": "2025-10", "heading": "Python", "blocked": True})


def history(item, **page):
    return "get_target_history", {"target": item, **page}


@pytest.fixture(scope="module")
def services():
    async def read():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            return await load_corpus(conn)

    documents = asyncio.run(read())
    return EvidenceService(documents), SearchService(documents)


def investigation(month=10, compare=None, day=26, root=None, **limits):
    scope = InvestigationScope(
        month=date(2025, month, 1), compare_to=date(2025, compare, 1) if compare else None,
        cutoff=datetime(2025, 11, day, tzinfo=UTC), target=root,
    )
    return InvestigationState("Trace the evidence", scope, budget=ExecutionBudget(**limits))


def run(services, state, *calls):
    async def execute():
        async with create_pool(Settings()) as pool:
            tools = ToolDispatcher(state, *services, pool)
            results = [await tools.dispatch(*call) for call in calls]
            assert pool.get_stats()["pool_available"] == pool.get_stats()["pool_size"]
            return results

    return asyncio.run(execute())


def test_contracts_are_closed_and_json_serializable():
    definitions = tool_definitions()
    assert {d["name"] for d in definitions} == {
        "get_metrics", "get_checklist_items", "get_plan_context", "get_target_history", "search_evidence",
    }
    for tool in definitions:
        assert tool["type"] == "function" and tool["description"]
        schema = tool["parameters"]
        assert schema["additionalProperties"] is False
        assert "cutoff" not in schema["properties"]
        for nested in schema.get("$defs", {}).values():
            assert nested["additionalProperties"] is False
    json.dumps(definitions)


def test_metrics_context_and_filters(services):
    state = investigation(9, compare=8)
    metrics, context, blocked, deferred = run(
        services, state,
        ("get_metrics", {"month": "2025-09", "compare_to": "2025-08"}),
        ("get_plan_context", {"month": "2025-09"}),
        ("get_checklist_items", {"month": "2025-09", "blocked": True}),
        ("get_checklist_items", {"month": "2025-09", "blocked": True, "deferred": True}),
    )
    comparison, recurrence = metrics["evidence"].values()
    assert comparison["baseline"]["total_rows"] == 106
    assert comparison["current"]["checked_rows"] == 15
    assert recurrence["recurring_target_count"] == 46
    assert "only 1 dev week" in json.dumps(context)
    assert context["retrospective"]
    assert blocked["pagination"]["total"] == 3 and deferred["pagination"]["total"] == 2
    assert set(deferred["aliases"]) < set(blocked["aliases"]) and not deferred["evidence"]
    assert deferred["remaining_tool_calls"] == 0
    assert WorkItemIdentity(**UI) in state.discovered_targets
    assert all(word not in json.dumps(metrics) for word in ("snapshot_id", "content_hash", "parser_version"))


def test_comparison_month_and_internal_lookback(services):
    metrics, denied, january = run(
        services, investigation(9, compare=1),
        ("get_metrics", {"month": "2025-09"}),
        ("get_metrics", {"month": "2025-08"}),
        ("get_metrics", {"month": "2025-01"}),
    )
    assert metrics["evidence"]["E2"]["previous_month"] == "2025-08-01"
    assert denied["outcome"] == "unauthorized"
    assert january["evidence"]["E4"]["previous_status"] == "missing_plan"
    assert january["evidence"]["E4"]["recurrence_rate"] is None


@pytest.mark.parametrize("day,total", [(8, 17), (26, 23)])
def test_two_hops_in_four_calls(services, day, total):
    state = investigation(day=day)
    responses = run(services, state, PYTHON, history(ENV), history(PET261), history(PET263, limit=25))
    checklist, extension, pet, final = responses
    assert [r["remaining_tool_calls"] for r in responses] == [3, 2, 1, 0]
    assert all(r["outcome"] == "success" for r in responses)
    assert checklist["pagination"]["total"] == 1
    assert PET261 in extension["neighbors"] and PET263 in pet["neighbors"]
    assert "still need to be completed on the PET side" in json.dumps(extension)
    shared = set(extension["aliases"]) & set(pet["aliases"])
    assert shared and shared.isdisjoint(pet["evidence"])
    edge = state.registry.resolve(next(iter(shared)))
    assert isinstance(edge, RelationshipEvent)
    assert edge.source.model_dump() == ENV and edge.destination.model_dump() == PET261
    assert edge.source_url and edge.content_hash
    assert final["coverage"]["timeline"] == "partial"
    assert final["coverage"]["graph_depth_limit"] and final["neighbors"] == []
    edges = [v for v in final["evidence"].values() if v["type"] == "cross-referenced"]
    assert edges and all(v["destination"] == "microsoft/python-environment-tools#263" for v in edges)
    assert any(v["source"] == "microsoft/vscode-python-environments#667" for v in edges)
    assert final["pagination"]["events"]["total"] == total
    assert len(final["aliases"]) == total
    assert state.remaining(WorkItemIdentity(**PET263))["graph_hops"] == 0
    assert WorkItemIdentity(**ENV667) not in state.discovered_targets
    assert ("merged" in [v["type"] for v in final["evidence"].values()]) == (day == 26)
    assert ("python-environment-tools/pull/263" in json.dumps(pet)) == (day == 26)
    assert len(state.tool_calls) == 4
    for alias in state.registry.compact():
        record = state.registry.resolve(alias)
        if isinstance(record, (OwnedEvent, RelationshipEvent)):
            event = record.event if isinstance(record, OwnedEvent) else record
            assert event.occurred_at < state.scope.cutoff
            assert event.updated_at is None or event.updated_at < state.scope.cutoff


def test_history_state_follows_authorization_and_direct_queries(services):
    state = investigation(max_tool_calls=5)

    def check(target, queried, hops):
        assert {
            "target": target, "history_authorized": True, "history_queried": queried,
            "remaining_expansion_hops": hops,
        } in _context(state)["targets"]

    denied, _ = run(services, state, history(ENV), PYTHON)
    assert denied["outcome"] == "unauthorized"
    check(ENV, False, 2)
    run(services, state, history(ENV))
    check(ENV, True, 2)
    check(PET261, False, 1)
    run(services, state, history(PET261))
    check(PET261, True, 1)
    check(PET263, False, 0)
    final, = run(services, state, history(PET263))
    assert final["outcome"] == "success" and final["coverage"]["graph_depth_limit"]
    check(PET263, True, 0)
    assert all(row["target"] != ENV667 for row in _context(state)["targets"])


def test_empty_history_is_queried_without_implying_complete_coverage(services):
    state = investigation(root=PET263, max_graph_depth=0)
    empty, = run(services, state, history(PET263, offset=100))
    assert empty["outcome"] == "empty"
    view = _context(state)
    assert view["targets"][0]["history_queried"] is True
    assert view["tool_calls"][0]["outcome"] == "empty"
    assert view["tool_calls"][0]["details"]["coverage"]["timeline"] == "partial"


def test_depth_limited_timeline_reference_does_not_authorize_lookup(services):
    state = investigation(max_tool_calls=6)
    *_, timeline, denied = run(
        services, state, PYTHON, history(ENV), history(PET261), history(PET263, limit=25), history(ENV667),
    )
    assert timeline["coverage"]["graph_depth_limit"]
    assert any(
        e.get("source") == "microsoft/vscode-python-environments#667"
        for e in timeline["evidence"].values()
    )
    assert timeline["remaining_tool_calls"] == 2
    assert denied["outcome"] == "unauthorized" and denied["remaining_tool_calls"] == 1
    assert WorkItemIdentity(**ENV667) not in state.discovered_targets
    allowed, = run(services, investigation(root=ENV667), history(ENV667))
    assert allowed["outcome"] == "success"


def test_history_depth_cap_and_pagination(services, monkeypatch):
    graph = Mock()
    monkeypatch.setattr("app.agent.tools.relationships.get_related_targets", graph)
    first, second, denied = run(
        services, investigation(root=PET263, max_graph_depth=0),
        history(PET263), history(PET263, offset=10), history(PET261),
    )
    assert first["pagination"]["events"] == {"limit": 10, "offset": 0, "total": 23, "has_more": True}
    assert set(first["aliases"]).isdisjoint(second["aliases"])
    assert denied["outcome"] == "unauthorized"
    graph.assert_not_called()


def test_access_only_from_returned_links_and_neighbor_pages(services):
    state = investigation()
    plan, page, denied, next_page = run(
        services, state, PYTHON, history(ENV, limit=1), history(PET261),
        history(ENV, limit=1, offset=2),
    )
    assert plan["outcome"] == "success"
    assert page["pagination"]["neighbors"]["has_more"] and len(page["neighbors"]) == 1
    assert denied["outcome"] == "unauthorized"
    assert next_page["neighbors"] == [PET261]
    assert WorkItemIdentity(**PET261) in state.discovered_targets


def test_checklist_pagination_false_and_empty_filters(services):
    args = {"month": "2025-09", "blocked": True, "limit": 1}
    first, second, empty = run(
        services, investigation(9),
        ("get_checklist_items", args | {"deferred": False}),
        ("get_checklist_items", args | {"offset": 1}),
        ("get_checklist_items", args | {"heading": "unrelated"}),
    )
    assert first["pagination"]["total"] == 1
    assert second["pagination"] == {"offset": 1, "limit": 1, "total": 3, "has_more": True}
    assert empty["outcome"] == "empty" and empty["pagination"]["total"] == 0


def test_search_scope_normalization_and_upgrades(services):
    query = {"target": UI, "query": "closing focus", "source_types": ["comment"]}
    state = investigation(9, root=UI)
    passage, duplicate, timeline, plan = run(
        services, state,
        ("search_evidence", query),
        ("search_evidence", query | {"month": "2025-09", "query": "  Closing   FOCUS ", "limit": 5}),
        history(UI),
        ("search_evidence", {"query": "development week"}),
    )
    assert passage["evidence"]["E1"]["type"] == "comment"
    assert duplicate["outcome"] == "duplicate"
    assert timeline["evidence"]["E1"]["type"] == "commented"
    assert isinstance(state.registry.resolve("E1"), OwnedEvent)
    assert "only 1 dev week" in json.dumps(plan)
    assert all(doc["month"] == "2025-09-01" for doc in plan["evidence"].values())
    earlier, = run(services, investigation(9, root=UI, day=8), ("search_evidence", query))
    assert earlier["outcome"] == "empty"


@pytest.fixture
def split_comment():
    when = datetime(2025, 11, 25, tzinfo=UTC)
    body = "\n\n".join(f"{word} {text} " + "x " * 550 for word, text in (
        ("first", "shared"), ("middle", "unmatched"), ("last", "shared"),
    ))
    source = CommentRevision(
        target=WorkItemIdentity(**UI), event_key="commented:1",
        source_url="https://example.org/comment/1", content_hash=sha256(body.encode()).hexdigest(),
        created_at=when, updated_at=when, observed_at=when,
    )
    full = OwnedEvent(owning_target=source.target, event=ExecutionEvent(
        event_key=source.event_key, event_type="commented", occurred_at=when,
        updated_at=when, observed_at=when, source_url=source.source_url,
        content_hash=source.content_hash, body=body, milestone_title=None,
        related_target=None, related_url=None,
    ))
    other = source.model_copy(update={
        "event_key": "commented:2", "source_url": "https://example.org/comment/2",
        "content_hash": sha256(b"shared unrelated").hexdigest(),
    })
    parts = list(segment_comment(source, body))
    docs = [*parts, *segment_comment(other, "shared unrelated")]
    return parts, full, SearchService(docs)


def search_comments(tools, query):
    return asyncio.run(tools.dispatch("search_evidence", {
        "query": query, "target": UI, "source_types": ["comment"],
    }))


def test_split_search_preserves_matching_parts_and_unrelated_hit(split_comment):
    parts, full, search = split_comment
    state = investigation(root=UI)
    tools = ToolDispatcher(state, Mock(), search, Mock())
    hits = search.search("shared", target=full.owning_target, cutoff=state.scope.cutoff)
    assert len(hits) == 3
    result = search_comments(tools, "shared")
    assert result["outcome"] == "success"
    assert len(result["aliases"]) == 2
    alias, = [k for k, v in result["evidence"].items() if "first" in v["text"]]
    assert "last" in result["evidence"][alias]["text"]
    assert "middle" not in result["evidence"][alias]["text"]
    assert state.registry.resolve(alias).passages == (parts[0], parts[2])
    assert any(v["text"] == "shared unrelated" for v in result["evidence"].values())
    assert search_comments(tools, "last")["evidence"] == {}
    assert state.registry.register(full) == alias
    assert state.registry.new_evidence()[alias]["text"] == full.event.body
    assert search_comments(tools, "first")["evidence"] == {}
    assert state.registry.resolve(alias) == full
    tools.pool.connection.assert_not_called()


def test_split_search_accumulates_across_queries_and_respects_cutoff(split_comment):
    parts, full, search = split_comment
    state = investigation(root=UI)
    tools = ToolDispatcher(state, Mock(), search, Mock())
    assert search_comments(tools, "last")["aliases"] == ["E1"]
    assert state.registry.resolve("E1") == parts[2]
    second = search_comments(tools, "first")
    assert second["aliases"] == ["E1"]
    assert second["evidence"] == state.registry.compact()
    assert state.registry.resolve("E1").passages == (parts[0], parts[2])
    assert state.registry.bytes_used == len(state.registry.serialize())
    earlier = ToolDispatcher(investigation(root=UI, day=25), Mock(), search, Mock())
    assert earlier.state.scope.cutoff == full.event.updated_at
    assert search_comments(earlier, "shared")["outcome"] == "empty"
    assert earlier.state.registry.compact() == {}


def test_conflicting_search_passages_do_not_replace_existing_evidence(split_comment):
    parts, _, _ = split_comment
    conflict = parts[0].model_copy(update={"retrieval_text": "conflicting text"})
    state = investigation(root=UI)
    tools = ToolDispatcher(state, Mock(), SearchService([parts[0], conflict]), Mock())
    assert search_comments(tools, "first")["aliases"] == ["E1"]
    assert search_comments(tools, "conflicting")["outcome"] == "error"
    assert state.registry.resolve("E1") == parts[0]
    assert state.registry.new_evidence() == {}


def test_split_search_overflow_is_atomic(split_comment):
    parts, _, search = split_comment
    state = investigation(root=UI, max_evidence_bytes=2000)
    tools = ToolDispatcher(state, Mock(), search, Mock())
    assert search_comments(tools, "first")["aliases"] == ["E1"]
    before = state.registry.serialize()
    result = search_comments(tools, "shared")
    assert result["outcome"] == "budget_exhausted" and result["reason"] == "evidence_bytes"
    assert state.registry.serialize() == before and state.registry.new_evidence() == {}
    assert state.registry.resolve("E1") == parts[0]
    assert search_comments(tools, "unrelated")["aliases"] == ["E2"]


def test_search_can_authorize_only_structured_checklist_links(services):
    state = investigation(9)
    hit, denied, allowed = run(
        services, state,
        ("search_evidence", {"query": "#248725", "source_types": ["checklist_item"], "limit": 1}),
        history(target("other-repo", 248725)), history(UI),
    )
    assert "microsoft/vscode#248725" in hit["evidence"]["E1"]["targets"]
    assert denied["outcome"] == "unauthorized"
    assert allowed["outcome"] == "success"


@pytest.mark.parametrize("name,args", [
    ("execute_sql", {"sql": "select 1"}),
    ("get_metrics", {"month": "2025-9"}),
    ("get_metrics", {"month": "2025-09", "compare_to": "2025-09"}),
    ("get_plan_context", {"month": "2025-10", "extra": True}),
    ("get_checklist_items", {"month": "2025-10", "blocked": "false"}),
    ("get_checklist_items", {"month": "2025-10", "offset": -1}),
    history(ENV, cutoff="2030-01-01"),
    history(ENV, limit=True),
    history(ENV, limit=26),
    history(ENV | {"number": "938"}),
    history(ENV | {"url": "https://example.com"}),
    ("search_evidence", {"query": "  "}),
    ("search_evidence", {"query": "a", "limit": 21}),
    ("search_evidence", {"query": "a", "source_types": ["invalid"]}),
])
def test_strict_validation_before_execution(name, args):
    unused = Mock()
    tools = ToolDispatcher(investigation(root=ENV), unused, unused, unused)
    result = asyncio.run(tools.dispatch(name, args))
    assert result["outcome"] == "invalid_arguments" and result["remaining_tool_calls"] == 3
    assert not unused.mock_calls


def test_unauthorized_requests_never_execute_and_are_bounded():
    unused = Mock()
    tools = ToolDispatcher(investigation(), unused, unused, unused)
    for request in [
        history(PET261), ("search_evidence", {"query": "closing", "source_types": ["comment"]}),
        ("search_evidence", {"query": "x", "target": ENV}),
        ("get_plan_context", {"month": "2025-09"}),
    ]:
        assert asyncio.run(tools.dispatch(*request))["outcome"] == "unauthorized"
    assert asyncio.run(tools.dispatch(*PYTHON))["outcome"] == "budget_exhausted"
    assert not unused.mock_calls


def test_previous_rejection_does_not_block_authorized_retry(services):
    denied, plan, allowed, duplicate = run(
        services, investigation(), history(ENV), PYTHON, history(ENV),
        (PYTHON[0], PYTHON[1] | {"heading": " python ", "limit": 10, "offset": 0}),
    )
    assert [r["outcome"] for r in (denied, plan, allowed, duplicate)] == [
        "unauthorized", "success", "success", "duplicate",
    ]


def test_sanitized_failures_and_repeated_invalid_attempts():
    pool = Mock()
    pool.connection.side_effect = RuntimeError("secret SELECT password FROM private")
    state = investigation(root=ENV)
    tools = ToolDispatcher(state, Mock(), Mock(), pool)
    for request, expected in [(history(ENV), "error"), (history(ENV), "duplicate"),
                              (("bad", {}), "invalid_arguments"), (("bad", {}), "invalid_arguments"),
                              (("bad", {}), "budget_exhausted")]:
        result = asyncio.run(tools.dispatch(*request))
        assert result["outcome"] == expected
        assert "secret" not in json.dumps(result)
    assert len(state.tool_calls) == 4
    view = _context(state)
    assert view["targets"][0]["history_queried"] is True
    assert view["tool_calls"][0]["outcome"] == "error"
    assert "coverage" not in view["tool_calls"][0]["details"]
    pool.connection.assert_called_once()


def test_no_connection_for_memory_tools_and_no_partial_discovery(services):
    pool = Mock()
    state = investigation(max_evidence_bytes=1)
    tools = ToolDispatcher(state, *services, pool)
    result = asyncio.run(tools.dispatch(*PYTHON))
    assert result["outcome"] == "budget_exhausted" and result["reason"] == "evidence_bytes"
    assert not state.discovered_targets and not state.registry.compact()
    assert result["remaining_tool_calls"] == 3
    for name, args in [("get_plan_context", {"month": "2025-10"}), ("search_evidence", {"query": "Python"})]:
        asyncio.run(tools.dispatch(name, args))
    pool.connection.assert_not_called()


def test_missing_coverage_and_deadline(services):
    state = investigation(12, root=target("vscode", 999999999))
    missing = run(
        services, state,
        ("get_metrics", {"month": "2025-12"}), ("get_plan_context", {"month": "2025-12"}),
        history(target("vscode", 999999999)),
    )
    assert all(r["outcome"] == "unavailable" for r in missing)
    assert _context(state)["targets"][0]["history_queried"] is True
    tools = ToolDispatcher(investigation(deadline_seconds=0), *services, Mock())
    assert asyncio.run(tools.dispatch(*PYTHON))["reason"] == "deadline"


def test_concurrent_attempts_share_one_allowance(services):
    async def execute():
        async with create_pool(Settings()) as pool:
            tools = ToolDispatcher(investigation(root=ENV, max_tool_calls=1), *services, pool)
            return await asyncio.gather(*(tools.dispatch(*history(ENV)) for _ in range(2)))

    results = asyncio.run(execute())
    assert [r["outcome"] for r in results] == ["success", "budget_exhausted"]
