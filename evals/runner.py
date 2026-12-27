"""Offline replay of authored fixtures or a saved CLI result. No provider client."""

import argparse
import asyncio
import json
import os
import sys
from collections import Counter, defaultdict

from pydantic import TypeAdapter

from app.agent.context import InvestigationState
from app.agent.orchestrator import run_investigation
from app.agent.tools import ToolDispatcher
from app.config import Settings
from app.db import create_pool
from app.models.evidence import PlanSnapshot
from app.models.investigation import OwnedEvent, Outcome, TerminationReason
from app.retrieval.corpus import load_corpus
from app.retrieval.segmentation import execution_eligible
from app.services.analytics import compare_periods, get_monthly_metrics, get_recurring_targets
from app.services.citations import _resolve, resolve_evidence
from app.services.evidence import EvidenceService
from app.services.relationships import get_target_history
from app.services.search import SearchService
from evals.ablations import variants
from evals.cases import CASES
from evals.scoring import behavior, canonical, groups, identity, score
from evals.scripts import script
from evals.temporal import boundaries


async def reference(conn, docs, scope):
    """Independent, scope-bounded comparison set. Never passed to the investigation."""
    catalog = defaultdict(list)

    def add(record):
        public = _resolve("E1", record)
        key = identity(public)
        row = public.model_dump(mode="json", exclude={"alias"})
        catalog[key].append(row)
        if public.type == "relationship":
            reverse = "incoming" if public.direction == "outgoing" else "outgoing"
            catalog[key].append(row | {"direction": reverse})

    targets = {scope.target} if scope.target else set()
    for doc in docs:
        if isinstance(doc.source, PlanSnapshot):
            if scope.includes_plan(doc.source):
                add(doc)
        else:
            targets.add(doc.source.target)
            if execution_eligible(doc, scope.cutoff):
                add(doc)
    for month in filter(None, (scope.month, scope.compare_to)):
        add(await get_monthly_metrics(conn, month))
        add(await get_recurring_targets(conn, month))
    if scope.compare_to:
        add(await compare_periods(conn, scope.compare_to, scope.month))
    for target in sorted(targets, key=canonical):
        offset = 0
        while True:
            page = await get_target_history(conn, target, scope.cutoff, limit=25, offset=offset)
            for event in page.events:
                add(OwnedEvent(owning_target=target, event=event))
            if not page.has_more:
                break
            offset += page.limit
    return dict(catalog)


async def replay(case, pool, services):
    state = InvestigationState(case.question, case.scope)
    dispatcher = ToolDispatcher(state, *services, pool)
    await run_investigation(dispatcher, script(case.id, state.registry))
    rows = resolve_evidence(state.brief, state.registry) if state.brief else []
    result = {"termination_reason": state.termination_reason, "citations": list(state.citations),
              "brief": state.brief.model_dump(mode="json") if state.brief else None,
              "evidence": [r.model_dump(mode="json") for r in rows]}
    return state, result


async def evaluate(selected, saved=None, *, examples=False):
    if saved is not None and len(selected) != 1:
        raise ValueError("A saved result needs a single case")
    reports = {}
    async with create_pool(Settings()) as pool:
        async with pool.connection() as conn:
            docs = await load_corpus(conn)
            temporal = await boundaries(conn) if saved is None and len(selected) > 1 else None
        services = EvidenceService(docs), SearchService(docs)
        for case in selected:
            acquired = None
            if saved is None:
                state, result = await replay(case, pool, services)
                trace = behavior(state)
                acquired = {identity(_resolve(a, state.registry.resolve(a))) for a in state.registry.compact()}
                acquired.update(f"coverage:{t}:{c['status']}" for t, c in trace["history"].items())
            else:
                TypeAdapter(TerminationReason).validate_python(saved["termination_reason"])
                outcomes = TypeAdapter(list[Outcome]).validate_python([c["outcome"] for c in saved["tool_calls"]])
                result = saved
                trace = {"outcomes": dict(Counter(outcomes)),
                         "calls": len(saved["tool_calls"]), "decisions": len(saved["decisions"]),
                         "evidence_bytes": saved["evidence_bytes"]}
            async with pool.connection() as conn:
                catalog = await reference(conn, docs, case.scope)
            report = score(case, result, catalog, acquired=acquired)
            report["behavior"] = trace
            if examples:
                report["example"] = result["brief"]
            if saved is None:
                report["ablations"] = [meta | {"observed": groups(case, kept.keys())}
                                       for kept, meta in variants(case.id, catalog)]
            reports[case.id] = report
    assessments = [a for r in reports.values() for a in r["confidence"].values()]
    return {"mode": "scripted" if saved is None else "saved CLI (cited evidence only)",
            "temporal": temporal, "score_distribution": dict(Counter(a["score"] for a in assessments)),
            "range_checked": sum(a["in_range"] is not None for a in assessments),
            "without_assessment": [k for k, r in reports.items() if not r["confidence"]], "cases": reports}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", default=os.getenv("CASE") or None, choices=[case.id for case in CASES])
    parser.add_argument("--saved", action="store_true", help="Read one current CLI result from stdin")
    args = parser.parse_args()
    if args.saved and not args.case:
        parser.error("--saved requires --case")
    selected = [case for case in CASES if not args.case or case.id == args.case]
    if not selected:
        parser.error("Unknown case")
    try:
        saved = json.load(sys.stdin) if args.saved else None
        if args.saved and not isinstance(saved, dict):
            raise ValueError
        data = asyncio.run(evaluate(selected, saved))
    except (KeyError, TypeError, ValueError, AttributeError):
        if not args.saved:
            raise
        parser.error("Expected one current PlanTrace CLI result on stdin")
    print(json.dumps(data, indent=2, sort_keys=True, allow_nan=False))
