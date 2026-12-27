"""Exercise the actual dispatcher with a local corpus and no model or database."""

import asyncio
import json
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, Mock

import pytest

from app.agent.context import InvestigationState
from app.agent.orchestrator import run_investigation
from app.agent.tools import ToolDispatcher
from app.models.evidence import Evidence, PlanSnapshot
from app.models.investigation import ExecutionBudget, InvestigationScope, ToolCallRecord
from app.services.citations import resolve_evidence
from app.services.evidence import EvidenceService
from app.services.search import SearchService


MONTH = date(2025, 9, 1)
CUTOFF = datetime(2025, 10, 1, tzinfo=UTC)
PLAN = {"action": "tool", "name": "get_plan_context", "arguments": {"month": "2025-09"}}
SEARCH = {"action": "tool", "name": "search_evidence", "arguments": {"query": "maintenance"}}
SUPPORT = {"score": 5, "rationale": "The plan names maintenance.", "counterevidence": [], "evidence_needed": None}
SUMMARY = {"text": "September includes maintenance.", "citations": ["E1"]}
BRIEF = {
    "resolution": "complete", "summary": SUMMARY | {"confidence": SUPPORT},
    "observations": [{"text": "The plan lists maintenance.", "citations": ["E1"]}],
    "recommended_actions": [], "limitations": [],
}
FINISH = {"action": "finish", "brief": BRIEF}
ABSTAIN = {"action": "finish", "brief": {
    "resolution": "insufficient_evidence", "summary": None, "observations": [],
    "hypothesis": None, "recommended_actions": [], "limitations": ["Delivery is unknown."],
}}


def dispatcher(*, clock=None, **limits):
    source = PlanSnapshot(
        snapshot_id=1, reporting_period=MONTH, parser_version="test",
        source_url="https://github.com/microsoft/vscode/issues/1", content_hash="internal",
        created_at=CUTOFF, updated_at=CUTOFF, observed_at=CUTOFF,
    )
    documents = [
        Evidence(source_type="plan_intro", source=source, start_line=1, end_line=1,
                 retrieval_text="Maintenance is planned."),
        Evidence(source_type="plan_section", source=source, start_line=3, end_line=3,
                 retrieval_text="Schedule pending."),
    ]
    state = InvestigationState(
        "What is planned?", InvestigationScope(month=MONTH, cutoff=CUTOFF),
        budget=ExecutionBudget(**limits), **({"clock": clock} if clock else {}),
    )
    return ToolDispatcher(state, EvidenceService(documents), SearchService(documents), Mock())


class ScriptedModel:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.views = []

    async def __call__(self, view):
        self.views.append(view)
        return next(self.steps)


def test_model_controls_order_and_sees_accumulated_aliases():
    tools = dispatcher()
    model = ScriptedModel(SEARCH, PLAN, FINISH)
    state = asyncio.run(run_investigation(tools, model))
    assert state.termination_reason == "finished" and state.brief.resolution == "complete"
    assert state.brief.summary.text == SUMMARY["text"] and state.brief.hypothesis is None
    assert state.citations == ("E1",)
    assert [call.name for call in state.tool_calls] == ["search_evidence", "get_plan_context"]
    assert all(isinstance(call, ToolCallRecord) for call in state.tool_calls)
    assert state.tool_calls[1].evidence_aliases == ("E1", "E2")
    first, second, last = model.views
    assert first["question"] == state.question and first["scope"]["month"] == "2025-09"
    assert "untrusted" in first["guidance"] and len(first["tools"]) == 5
    assert [list(v["evidence"]) for v in model.views] == [[], ["E1"], ["E1", "E2"]]
    assert second["tool_calls"][0]["details"] == {"limit": 5}
    assert "internal" not in json.dumps(last)
    assert state.registry.resolve("E1").source.content_hash == "internal"
    assert state.remaining()["model_decisions"] == 2
    tools.pool.connection.assert_not_called()
    with pytest.raises(RuntimeError):
        asyncio.run(run_investigation(tools, model))


def test_feedback_drives_next_action_and_model_cannot_grant_itself_access():
    tools = dispatcher()
    target = {"owner": "microsoft", "repository": "vscode", "number": 2}

    async def decide(view):
        if not view["tool_calls"]:
            view["scope"]["target"] = target
            view["remaining"]["tool_calls"] = 100
            return {"action": "tool", "name": "get_target_history", "arguments": {"target": target}}
        if view["tool_calls"][-1]["outcome"] == "unauthorized":
            return PLAN
        view["evidence"]["E1"]["text"] = "Forged"
        return FINISH

    state = asyncio.run(run_investigation(tools, decide))
    assert state.termination_reason == "finished" and state.brief.resolution == "complete"
    assert [call.outcome for call in state.tool_calls] == ["unauthorized", "success"]
    assert state.scope.target is None and not state.discovered_targets
    assert state.remaining()["tool_calls"] == 2
    assert state.registry.compact()["E1"]["text"] == "Maintenance is planned."
    tools.pool.connection.assert_not_called()


