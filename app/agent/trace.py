"""Request-local public observations. Never included in the decision context."""

from typing import TYPE_CHECKING, Literal, TypedDict, get_args

from pydantic import BaseModel, Field

from app.models.evidence import SourceType, WorkItemIdentity
from app.models.execution import TargetStatus
from app.models.insights import Alias
from app.models.investigation import ExecutionBudget, Outcome, TerminationReason, ToolCallRecord

if TYPE_CHECKING:
    from app.agent.context import InvestigationState


ToolName = Literal["get_metrics", "get_plan_context", "get_checklist_items", "get_target_history", "search_evidence"]


class PublicFilters(TypedDict, total=False):
    month: str
    compare_to: str
    checked: bool
    blocked: bool
    deferred: bool
    limit: int
    offset: int
    source_types: list[SourceType]
    target: WorkItemIdentity
    heading_supplied: bool
    query_supplied: bool


class Discovery(BaseModel):
    target: WorkItemIdentity
    depth: int


class Coverage(BaseModel):
    status: TargetStatus | Literal["missing_plan", "missing_extraction"]
    timeline: Literal["unknown", "partial", "complete"] | None = None
    graph_depth_limit: bool = False


class DecisionTrace(BaseModel):
    index: int
    action: Literal["tool", "finish", "abstain", "model_error", "invalid_decision", "interrupted"] = "interrupted"
    tool: ToolName | None = None
    dispatched: bool = False
    arguments: PublicFilters | None = None
    outcome: Outcome | None = None
    coverage: Coverage | None = None
    target_depth: int | None = None
    new_targets: list[Discovery] = Field(default_factory=list)
    returned_aliases: tuple[Alias, ...] = ()
    new_aliases: tuple[Alias, ...] = ()
    reused_aliases: tuple[Alias, ...] = ()
    evidence_bytes: int
    remaining_tool_calls: int
    remaining_model_decisions: int
    model_latency_ms: float | None = None
    tool_latency_ms: float | None = None
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None

    def observe_call(self, call: ToolCallRecord, aliases: frozenset[str],
                     depths: dict[WorkItemIdentity, int]) -> None:
        self.returned_aliases = call.evidence_aliases
        self.new_aliases = tuple(a for a in call.evidence_aliases if a not in aliases)
        self.reused_aliases = tuple(a for a in call.evidence_aliases if a in aliases)
        # Only normalized dispatcher fields. Never echo raw queries, headings or guessed targets.
        args = call.arguments
        allowed = ("month", "compare_to", "checked", "blocked", "deferred", "limit", "source_types")
        filters = {k: args[k] for k in allowed if k in args}
        if "offset" in args and args["offset"] < 2**53:
            filters["offset"] = args["offset"]
        for key in ("query", "heading"):
            if key in args:
                filters[key + "_supplied"] = True
        if "target" in args:
            target = WorkItemIdentity.model_validate(args["target"])
            if target in depths:
                filters["target"] = target
                self.target_depth = depths[target]
        self.arguments = filters
        coverage = call.details.get("coverage")
        if isinstance(coverage, str):
            self.coverage = Coverage(status=coverage)
        elif coverage:
            self.coverage = Coverage.model_validate(coverage)


class InvestigationTrace(BaseModel):
    budget: ExecutionBudget
    steps: list[DecisionTrace] = Field(default_factory=list)
    max_depth: int | None = None
    termination_reason: TerminationReason | None = None
    resolution: Literal["complete", "partial", "insufficient_evidence"] | None = None
    cited_aliases: tuple[Alias, ...] = ()

    def start(self, state: "InvestigationState") -> DecisionTrace:
        remaining = state.remaining()
        step = DecisionTrace(index=len(self.steps) + 1, evidence_bytes=state.registry.bytes_used,
                             remaining_tool_calls=remaining["tool_calls"],
                             remaining_model_decisions=remaining["model_decisions"])
        self.steps.append(step)
        return step

    def after_dispatch(self, state: "InvestigationState", step: DecisionTrace,
                       aliases: frozenset[str], depths: dict[WorkItemIdentity, int]) -> None:
        remaining = state.remaining()["tool_calls"]
        if remaining < step.remaining_tool_calls:
            step.observe_call(state.tool_calls[-1], aliases, depths)
        step.remaining_tool_calls = remaining
        step.evidence_bytes = state.registry.bytes_used
        for target, depth in state.target_depths.items():
            if target not in depths:
                step.new_targets.append(Discovery(target=target, depth=depth))
                self.max_depth = max(self.max_depth or 0, depth)

    def select_tool(self, name: str) -> None:
        step = self.steps[-1]
        step.action = "tool"
        if name in get_args(ToolName):
            step.tool = name
