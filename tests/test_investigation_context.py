import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from importlib.resources import files

import pytest
from pydantic import ValidationError

from app.agent.context import BudgetExceeded, InvestigationState
from app.config import Settings
from app.db import create_pool
from app.models.evidence import WorkItemIdentity
from app.models.investigation import InvestigationBudget, InvestigationScope, OwnedEvent
from app.retrieval.corpus import load_corpus
from app.retrieval.segmentation import segment_comment
from app.services.analytics import compare_periods, get_recurring_targets
from app.services.evidence import EvidenceService
from app.services.relationships import get_related_targets, get_target_history


MONTH = date(2025, 9, 1)
CUTOFF = datetime(2025, 11, 12, tzinfo=UTC)
UI = WorkItemIdentity(owner="microsoft", repository="vscode", number=248725)
NEXT = WorkItemIdentity(owner="microsoft", repository="vscode", number=270210)


def state(**limits):
    scope = InvestigationScope(month=MONTH, cutoff=CUTOFF, target=UI)
    return InvestigationState("What was recorded?", scope, budget=InvestigationBudget(**limits))


@pytest.fixture(scope="module")
def data():
    async def read():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            corpus = await load_corpus(conn)
            plans = EvidenceService(corpus)
            comparison = await compare_periods(conn, date(2025, 8, 1), MONTH)
            recurrence = await get_recurring_targets(conn, MONTH)
            timeline = await get_target_history(conn, UI, CUTOFF, limit=25)
            forward = await get_related_targets(conn, UI, CUTOFF)
            reverse = await get_related_targets(conn, NEXT, CUTOFF)
        edge = next(n for n in forward.neighbors if n.target == NEXT).relationships[0]
        comment = next(e for e in timeline.events if e.event_key == "commented:3517618748")
        return {
            "metric": comparison.current, "comparison": comparison, "recurrence": recurrence,
            "intro": plans.get_plan_context(MONTH)[0],
            "item": plans.get_checklist_items(MONTH, target=UI).items[0],
            "repeated": [d for d in corpus if d.retrieval_text == "Plan Items > Website\n- None"],
            "edge": edge,
            "reverse": next(n for n in reverse.neighbors if n.target == UI).relationships[0],
            "history": OwnedEvent(owning_target=UI, event=next(
                e for e in timeline.events if e.event_key == edge.event_key
            )),
            "comment": OwnedEvent(owning_target=UI, event=comment),
            "passage": next(d for d in corpus if getattr(d.source, "event_key", None) == comment.event_key),
        }

    return asyncio.run(read())


def test_scope_normalization_and_immutability():
    scope = InvestigationScope(
        month=date(2025, 9, 23), compare_to=date(2025, 8, 31),
        cutoff=datetime.fromisoformat("2025-11-11T19:00:00-05:00"), target=UI,
    )
    assert scope.month == MONTH and scope.compare_to == date(2025, 8, 1)
    assert scope.cutoff == CUTOFF and scope.cutoff.tzinfo is UTC
    with pytest.raises(ValidationError):
        scope.month = date(2026, 1, 1)
    with pytest.raises(ValidationError):
        scope.target.number = 1
    with pytest.raises(AttributeError):
        state().scope = scope
    for comparison in (date(2025, 9, 15), date(2025, 10, 1)):
        with pytest.raises(ValidationError):
            InvestigationScope(month=MONTH, compare_to=comparison, cutoff=CUTOFF)
    with pytest.raises(ValidationError):
        InvestigationScope(month=MONTH, cutoff=datetime(2025, 10, 1))


def test_aliases_and_incremental_context(data):
    registry = state().registry
    assert registry.register(data["metric"]) == "E1"
    assert list(registry.new_evidence()) == ["E1"]
    assert registry.register_many([data["intro"], data["metric"], data["item"]]) == ("E2", "E1", "E3")
    assert list(registry.new_evidence()) == ["E2", "E3"]
    assert registry.new_evidence() == {}
    assert registry.resolve("E2") == data["intro"]
    assert registry.resolve("E3").source.content_hash == data["item"].source.content_hash
    with pytest.raises(KeyError):
        registry.resolve("E4")
    for field in ("snapshot_id", "event_key", "content_hash", "evidence_id", "parser_version"):
        assert field not in registry.serialize().decode()


