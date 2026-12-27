"""Explicitly opt in to one hosted investigation with make investigate."""

import asyncio
import json
import os
import sys
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

from openai import AsyncOpenAI

from app.agent.context import InvestigationState
from app.agent.openai_adapter import OpenAIAdapter
from app.agent.orchestrator import run_investigation
from app.agent.tools import Target, ToolDispatcher
from app.config import Settings
from app.db import create_pool
from app.models.investigation import InvestigationScope
from app.retrieval.corpus import load_corpus
from app.services.citations import resolve_evidence
from app.services.evidence import EvidenceService
from app.services.search import SearchService


def _request() -> tuple[str, InvestigationScope]:
    question = os.environ["QUESTION"].strip()
    if not question:
        raise ValueError
    compare = os.getenv("COMPARE_TO")
    target = os.getenv("TARGET")
    return question, InvestigationScope(
        month=date.fromisoformat(os.environ["MONTH"] + "-01"),
        compare_to=date.fromisoformat(compare + "-01") if compare else None,
        cutoff=datetime.fromisoformat(os.environ["CUTOFF"]),
        target=Target.model_validate_json(target).model_dump() if target else None,
    )


async def main() -> int:
    try:
        question, scope = _request()
        settings = Settings()
    except (KeyError, ValueError):
        print("Check QUESTION, MONTH, CUTOFF, optional COMPARE_TO and TARGET, and PLANTRACE settings.",
              file=sys.stderr)
        return 2
    try:
        key = Path("/run/secrets/openai_api_key").read_text(encoding="utf-8").strip()
        if not key:
            raise ValueError
    except (OSError, ValueError):
        print("A readable OpenAI Docker secret is required for hosted inference.", file=sys.stderr)
        return 2

    async with AsyncOpenAI(api_key=key, max_retries=0) as client, create_pool(settings) as pool:
        async with pool.connection() as conn:
            corpus = await load_corpus(conn)
        state = InvestigationState(question, scope)
        dispatcher = ToolDispatcher(state, EvidenceService(corpus), SearchService(corpus), pool)
        adapter = OpenAIAdapter(
            client, settings.openai_model, reasoning_effort=settings.openai_reasoning_effort
        )
        await run_investigation(dispatcher, adapter)
        evidence = resolve_evidence(state.brief, state.registry) if state.brief else []
        citations = state.citations
        print(json.dumps({
            "termination_reason": state.termination_reason,
            "brief": state.brief.model_dump(mode="json") if state.brief else None,
            "citations": citations,
            "evidence": [record.model_dump(mode="json") for record in evidence],
            "tool_calls": [
                {
                    "name": call.name, "outcome": call.outcome,
                    "aliases": [alias for alias in call.evidence_aliases if alias in citations],
                }
                for call in state.tool_calls
            ],
            "evidence_bytes": state.registry.bytes_used,
            "decisions": [asdict(stats) for stats in adapter.decisions],
        }, indent=2))
        return 0 if state.termination_reason == "finished" else 1


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except Exception:
        sys.exit("Investigation failed. Check the local services and provider configuration.")
