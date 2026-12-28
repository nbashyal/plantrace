"""Shared hosted investigation resources and request-local execution."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from openai import AsyncOpenAI
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from app.agent.context import InvestigationState
from app.agent.openai_adapter import DecisionStats, OpenAIAdapter
from app.agent.orchestrator import run_investigation
from app.agent.tools import ToolDispatcher
from app.agent.trace import InvestigationTrace
from app.config import ReasoningEffort, Settings
from app.models.citations import ResolvedEvidence
from app.models.insights import ManagerBrief
from app.models.investigation import ExecutionBudget, InvestigationScope, TerminationReason, ToolCallRecord
from app.retrieval.corpus import load_corpus
from app.services.citations import resolve_evidence
from app.services.evidence import EvidenceService
from app.services.search import SearchService


class CapacityExceeded(Exception):
    pass


class EvidenceResolutionError(Exception):
    def __init__(self, trace: InvestigationTrace):
        super().__init__("Evidence resolution failed")
        self.trace = trace


class ExecutionMetadata(BaseModel):
    requested_model: str
    reported_model: str | None
    reasoning_effort: ReasoningEffort | None
    tool_calls: int
    model_decisions: int
    latency_ms: float
    input_tokens: int | None
    cached_input_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None


@dataclass(frozen=True)
class InvestigationResult:
    termination_reason: TerminationReason
    scope: InvestigationScope
    brief: ManagerBrief | None
    evidence: list[ResolvedEvidence]
    metadata: ExecutionMetadata
    trace: InvestigationTrace
    # Local CLI diagnostics only.
    calls: tuple[ToolCallRecord, ...]
    decisions: tuple[DecisionStats, ...]
    evidence_bytes: int


async def provider_client() -> AsyncOpenAI:
    path = Path("/run/secrets/openai_api_key")
    key = (await asyncio.to_thread(path.read_text, encoding="utf-8")).strip()
    if not key:
        raise ValueError("Empty provider secret")
    return AsyncOpenAI(api_key=key, max_retries=0)


def _total(decisions: tuple[DecisionStats, ...], field: str) -> int | None:
    counts = [getattr(d, field) for d in decisions]
    return sum(counts) if counts and None not in counts else None


class InsightsService:
    def __init__(self, pool: AsyncConnectionPool, client: AsyncOpenAI, settings: Settings,
                 evidence: EvidenceService, search: SearchService):
        self.pool = pool
        self.client = client
        self.settings = settings
        self.evidence = evidence
        self.search = search
        self.budget = ExecutionBudget(max_tool_calls=settings.max_tool_calls,
                                      max_model_decisions=settings.max_model_decisions)
        self._slots = asyncio.BoundedSemaphore(settings.insights_concurrency)

    @classmethod
    async def create(cls, pool: AsyncConnectionPool, client: AsyncOpenAI, settings: Settings):
        async with pool.connection() as conn:
            docs = await load_corpus(conn)
        evidence, search = await asyncio.to_thread(lambda: (EvidenceService(docs), SearchService(docs)))
        return cls(pool, client, settings, evidence, search)

    def validate_public_scope(self, scope: InvestigationScope) -> None:
        """Only a direct planning link may authorize a caller-supplied root."""
        self.evidence.get_plan_context(scope.month)  # Raises LookupError for an absent plan.
        if scope.target is None:
            return
        for month in (scope.month, scope.compare_to):
            if month:
                try:
                    if self.evidence.get_checklist_items(month, target=scope.target, limit=1).total_matches:
                        return
                except LookupError:
                    continue  # Missing comparison history grants no access.
        raise ValueError("Target outside the planning scope")

    async def investigate(self, question: str, scope: InvestigationScope) -> InvestigationResult:
        # Semaphore acquisition is immediate when unlocked. Never queue behind hosted work.
        if self._slots.locked():
            raise CapacityExceeded
        async with self._slots:
            start = monotonic()
            state = InvestigationState(question, scope, budget=self.budget)
            dispatcher = ToolDispatcher(state, self.evidence, self.search, self.pool)
            adapter = OpenAIAdapter(self.client, self.settings.openai_model,
                                    reasoning_effort=self.settings.openai_reasoning_effort)

            async def decide(context):
                step = state.trace.steps[-1]
                before = len(adapter.decisions)
                try:
                    return await adapter(context)
                finally:
                    if len(adapter.decisions) > before:
                        stats = adapter.decisions[-1]
                        step.model_latency_ms = stats.latency_ms
                        step.input_tokens = stats.input_tokens
                        step.cached_input_tokens = stats.cached_input_tokens
                        step.output_tokens = stats.output_tokens
                        step.reasoning_tokens = stats.reasoning_tokens

            await run_investigation(dispatcher, decide)
            try:
                evidence = resolve_evidence(state.brief, state.registry) if state.brief else []
            except Exception:
                raise EvidenceResolutionError(state.trace) from None
            calls, decisions = state.tool_calls, tuple(adapter.decisions)
            metadata = ExecutionMetadata(
                requested_model=self.settings.openai_model, reported_model=adapter.reported_model,
                reasoning_effort=self.settings.openai_reasoning_effort, tool_calls=len(calls),
                model_decisions=self.budget.max_model_decisions - state.remaining()["model_decisions"],
                latency_ms=(monotonic() - start) * 1000,
                input_tokens=_total(decisions, "input_tokens"),
                cached_input_tokens=_total(decisions, "cached_input_tokens"),
                output_tokens=_total(decisions, "output_tokens"),
                reasoning_tokens=_total(decisions, "reasoning_tokens"),
            )
            return InvestigationResult(state.termination_reason, scope, state.brief, evidence,
                                       metadata, state.trace, calls, decisions, state.registry.bytes_used)