def test_distinct_periods_and_revisions(data):
    registry = state().registry
    first, second = data["repeated"]
    assert first.source.reporting_period != second.source.reporting_period
    assert registry.register_many([first, second]) == ("E1", "E2")
    doc = data["passage"]
    older = doc.source.model_copy(update={"updated_at": doc.source.updated_at - timedelta(hours=1),
                                          "created_at": doc.source.created_at - timedelta(hours=1)})
    assert registry.register_many([doc, doc.model_copy(update={"source": older})]) == ("E3", "E4")


@pytest.mark.parametrize("first", ["edge", "reverse", "history"])
def test_one_event_across_tools_and_directions(data, first):
    registry = state().registry
    assert registry.register(data[first]) == "E1"
    size = registry.bytes_used
    registry.new_evidence()
    for key in ("edge", "reverse", "history"):
        assert registry.register(data[key]) == "E1"
    assert registry.bytes_used == size and registry.new_evidence() == {}
    assert registry.resolve("E1") == data[first]
    other = data["history"].model_copy(update={"owning_target": UI.model_copy(update={"repository": "other"})})
    assert registry.register(other) == "E2"


@pytest.mark.parametrize("order", [("passage", "comment"), ("comment", "passage")])
def test_comment_identity_and_cutoff(data, order):
    registry = state().registry
    assert registry.register_many(data[k] for k in order) == ("E1", "E1")
    assert registry.resolve("E1") == data["comment"]
    assert list(registry.new_evidence()) == ["E1"]
    assert "commented:3517618748" not in registry.serialize().decode()
    cutoff = data["comment"].event.updated_at
    earlier = InvestigationState("Earlier", InvestigationScope(month=MONTH, cutoff=cutoff))
    for key in order:
        with pytest.raises(ValueError, match="Ineligible"):
            earlier.registry.register(data[key])
    assert earlier.registry.compact() == {}


@pytest.mark.parametrize("first", ["passage", "comment"])
def test_comment_upgrades_after_emission_without_downgrades(data, first):
    registry = state().registry
    assert registry.register(data[first]) == "E1"
    assert registry.new_evidence() == registry.compact()
    assert registry.register(data[first]) == "E1"
    assert registry.new_evidence() == {}
    assert registry.register(data["comment"]) == "E1"
    assert registry.new_evidence() == (registry.compact() if first == "passage" else {})
    assert registry.compact()["E1"]["text"] == data["comment"].event.body
    assert registry.bytes_used == len(registry.serialize())
    before = registry.serialize()
    assert registry.register_many([data["passage"], data["comment"]]) == ("E1", "E1")
    assert registry.resolve("E1") == data["comment"]
    assert registry.serialize() == before and registry.new_evidence() == {}


def test_split_comment_upgrade_and_atomic_overflow(data):
    # Synthetic long revision of the fixture comment, shared by both representations.
    body = "abc 🌍 " * 600
    full = OwnedEvent(owning_target=UI, event=data["comment"].event.model_copy(update={"body": body}))
    parts = list(segment_comment(data["passage"].source, body))
    registry = state().registry
    with pytest.raises(ValueError, match="full history event"):
        registry.register_many(parts)
    assert registry.compact() == {}
    assert registry.register_many([*parts, full]) == ("E1",) * (len(parts) + 1)
    assert registry.new_evidence()["E1"]["text"] == body

    limited = state(max_evidence_bytes=registry.bytes_used - 1).registry
    assert limited.register(parts[0]) == "E1"
    limited.new_evidence()
    before = limited.serialize()
    with pytest.raises(BudgetExceeded, match="evidence_bytes"):
        limited.register(full)
    assert limited.serialize() == before and limited.bytes_used == len(before)
    assert limited.resolve("E1") == parts[0] and limited.new_evidence() == {}
    assert limited.register(data["metric"]) == "E2"
    with pytest.raises(BudgetExceeded, match="evidence_bytes"):
        limited.register_many([data["item"], full])
    assert list(limited.new_evidence()) == ["E2"]
    assert limited.register(data["intro"]) == "E3"


def test_only_complete_matching_revisions_can_upgrade_passages(data):
    registry = state().registry
    registry.register(data["passage"])
    registry.new_evidence()

    def revised(**changes):
        return OwnedEvent(owning_target=UI, event=data["comment"].event.model_copy(update=changes))

    with pytest.raises(ValueError, match="body"):
        registry.register(revised(body=None))
    with pytest.raises(ValueError, match="Ineligible"):
        registry.register(revised(updated_at=CUTOFF))
    assert registry.register(revised(updated_at=CUTOFF - timedelta(seconds=1))) == "E2"
    assert registry.resolve("E1") == data["passage"]
    assert list(registry.new_evidence()) == ["E2"]


