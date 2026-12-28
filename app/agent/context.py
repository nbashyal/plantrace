"""In-memory evidence and limits for one investigation. No tool execution."""

import json
from collections.abc import Callable, Iterable
from copy import deepcopy
from datetime import UTC, date, datetime
from time import monotonic
from typing import get_args

from pydantic import BaseModel

from app.agent.trace import InvestigationTrace
from app.models.evidence import CommentRevision, Evidence, PlanSnapshot, SearchHit, WorkItemIdentity
from app.models.execution import RelationshipEvent
from app.models.insights import ManagerBrief
from app.models.investigation import (
    EvidenceRecord,
    ExecutionBudget,
    InvestigationScope,
    Outcome,
    OwnedEvent,
    Rejection,
    TerminationReason,
    ToolCallRecord,
)
from app.models.metrics import MonthlyMetrics, PeriodComparison, PlanSource, RecurrenceSummary
from app.retrieval.segmentation import execution_eligible
from app.services.relationships import relationship_endpoints


class BudgetExceeded(RuntimeError):
    pass


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _identity(record: EvidenceRecord) -> tuple:
    if isinstance(record, Evidence):
        if not isinstance(record.source, CommentRevision):
            return ("passage", record.evidence_id)
        owner, event = record.source.target, record.source
    elif isinstance(record, OwnedEvent):
        owner, event = record.owning_target, record.event
    elif isinstance(record, RelationshipEvent):
        owner, event = record.owning_target, record
    elif isinstance(record, PeriodComparison):
        return ("comparison", _identity(record.baseline), _identity(record.current))
    elif isinstance(record, MonthlyMetrics):
        return ("monthly", record.month, record.status, _sources(record.sources))
    elif isinstance(record, RecurrenceSummary):
        return (
            "recurrence", record.current_month, record.previous_month,
            record.current_status, record.previous_status,
            _sources(record.current_sources), _sources(record.previous_sources),
        )
    else:
        raise TypeError("Use OwnedEvent for a history event and its timeline owner")
    return ("event", owner, event.event_key, event.updated_at, event.content_hash)


def _sources(sources: list[PlanSource]) -> tuple:
    return tuple(sorted(
        (s.source_url, s.snapshot_id, s.content_hash, s.parser_version) for s in sources
    ))


def _target(item: WorkItemIdentity) -> str:
    return f"{item.owner}/{item.repository}#{item.number}"


def _compact(record: EvidenceRecord) -> dict:
    """Keep exact counts, rates and source-time facts. Resolve citations locally."""
    if isinstance(record, MonthlyMetrics):
        return {"type": "monthly", **record.model_dump(mode="json", exclude={"sources"})}
    if isinstance(record, PeriodComparison):
        deltas = record.model_dump(mode="json", exclude={"baseline", "current"})
        return {
            "type": "comparison", "baseline": _compact(record.baseline),
            "current": _compact(record.current), **deltas,
        }
    if isinstance(record, RecurrenceSummary):
        values = record.model_dump(
            mode="json", exclude={"current_sources", "previous_sources", "recurring_targets"}
        )
        return {"type": "recurrence", **values}
    if isinstance(record, Evidence):
        source = record.source
        view = {"type": record.source_type, "text": record.retrieval_text}
        if isinstance(source, PlanSnapshot):
            view.update(month=source.reporting_period.isoformat(), retrospective=True)
            if record.checklist:
                view["targets"] = [_target(t) for t in record.checklist.linked_targets]
        else:
            view.update(
                target=_target(source.target), created_at=source.created_at.isoformat(),
                updated_at=source.updated_at.isoformat() if source.updated_at else None,
            )
        return view

    event = record.event if isinstance(record, OwnedEvent) else record
    view = {"type": event.event_type, "occurred_at": event.occurred_at.isoformat()}
    if event.updated_at and event.updated_at != event.occurred_at:
        view["updated_at"] = event.updated_at.isoformat()
    if isinstance(record, RelationshipEvent):
        view.update(source=_target(record.source), destination=_target(record.destination))
    elif record.event.related_target:
        source, destination = relationship_endpoints(
            record.owning_target, record.event.related_target, record.event.event_type
        )
        view.update(source=_target(source), destination=_target(destination))
    else:
        view["target"] = _target(record.owning_target)
        if event.body is not None:
            view["text"] = event.body
        if event.milestone_title:
            view["milestone"] = event.milestone_title
    return view


class CommentMatches(BaseModel, frozen=True):
    """Matched excerpts of one revision, with each passage's original coordinates."""

    passages: tuple[Evidence, ...]


