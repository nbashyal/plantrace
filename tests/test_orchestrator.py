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
from app.services.evidence import EvidenceService
from app.services.search import SearchService


MONTH = date(2025, 9, 1)
CUTOFF = datetime(2025, 10, 1, tzinfo=UTC)
PLAN = {"action": "tool", "name": "get_plan_context", "arguments": {"month": "2025-09"}}
SEARCH = {"action": "tool", "name": "search_evidence", "arguments": {"query": "maintenance"}}
FINISH = {"action": "finish", "reason": "complete", "answer": "Maintenance was planned.", "citations": ["E1"]}
ABSTAIN = {"action": "finish", "reason": "insufficient_evidence", "answer": "Delivery is unknown."}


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
    assert state.termination_reason == "complete" and state.answer == FINISH["answer"]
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
    assert state.termination_reason == "complete"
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
    assert state.termination_reason == "insufficient_evidence"
    assert state.answer == ABSTAIN["answer"] and not state.citations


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
    assert state.termination_reason == reason and state.answer is None
    assert len(model.views) == decisions and len(state.tool_calls) == calls
    assert bool(state.registry.compact()) == (calls == 1 and reason != "evidence_bytes")


@pytest.mark.parametrize("invalid", [
    [PLAN, SEARCH], PLAN | {"extra": True}, FINISH | {"citations": []},
    FINISH | {"citations": ["E999"]}, FINISH | {"reason": "deadline"},
])
def test_invalid_decision_cannot_execute_or_publish_answer(invalid):
    state = asyncio.run(run_investigation(dispatcher(), ScriptedModel(PLAN, invalid)))
    assert state.termination_reason == "invalid_decision"
    assert len(state.tool_calls) == 1 and state.answer is None and not state.citations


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
    assert failed.termination_reason == "model_error" and failed.answer is None
    tools = dispatcher()
    tools.dispatch = AsyncMock(side_effect=RuntimeError("private details"))
    failed = asyncio.run(run_investigation(tools, ScriptedModel(PLAN)))
    assert failed.termination_reason == "tool_error" and failed.answer is None
