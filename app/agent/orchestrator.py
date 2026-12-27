"""A model chooses one action per decision. Only the dispatcher executes tools."""

import asyncio
from collections.abc import Awaitable, Callable
from importlib.resources import files
from typing import Annotated, Literal

from pydantic import Field, JsonValue, TypeAdapter, ValidationError

from app.agent.context import BudgetExceeded, InvestigationState
from app.agent.tools import Arguments, Text, ToolDispatcher, tool_definitions
from app.models.investigation import FinishReason, TerminationReason


class ToolRequest(Arguments):
    action: Literal["tool"]
    name: Text
    arguments: dict[str, JsonValue]


class Finish(Arguments):
    action: Literal["finish"]
    reason: FinishReason
    answer: Text
    citations: list[str] = Field(default_factory=list)


_DECISION = TypeAdapter(Annotated[ToolRequest | Finish, Field(discriminator="action")])
_GUIDANCE = files("app.agent").joinpath("domain.md").read_text(encoding="utf-8")
Model = Callable[[dict], Awaitable[object]]


def _context(state: InvestigationState) -> dict:
    """Give the model a detached view, including coverage but only one copy of each alias."""
    remaining = state.remaining()
    scope = state.scope.model_dump(mode="json")
    for key in ("month", "compare_to"):
        if scope[key]:
            scope[key] = scope[key][:7]
    targets = sorted(state.discovered_targets, key=lambda t: (t.owner, t.repository, t.number))
    calls = state.tool_calls
    # Only dispatched history attempts count, regardless of page, outcome or coverage.
    queried = [
        call.arguments.get("target") for call in calls
        if call.name == "get_target_history"
        and call.outcome not in ("invalid_arguments", "unauthorized", "duplicate")
    ]
    context = {
        "question": state.question,
        "guidance": _GUIDANCE,
        "scope": scope,
        "remaining": remaining,
        "targets": [
            {
                "target": t.model_dump(),
                "history_authorized": True,  # Only discovered targets pass dispatcher authorization.
                "history_queried": t.model_dump() in queried,
                "remaining_expansion_hops": state.remaining(t)["graph_hops"],
            }
            for t in targets
        ],
        "tools": tool_definitions() if remaining["tool_calls"] and remaining["evidence_bytes"] else [],
        "tool_calls": [call.model_dump(mode="json") for call in calls],
        "evidence": state.registry.compact(),
    }
    if targets:
        context["target_semantics"] = (
            "Zero remaining_expansion_hops still permits authorized direct history, "
            "but no neighbor expansion. history_queried means attempted. "
            "See tool_calls for outcomes and coverage."
        )
    return context


async def _loop(dispatcher: ToolDispatcher, model: Model) -> TerminationReason:
    state = dispatcher.state
    while True:
        state.use_decision()
        context = _context(state)
        try:
            raw = await model(context)
        except Exception:
            return "model_error"
        remaining = state.remaining()
        if not remaining["seconds"]:
            return "deadline"
        try:
            decision = _DECISION.validate_python(raw)
        except ValidationError:
            return "invalid_decision"

        if isinstance(decision, Finish):
            if decision.reason == "complete" and not decision.citations:
                return "invalid_decision"
            citations = tuple(dict.fromkeys(decision.citations))
            try:
                for alias in citations:
                    state.registry.resolve(alias)
            except KeyError:
                return "invalid_decision"
            state.answer = decision.answer
            state.citations = citations
            return decision.reason

        # The final decision can still answer after the last allowed tool call.
        if not remaining["tool_calls"]:
            return "tool_calls"
        if not remaining["evidence_bytes"]:
            return "evidence_bytes"
        try:
            result = await dispatcher.dispatch(decision.name, decision.arguments)
        except Exception:
            return "tool_error"
        if result["outcome"] == "budget_exhausted":
            return result["reason"]


async def run_investigation(dispatcher: ToolDispatcher, model: Model) -> InvestigationState:
    """Run once with an async callback returning a ToolRequest or Finish as JSON data.

    A complete answer requires registered citations. An abstention may omit them.
    The returned state retains the original sources, including on budget exhaustion.
    """
    state = dispatcher.state
    state.begin()
    try:
        async with asyncio.timeout(state.remaining()["seconds"]):
            state.termination_reason = await _loop(dispatcher, model)
    except BudgetExceeded as exc:
        state.termination_reason = exc.args[0]
    except TimeoutError:
        state.termination_reason = "deadline"
    except asyncio.CancelledError:
        state.termination_reason = "cancelled"
        raise
    return state