def test_numerical_context_preserves_counts_rates_and_sources(data):
    registry = state().registry
    registry.register_many([data["metric"], data["comparison"], data["recurrence"]])
    monthly, comparison, recurrence = registry.compact().values()
    assert monthly["overall_completion_rate"] == monthly["checked_rows"] / monthly["total_rows"]
    assert monthly["non_deferred_completion_rate"] == 15 / 37
    assert comparison["current"] == monthly
    assert comparison["baseline"]["total_rows"] == 106
    assert comparison["total_rows_delta"] == -50
    assert recurrence["recurring_target_count"] == 46
    assert recurrence["current_target_count"] == 51
    assert recurrence["recurrence_rate"] == 46 / 51
    assert registry.resolve("E3").current_sources == data["recurrence"].current_sources
    assert "content_hash" not in registry.serialize().decode()


def test_exact_utf8_limit_and_atomic_overflow(data):
    doc = data["intro"].model_copy(update={"retrieval_text": "résumé 🌍"})
    probe = state().registry
    probe.register(doc)
    assert probe.bytes_used == len(probe.serialize()) > len(probe.serialize().decode())
    exact = state(max_evidence_bytes=probe.bytes_used)
    assert exact.registry.register(doc) == exact.registry.register(doc) == "E1"
    assert exact.remaining()["evidence_bytes"] == 0
    with pytest.raises(BudgetExceeded, match="evidence_bytes"):
        exact.registry.register(data["metric"])
    assert list(exact.registry.new_evidence()) == ["E1"]
    fresh = state(max_evidence_bytes=probe.bytes_used)
    with pytest.raises(BudgetExceeded, match="evidence_bytes"):
        fresh.record_tool("read", {}, "success", [doc, data["metric"]])
    assert fresh.registry.new_evidence() == {} and not fresh.tool_calls
    assert fresh.registry.register(doc) == "E1"
    assert json.loads(fresh.registry.serialize()) == fresh.registry.compact()


def test_duplicate_requests_and_history(data):
    investigation = state()
    args = {"month": MONTH, "target": UI, "types": {"comment", "work_item"}, "cutoff": CUTOFF}
    call = investigation.record_tool("lookup", args, "success", [data["comment"], data["passage"]])
    assert call.evidence_aliases == ("E1",)
    equivalent = {
        "cutoff": datetime.fromisoformat("2025-11-11T19:00:00-05:00"),
        "types": ["comment", "work_item"], "target": UI.model_dump(), "month": date(2025, 9, 30),
    }
    assert investigation.has_called("lookup", equivalent)
    with pytest.raises(ValueError, match="Duplicate"):
        investigation.record_tool("lookup", equivalent, "empty")
    assert not investigation.has_called("lookup", args | {"offset": 1})
    assert investigation.remaining()["tool_calls"] == 3
    assert investigation.tool_calls == (call,)


def test_default_limits_and_independent_state(data):
    one, two = state(), state()
    for i in range(4):
        one.record_tool("page", {"offset": i}, "empty")
    with pytest.raises(BudgetExceeded, match="tool_calls"):
        one.record_tool("another", {}, "error")
    for _ in range(5):
        one.use_decision()
    with pytest.raises(BudgetExceeded, match="model_decisions"):
        one.use_decision()
    one.discover(NEXT, via=UI)
    one.registry.register(data["metric"])
    assert two.remaining()["tool_calls"] == 4 and two.remaining()["model_decisions"] == 5
    assert two.remaining()["evidence_bytes"] == 65536
    assert two.registry.compact() == {} and two.discovered_targets == {UI}
    assert two.termination_reason is None and not two.tool_calls


def test_custom_limits_and_termination(data):
    investigation = state(max_tool_calls=0, max_model_decisions=1, max_graph_depth=0)
    investigation.use_decision()
    with pytest.raises(BudgetExceeded, match="model_decisions"):
        investigation.use_decision()
    with pytest.raises(BudgetExceeded, match="tool_calls"):
        investigation.record_tool("page", {}, "empty")
    with pytest.raises(BudgetExceeded, match="graph_hops"):
        investigation.discover(NEXT, via=UI)
    investigation.termination_reason = "complete"
    with pytest.raises(RuntimeError, match="terminated"):
        investigation.registry.register(data["metric"])
    assert not investigation.registry.compact()
    with pytest.raises(ValidationError):
        InvestigationBudget(deadline_seconds=-1)


