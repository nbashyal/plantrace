"""Read-only contracts and dispatch for a single bounded investigation."""

import asyncio
from datetime import date
from typing import Annotated

from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.agent.context import BudgetExceeded, InvestigationState
from app.models.evidence import Evidence, SourceType, WorkItemIdentity
from app.models.investigation import Outcome, OwnedEvent
from app.services import analytics, relationships
from app.services.evidence import EvidenceService
from app.services.search import SearchService

Month = Annotated[str, Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
PlanMonth = Annotated[Month, Field(description="Reporting or comparison month (YYYY-MM).")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
_PLAN = {"plan_intro", "plan_section", "checklist_item"}
_EXECUTION = {"work_item", "comment"}


class Arguments(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Target(Arguments):
    owner: str = Field(pattern=r"^[a-zA-Z0-9-]+$", description="Exact owner.")
    repository: str = Field(pattern=r"^[a-zA-Z0-9_.-]+$", description="Exact repository name.")
    number: int = Field(gt=0, description="Issue or PR number.")


class Metrics(Arguments):
    """Summarize retrospective checklist counts, rates and target recurrence from the prior calendar month.
    No target identities. Check marks do not establish delivery."""

    month: PlanMonth
    compare_to: Month | None = Field(
        default=None, description="Earlier scope.compare_to for signed changes, or null to omit comparison."
    )


class PlanContext(Arguments):
    """Read the retrospective plan introduction and sections in source order, including empty sections.
    Excludes checklist rows and grants no target access."""

    month: PlanMonth


class Page(Arguments):
    limit: int = Field(default=10, ge=1, le=25, description="Maximum items per page.")
    offset: int = Field(default=0, ge=0, description="Number of matches to skip.")


class Checklist(Page):
    """Find retrospective checklist rows in source order. All filters combine with AND.
    Returned rows authorize their explicit target links, excluding parent text."""

    month: PlanMonth
    checked: bool | None = Field(default=None, description="True checked, false unchecked, null either.")
    deferred: bool | None = Field(default=None, description="True deferred, false non-deferred, null either.")
    blocked: bool | None = Field(default=None, description="True marked blocked, false unmarked, null either.")
    heading: Text | None = Field(
        default=None, description="Exact case-insensitive match to any heading component, or null for all."
    )
    target: Target | None = Field(
        default=None, description="Authorized identity from targets, or null for linked and unlinked rows."
    )


class History(Page):
    """Read events and comments for an authorized identity from targets, newest first, strictly
    before cutoff. With graph hops left, discover and authorize immediate neighbors.
    Both pages share limit and offset. Coverage may be partial."""

    target: Target


class Search(Arguments):
    """Rank passages by BM25. Results are not exhaustive. Checklist hits authorize explicit links.
    Execution text requires a revision strictly before cutoff."""

    query: Text = Field(description="Case-insensitive lexical match on any query term.")
    month: Month | None = Field(
        default=None, description="Scoped YYYY-MM for retrospective plans only. Null uses reporting month."
    )
    target: Target | None = Field(
        default=None,
        description="Null for plans only. An authorized identity from targets restricts hits "
        "to its linked checklist rows and execution text.",
    )
    source_types: list[SourceType] | None = Field(
        default=None, min_length=1,
        description="Null selects all eligible types. Including work_item or comment without "
        "an authorized target rejects the entire request, even for mixed types.",
    )
    limit: int = Field(default=5, ge=1, le=20, description="Maximum ranked passages. No pagination.")


_CONTRACTS = {
    "get_metrics": Metrics,
    "get_plan_context": PlanContext,
    "get_checklist_items": Checklist,
    "get_target_history": History,
    "search_evidence": Search,
}


def strict_schema(model: type[Arguments]) -> dict:
    """Require every property on the wire. Optional filters already allow null."""
    schema = model.model_json_schema()
    for obj in (schema, *schema.get("$defs", {}).values()):
        obj["required"] = list(obj["properties"])
        for field in obj["properties"].values():
            default = field.pop("default", None)
            if default is not None:
                description = field.get("description", "")
                field["description"] = f"{description} Default value is {default}.".strip()
            if "const" in field:
                field["enum"] = [field.pop("const")]
    return schema


def tool_definitions() -> list[dict]:
    """Native function definitions. Local callers may still omit defaulted fields."""
    definitions = []
    for name, model in _CONTRACTS.items():
        schema = strict_schema(model)
        definitions.append({
            "type": "function", "name": name, "description": schema.pop("description"),
            "parameters": schema, "strict": True,
        })
    return definitions


def _arguments(model: type[Arguments], raw: dict, default_month: date) -> dict:
    args = model.model_validate(raw).model_dump(exclude_none=True)
    for key in ("month", "compare_to"):
        if key in args:
            args[key] = date.fromisoformat(args[key] + "-01")
    if "compare_to" in args and args["compare_to"] >= args["month"]:
        raise ValueError("Invalid comparison order")
    if "target" in args:
        args["target"] = WorkItemIdentity.model_validate(args["target"])
    if "heading" in args:
        args["heading"] = args["heading"].casefold()
    if model is Search:
        args.setdefault("month", default_month)
        args["query"] = " ".join(args["query"].casefold().split())
        defaults = _PLAN | _EXECUTION if "target" in args else _PLAN
        args["source_types"] = set(args.get("source_types", defaults))
    return args


def _page(total: int | None, page) -> dict:
    return {"total": total, "limit": page.limit, "offset": page.offset, "has_more": page.has_more}


class ToolDispatcher:
    def __init__(
        self, state: InvestigationState, evidence: EvidenceService,
        search: SearchService, pool: AsyncConnectionPool,
    ):
        self.state = state
        self.evidence = evidence
        self.search = search
        self.pool = pool
        self._lock = asyncio.Lock()

    def _authorized(self, args: dict) -> bool:
        scope = self.state.scope
        periods = (scope.month, scope.compare_to)
        if "month" in args and args["month"] not in periods:
            return False
        if "compare_to" in args and args["compare_to"] != scope.compare_to:
            return False
        if "target" in args:
            return args["target"] in self.state.discovered_targets
        return not _EXECUTION.intersection(args.get("source_types", ()))

    def _response(self, outcome: Outcome, aliases=(), **details) -> dict:
        return {
            "outcome": outcome,
            "aliases": list(aliases),
            "evidence": self.state.registry.new_evidence() if aliases else {},
            "remaining_tool_calls": self.state.remaining()["tool_calls"],
            **details,
        }

    def _failure(self, name: str, args: dict, outcome: Outcome, **details) -> dict:
        # A rejected or failed attempt still spends one autonomous call.
        self.state.record_tool(name, args, outcome, details=details)
        return self._response(outcome, **details)

    async def dispatch(self, name: str, arguments: dict) -> dict:
        """Serialize attempts so concurrent calls cannot spend the same allowance."""
        async with self._lock:
            budget = self.state.remaining()
            if self.state.termination_reason:
                return self._response("budget_exhausted", reason="terminated")
            if not budget["seconds"] or not budget["tool_calls"]:
                reason = "deadline" if not budget["seconds"] else "tool_calls"
                return self._response("budget_exhausted", reason=reason)
            try:
                async with asyncio.timeout(budget["seconds"]):
                    return await self._dispatch(name, arguments)
            except TimeoutError:
                return self._response("budget_exhausted", reason="deadline")
            except BudgetExceeded as exc:
                return self._response("budget_exhausted", reason=exc.args[0])

    async def _dispatch(self, name: str, arguments: dict) -> dict:
        model = _CONTRACTS.get(name) if isinstance(name, str) else None
        if model is None:
            return self._failure("unknown", {}, "invalid_arguments")
        try:
            args = _arguments(model, arguments, self.state.scope.month)
        except ValueError:
            return self._failure(name, {}, "invalid_arguments")
        if not self._authorized(args):
            return self._failure(name, args, "unauthorized")
        if model is Search and args["source_types"] <= _EXECUTION:
            # A planning month has no effect on execution-only ranking.
            args.pop("month")
        if self.state.has_called(name, args):
            return self._failure(name, args, "duplicate")

        try:
            records, details = await self._execute(model, args)
        except Exception:
            # Service exceptions can contain SQL, credentials or private inputs.
            return self._failure(name, args, "error")

        outcome = "success" if records else details.pop("absent", "empty")
        try:
            call = self.state.record_tool(name, args, outcome, records, details=details)
        except BudgetExceeded as exc:
            if exc.args[0] != "evidence_bytes":
                raise
            return self._failure(name, args, "budget_exhausted", reason="evidence_bytes")
        except ValueError:
            return self._failure(name, args, "error")

        for alias in call.evidence_aliases:
            record = self.state.registry.resolve(alias)
            if isinstance(record, Evidence) and record.checklist:
                for target in record.checklist.linked_targets:
                    self.state.authorize_plan_root(target, alias=alias)
        for neighbor in details.get("neighbors", []):
            self.state.discover(WorkItemIdentity.model_validate(neighbor), via=args["target"])
        return self._response(outcome, call.evidence_aliases, **details)

    async def _execute(self, model: type[Arguments], args: dict):
        if model is PlanContext or model is Checklist:
            try:
                if model is PlanContext:
                    return self.evidence.get_plan_context(**args), {"retrospective": True}
                page = self.evidence.get_checklist_items(**args)
            except LookupError:
                return [], {"absent": "unavailable", "coverage": "missing_plan"}
            pagination = {
                "total": page.total_matches, "limit": args["limit"],
                "offset": args["offset"], "has_more": page.has_more,
            }
            return page.items, {"retrospective": True, "pagination": pagination}
        if model is Search:
            params = args.copy()
            params["top_k"] = params.pop("limit")
            hits = self.search.search(**params, cutoff=self.state.scope.cutoff)
            return [hit.evidence for hit in hits], {"limit": args["limit"]}

        async with self.pool.connection() as conn:
            if model is Metrics:
                return await self._metrics(conn, **args)
            return await self._history(conn, **args)

    async def _metrics(self, conn, month: date, compare_to: date | None = None):
        if compare_to:
            observation = await analytics.compare_periods(conn, compare_to, month)
            current = observation.current
        else:
            current = observation = await analytics.get_monthly_metrics(conn, month)
        if current.status != "available":
            return [], {"absent": "unavailable", "coverage": current.status}
        recurrence = await analytics.get_recurring_targets(conn, month)
        return [observation, recurrence], {"retrospective": True}

    async def _history(self, conn, target: WorkItemIdentity, limit: int, offset: int):
        cutoff = self.state.scope.cutoff
        history = await relationships.get_target_history(conn, target, cutoff, limit=limit, offset=offset)
        details = {
            "coverage": {
                "status": history.status, "timeline": history.timeline_coverage,
                "exclusive_cutoff": cutoff.isoformat(),
            },
            "pagination": {"events": _page(history.total_events, history)},
            "neighbors": [],
        }
        records = []
        if self.state.remaining(target)["graph_hops"]:
            graph = await relationships.get_related_targets(conn, target, cutoff, limit=limit, offset=offset)
            details["pagination"]["neighbors"] = _page(graph.total_neighbors, graph)
            for neighbor in graph.neighbors:
                details["neighbors"].append(neighbor.target.model_dump())
                records.extend(neighbor.relationships)
        else:
            details["coverage"]["graph_depth_limit"] = True

        # Register directed edges first. Timeline duplicates reuse those aliases.
        records.extend(OwnedEvent(owning_target=target, event=e) for e in history.events)
        if not records and history.status != "enriched":
            details["absent"] = "unavailable"
        return records, details