class EvidenceRegistry:
    """Keep one alias per revision, upgrading comment passages to full events."""

    def __init__(
        self, budget: ExecutionBudget, cutoff: datetime,
        *, check_active: Callable[[], None] | None = None,
    ):
        if cutoff.utcoffset() is None:
            raise ValueError("Cutoff must be timezone-aware")
        self._limit = budget.max_evidence_bytes
        self._cutoff = cutoff.astimezone(UTC)
        self._check_active = check_active
        self._aliases: dict[tuple, str] = {}
        self._records: dict[str, EvidenceRecord | CommentMatches] = {}
        self._views: dict[str, dict] = {}
        self._bytes_used = 0
        self._pending: dict[str, dict] = {}

    def _check_time(self, record: EvidenceRecord) -> None:
        if isinstance(record, Evidence) and not isinstance(record.source, PlanSnapshot):
            if not execution_eligible(record, self._cutoff):
                raise ValueError("Ineligible execution revision")
        if isinstance(record, (OwnedEvent, RelationshipEvent)):
            event = record.event if isinstance(record, OwnedEvent) else record
            if event.event_type == "commented":
                if event.updated_at is None or event.body is None:
                    raise ValueError("Missing comment revision time or body")
            if not event.occurred_at <= (event.updated_at or event.occurred_at) < self._cutoff:
                raise ValueError("Ineligible execution revision")

    @property
    def aliases(self) -> frozenset[str]:
        return frozenset(self._records)

    @property
    def bytes_used(self) -> int:
        return self._bytes_used

    def serialize(self) -> bytes:
        return _json(self._views).encode("utf-8")

    def register(self, record: EvidenceRecord) -> str:
        return self.register_many([record])[0]

    def register_many(self, records: Iterable[EvidenceRecord | SearchHit]) -> tuple[str, ...]:
        """Preflight a whole result before publishing any aliases or context."""
        aliases = self._aliases.copy()
        changes = {}
        split_comments = set()
        views = self._views.copy()
        result = []
        for item in records:
            record = item.evidence if isinstance(item, SearchHit) else item
            self._check_time(record)
            key = _identity(record)
            alias = aliases.setdefault(key, f"E{len(aliases) + 1}")
            result.append(alias)
            previous = changes.get(alias) or self._records.get(alias)
            first = previous.passages[0] if isinstance(previous, CommentMatches) else previous
            if previous is None or (
                isinstance(first, Evidence) and isinstance(first.source, CommentRevision)
                and isinstance(record, OwnedEvent) and record.event.event_type == "commented"
            ):
                changes[alias] = record.model_copy(deep=True)
                views[alias] = _compact(record)
                split_comments.discard(alias)
            elif isinstance(first, Evidence) and isinstance(record, Evidence):
                parts = previous.passages if isinstance(previous, CommentMatches) else (first,)
                same_part = next((p for p in parts if p.part == record.part), None)
                if same_part and same_part.evidence_id == record.evidence_id:
                    continue
                if not isinstance(item, SearchHit):
                    split_comments.add(alias)
                    continue
                if same_part:
                    raise ValueError("Conflicting passages for one comment part")
                ordered = tuple(sorted((*parts, record), key=lambda p: p.part))
                changes[alias] = CommentMatches(passages=ordered).model_copy(deep=True)
                # Nonadjacent matches must not read as a continuous quotation.
                views[alias] = _compact(ordered[0]) | {
                    "text": "\n[…]\n".join(p.retrieval_text for p in ordered)
                }
        if split_comments:
            raise ValueError("Register the full history event for a split comment")
        size = len(_json(views).encode("utf-8")) if changes else self._bytes_used
        if size > self._limit:
            raise BudgetExceeded("evidence_bytes")
        if self._check_active:
            self._check_active()
        self._aliases = aliases
        self._records.update(changes)
        self._views = views
        self._bytes_used = size
        self._pending.update((alias, views[alias]) for alias in changes)
        return tuple(result)

    def resolve(self, alias: str) -> EvidenceRecord | CommentMatches:
        return self._records[alias].model_copy(deep=True)

    def compact(self) -> dict[str, dict]:
        return deepcopy(self._views)

    def new_evidence(self) -> dict[str, dict]:
        """Emit each new or upgraded alias once, with its latest compact view."""
        updates = deepcopy(self._pending)
        self._pending.clear()
        return updates


def _normalize(value, key=""):
    if isinstance(value, BaseModel):
        value = value.model_dump()
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError("Tool timestamps must be timezone-aware")
        return value.astimezone(UTC).isoformat()
    if isinstance(value, date):
        if key in {"month", "compare_to", "baseline", "current"}:
            value = value.replace(day=1)
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _normalize(value[k], k) for k in sorted(value)}
    if isinstance(value, (set, frozenset)):
        return sorted((_normalize(v) for v in value), key=_json)
    if isinstance(value, (tuple, list)):
        return [_normalize(v) for v in value]
    return value