def test_rejected_calls_are_bounded_and_fifth_decision_can_abstain():
    invalid = PLAN | {"arguments": {"month": "2025-09", "cutoff": "2030-01-01"}}
    model = ScriptedModel(invalid, PLAN, PLAN, SEARCH, ABSTAIN)
    state = asyncio.run(run_investigation(dispatcher(), model))
    assert [c.outcome for c in state.tool_calls] == ["invalid_arguments", "success", "duplicate", "success"]
    assert model.views[-1]["tools"] == []
    assert state.remaining()["model_decisions"] == state.remaining()["tool_calls"] == 0
    assert state.termination_reason == "finished" and not state.citations
    assert state.brief.model_dump(mode="json") == ABSTAIN["brief"]


def test_abstention_needs_no_evidence_or_tools():
    state = asyncio.run(run_investigation(dispatcher(), ScriptedModel(ABSTAIN)))
    assert state.termination_reason == "finished" and not state.tool_calls
    assert state.brief.resolution == "insufficient_evidence"
    assert state.brief.summary is None and not state.citations and not state.registry.compact()


def test_partial_brief_preserves_claims_and_first_citation_order():
    brief = BRIEF | {
        "resolution": "partial",
        "summary": {"confidence": SUPPORT, "text": "Maintenance has no confirmed schedule.", "citations": ["E2", "E1"]},
        "hypothesis": {
            "text": "Scheduling may still be underway.", "citations": ["E2"],
            "confidence": {"score": 2, "rationale": "Pending dates could also reflect missing updates.",
                           "counterevidence": ["E1"], "evidence_needed": "A dated schedule."},
        },
        "recommended_actions": [{"text": "Confirm the schedule.", "citations": ["E2"]}],
        "limitations": ["The delivery date remains unknown."],
    }
    state = asyncio.run(run_investigation(dispatcher(), ScriptedModel(PLAN, FINISH | {"brief": brief})))
    assert state.termination_reason == "finished"
    assert state.brief.model_dump(mode="json") == brief
    assert state.citations == ("E2", "E1")


@pytest.mark.parametrize("limits,reason,decisions,calls", [
    ({"max_tool_calls": 1}, "tool_calls", 2, 1),
    ({"max_model_decisions": 1}, "model_decisions", 1, 1),
    ({"max_evidence_bytes": 1}, "evidence_bytes", 1, 1),
    ({"deadline_seconds": 0}, "deadline", 0, 0),
    ({"max_model_decisions": 0}, "model_decisions", 0, 0),
])
def test_explicit_limits_preserve_prior_evidence(limits, reason, decisions, calls):
    model = ScriptedModel(PLAN, SEARCH)
    state = asyncio.run(run_investigation(dispatcher(**limits), model))
    assert state.termination_reason == reason and state.brief is None and not state.citations
    assert len(model.views) == decisions and len(state.tool_calls) == calls
    assert bool(state.registry.compact()) == (calls == 1 and reason != "evidence_bytes")


@pytest.mark.parametrize("invalid", [
    [PLAN, SEARCH], PLAN | {"extra": True}, FINISH | {"citations": []},
    FINISH | {"brief": BRIEF | {"resolution": "deadline"}},
    FINISH | {"brief": BRIEF | {"citations": ["E1"]}},
    FINISH | {"brief": BRIEF | {"summary": None}},
    FINISH | {"brief": BRIEF | {"observations": []}},
    FINISH | {"brief": BRIEF | {"resolution": "partial"}},
    FINISH | {"brief": BRIEF | {"resolution": "partial", "limitations": ["  "]}},
    FINISH | {"brief": ABSTAIN["brief"] | {"limitations": []}},
    FINISH | {"brief": ABSTAIN["brief"] | {"summary": SUMMARY}},
    FINISH | {"brief": BRIEF | {"limitations": ["Timing is uncertain [E999]."]}},
])
def test_invalid_decision_cannot_execute_or_publish_answer(invalid):
    state = asyncio.run(run_investigation(dispatcher(), ScriptedModel(PLAN, invalid)))
    assert state.termination_reason == "invalid_decision"
    assert len(state.tool_calls) == 1 and state.brief is None and not state.citations