def test_graph_requires_parent_and_only_shorter_paths_restore_hops():
    investigation = state()
    end = UI.model_copy(update={"number": 99})
    beyond = UI.model_copy(update={"number": 100})
    investigation.discover(NEXT, via=UI)
    investigation.discover(UI, via=NEXT)  # Cycle back to the scoped root.
    investigation.discover(end, via=NEXT)
    with pytest.raises(TypeError, match="via"):
        investigation.discover(end)
    with pytest.raises(ValueError, match="origin"):
        investigation.discover(end, via=beyond)
    assert investigation.remaining(UI)["graph_hops"] == 2
    assert investigation.remaining(end)["graph_hops"] == 0
    with pytest.raises(BudgetExceeded, match="graph_hops"):
        investigation.discover(beyond, via=end)
    assert beyond not in investigation.discovered_targets
    investigation.discover(end, via=UI)
    investigation.discover(end, via=NEXT)  # A longer route cannot replace the shorter one.
    assert investigation.remaining(end)["graph_hops"] == 1
    investigation.discover(beyond, via=end)
    assert investigation.remaining(beyond)["graph_hops"] == 0


def test_explicit_plan_roots_require_eligible_links(data):
    scope = InvestigationScope(month=MONTH, cutoff=CUTOFF, target=NEXT)
    investigation = InvestigationState("Trace", scope)
    investigation.discover(UI, via=NEXT)
    edge, item = investigation.registry.register_many([data["edge"], data["item"]])
    with pytest.raises(ValueError, match="planning link"):
        investigation.authorize_plan_root(UI, alias=edge)
    with pytest.raises(ValueError, match="planning link"):
        investigation.authorize_plan_root(NEXT, alias=item)
    assert investigation.remaining(UI)["graph_hops"] == 1
    investigation.authorize_plan_root(UI, alias=item)
    assert investigation.remaining(UI)["graph_hops"] == 2

    other = InvestigationState("Trace", InvestigationScope(month=date(2025, 10, 1), cutoff=CUTOFF))
    with pytest.raises(ValueError, match="planning link"):
        other.authorize_plan_root(UI, alias=other.registry.register(data["item"]))
    assert not other.discovered_targets

    comparison = InvestigationState("Trace", other.scope.model_copy(update={"compare_to": MONTH}))
    foreign = data["item"].source.model_copy(update={"source_url": "https://github.com/other/repo/issues/1"})
    alias = comparison.registry.register(data["item"].model_copy(update={"source": foreign}))
    with pytest.raises(ValueError, match="planning link"):
        comparison.authorize_plan_root(UI, alias=alias)
    comparison.authorize_plan_root(UI, alias=comparison.registry.register(data["item"]))
    assert comparison.discovered_targets == {UI}


def test_path_depth_and_deadline(data):
    now = 100.0
    scope = InvestigationScope(month=MONTH, cutoff=CUTOFF, target=UI)
    investigation = InvestigationState("Trace", scope, clock=lambda: now)
    end = UI.model_copy(update={"number": 99})
    investigation.discover(NEXT, via=UI)
    investigation.discover(end, via=NEXT)
    assert investigation.remaining(end)["graph_hops"] == 0
    assert investigation.remaining(UI)["graph_hops"] == 2
    with pytest.raises(BudgetExceeded, match="graph_hops"):
        investigation.discover(UI, via=end)
    now += 30
    assert investigation.remaining()["seconds"] == 0
    with pytest.raises(BudgetExceeded, match="deadline"):
        investigation.use_decision()
    with pytest.raises(BudgetExceeded, match="deadline"):
        investigation.record_tool("lookup", {}, "empty")
    with pytest.raises(BudgetExceeded, match="deadline"):
        investigation.registry.register(data["metric"])
    assert not investigation.registry.compact()
    assert not investigation.tool_calls


def test_domain_is_available_in_container():
    guidance = files("app.agent").joinpath("domain.md").read_text()
    assert "Recurrence" in guidance and "cutoff" in guidance