class InvestigationState:
    def __init__(
        self, question: str, scope: InvestigationScope, *,
        budget: ExecutionBudget | None = None, clock: Callable[[], float] = monotonic,
    ):
        self.question = question
        self._scope = scope
        self.budget = budget or ExecutionBudget()
        self.registry = EvidenceRegistry(self.budget, scope.cutoff, check_active=self._check)
        self._clock = clock
        self._started = clock()
        self._decisions = 0
        self._calls: list[ToolCallRecord] = []
        self._depths = {scope.target: 0} if scope.target else {}
        self.trace = InvestigationTrace(budget=self.budget, max_depth=0 if scope.target else None)
        self._loop_started = False
        self.termination_reason: TerminationReason | None = None
        self.brief: ManagerBrief | None = None

    @property
    def citations(self) -> tuple[str, ...]:
        return self.brief.citations if self.brief else ()

    def begin(self) -> None:
        """A request may have only one decision loop."""
        if self._loop_started or self.termination_reason is not None:
            raise RuntimeError("Investigation already started")
        self._loop_started = True

    @property
    def scope(self) -> InvestigationScope:
        return self._scope

    @property
    def tool_calls(self) -> tuple[ToolCallRecord, ...]:
        return tuple(deepcopy(self._calls))

    @property
    def discovered_targets(self) -> frozenset[WorkItemIdentity]:
        return frozenset(self._depths)

    @property
    def target_depths(self) -> dict[WorkItemIdentity, int]:
        return self._depths.copy()

    def remaining(self, target: WorkItemIdentity | None = None) -> dict:
        """Graph depth is path-specific. With no target, report the root allowance."""
        elapsed = self._clock() - self._started
        return {
            "tool_calls": self.budget.max_tool_calls - len(self._calls),
            "model_decisions": self.budget.max_model_decisions - self._decisions,
            "evidence_bytes": self.budget.max_evidence_bytes - self.registry.bytes_used,
            "graph_hops": self.budget.max_graph_depth - (self._depths[target] if target else 0),
            "seconds": max(0.0, self.budget.deadline_seconds - elapsed),
        }

    def _check(self, resource: str | None = None, target: WorkItemIdentity | None = None) -> None:
        if self.termination_reason is not None:
            raise RuntimeError("Investigation terminated")
        remaining = self.remaining(target)
        if not remaining["seconds"]:
            raise BudgetExceeded("deadline")
        if resource and not remaining[resource]:
            raise BudgetExceeded(resource)

    def use_decision(self) -> None:
        self._check("model_decisions")
        self._decisions += 1

    def authorize_plan_root(self, target: WorkItemIdentity, *, alias: str) -> None:
        """Application-only authorization from a registered, in-scope checklist link."""
        self._check()
        item = self.registry.resolve(alias)
        if not (
            isinstance(item, Evidence) and isinstance(item.source, PlanSnapshot)
            and self.scope.includes_plan(item.source)
            and item.checklist and target in item.checklist.linked_targets
        ):
            raise ValueError("Root requires an in-scope planning link")
        self._depths[target] = 0

    def discover(self, target: WorkItemIdentity, *, via: WorkItemIdentity) -> None:
        """Record a neighbor along a bounded path from a known target."""
        if via not in self._depths:
            raise ValueError("Unknown traversal origin")
        self._check("graph_hops", via)
        depth = self._depths[via] + 1
        self._depths[target] = min(depth, self._depths.get(target, depth))

    def has_called(self, name: str, arguments: dict) -> bool:
        args = _normalize(arguments)
        return any(
            call.name == name.strip() and call.arguments == args and call.outcome not in get_args(Rejection)
            for call in self._calls
        )

    def record_tool(
        self, name: str, arguments: dict, outcome: Outcome,
        records: Iterable[EvidenceRecord | SearchHit] = (), *, details: dict | None = None,
    ) -> ToolCallRecord:
        self._check("tool_calls")
        if outcome not in get_args(Rejection) and self.has_called(name, arguments):
            raise ValueError("Duplicate tool request")
        call = ToolCallRecord(
            name=name.strip(), arguments=_normalize(arguments), outcome=outcome, details=details or {},
        )
        aliases = self.registry.register_many(records)
        call = call.model_copy(update={"evidence_aliases": tuple(dict.fromkeys(aliases))})
        self._calls.append(call)
        return call.model_copy(deep=True)