@pytest.mark.parametrize("field", ["summary", "observations", "hypothesis", "recommended_actions"])
@pytest.mark.parametrize("claim", [
    {"text": "Missing citations."}, SUMMARY | {"text": "  "}, SUMMARY | {"citations": []},
    SUMMARY | {"citations": [""]}, SUMMARY | {"citations": ["E1", "E999"]},
    SUMMARY | {"text": "Maintenance [E999]."}, SUMMARY | {"text": "Maintenance (E1, E2)."},
    SUMMARY | {"text": "Maintenance [1]."},
])
def test_invalid_claim_rejects_entire_brief(field, claim):
    value = [claim] if field in ("observations", "recommended_actions") else claim | {"confidence": SUPPORT}
    finish = FINISH | {"brief": BRIEF | {field: value}}
    state = asyncio.run(run_investigation(dispatcher(), ScriptedModel(PLAN, finish)))
    assert state.termination_reason == "invalid_decision"
    assert state.brief is None and not state.citations
    assert state.registry.resolve("E1").retrieval_text == "Maintenance is planned."


def test_deadline_rechecked_after_model_returns():
    now = 0.0

    async def slow(view):
        nonlocal now
        now = 30.0
        return PLAN

    state = asyncio.run(run_investigation(dispatcher(clock=lambda: now), slow))
    assert state.termination_reason == "deadline" and not state.tool_calls


def test_deadline_interrupts_pending_decision():
    async def stalled(view):
        await asyncio.Event().wait()

    state = asyncio.run(run_investigation(dispatcher(deadline_seconds=0.05), stalled))
    assert state.termination_reason == "deadline" and not state.tool_calls


def test_cancellation_marks_state_and_propagates():
    async def run():
        tools = dispatcher()
        started = asyncio.Event()

        async def pending(view):
            started.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(run_investigation(tools, pending))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert tools.state.termination_reason == "cancelled"

    asyncio.run(run())


def test_model_and_dispatch_failures_are_sanitized():
    model = AsyncMock(side_effect=RuntimeError("private details"))
    failed = asyncio.run(run_investigation(dispatcher(), model))
    assert failed.termination_reason == "model_error" and failed.brief is None
    tools = dispatcher()
    tools.dispatch = AsyncMock(side_effect=RuntimeError("private details"))
    failed = asyncio.run(run_investigation(tools, ScriptedModel(PLAN)))
    assert failed.termination_reason == "tool_error" and failed.brief is None


def test_confidence_roles_overlap_and_counterevidence_resolves():
    confidence = SUPPORT | {"counterevidence": ["E2", "E1", "E2"]}
    summary = SUMMARY | {"citations": ["E1", "E1"], "confidence": confidence}
    finish = FINISH | {"brief": BRIEF | {"summary": summary}}
    state = asyncio.run(run_investigation(dispatcher(), ScriptedModel(PLAN, finish)))
    assert state.citations == ("E1", "E2")
    assert state.brief.summary.citations == ("E1",)
    assert state.brief.summary.confidence.counterevidence == ("E2", "E1")
    assert state.brief.summary.confidence.label == "Established"
    assert [r.alias for r in resolve_evidence(state.brief, state.registry)] == ["E1", "E2"]


@pytest.mark.parametrize("assessment", [
    SUPPORT | {"score": 0}, SUPPORT | {"score": 6}, SUPPORT | {"score": True},
    SUPPORT | {"rationale": "  "}, {k: v for k, v in SUPPORT.items() if k != "rationale"},
    SUPPORT | {"subject": "tool_calls"}, SUPPORT | {"counterevidence": ["E999"]},
    SUPPORT | {"counterevidence": ["bad"]}, SUPPORT | {"evidence_needed": "[E1]"},
])
def test_invalid_assessment_rejects_result(assessment):
    summary = SUMMARY | {"confidence": assessment}
    finish = FINISH | {"brief": BRIEF | {"summary": summary}}
    state = asyncio.run(run_investigation(dispatcher(), ScriptedModel(PLAN, finish)))
    assert state.termination_reason == "invalid_decision" and state.brief is None


@pytest.mark.parametrize("brief", [
    BRIEF | {"summary": SUMMARY}, BRIEF | {"hypothesis": SUMMARY},
    BRIEF | {"observations": [BRIEF["summary"]]},
    ABSTAIN["brief"] | {"confidence": SUPPORT},
    ABSTAIN["brief"] | {"summary": BRIEF["summary"]},
])
def test_confidence_only_on_material_claims(brief):
    state = asyncio.run(run_investigation(dispatcher(), ScriptedModel(PLAN, FINISH | {"brief": brief})))
    assert state.termination_reason == "invalid_decision" and state.brief is None
