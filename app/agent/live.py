"""Explicitly opt in to one hosted investigation with make investigate."""

import asyncio
import json
import os
import sys
from dataclasses import asdict
from datetime import date, datetime

from app.agent.tools import Target
from app.config import Settings
from app.db import create_pool
from app.models.investigation import InvestigationScope
from app.services.insights import InsightsService, provider_client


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
        provider = await provider_client()
    except (OSError, ValueError):
        print("A readable OpenAI Docker secret is required for hosted inference.", file=sys.stderr)
        return 2

    async with provider as client, create_pool(settings) as pool:
        service = await InsightsService.create(pool, client, settings)
        result = await service.investigate(question, scope)
        citations = result.brief.citations if result.brief else ()
        print(json.dumps({
            "termination_reason": result.termination_reason,
            "brief": result.brief.model_dump(mode="json") if result.brief else None,
            "citations": citations,
            "evidence": [record.model_dump(mode="json") for record in result.evidence],
            "tool_calls": [
                {
                    "name": call.name, "outcome": call.outcome,
                    "aliases": [alias for alias in call.evidence_aliases if alias in citations],
                }
                for call in result.calls
            ],
            "evidence_bytes": result.evidence_bytes,
            "decisions": [asdict(stats) for stats in result.decisions],
        }, indent=2))
        return 0 if result.termination_reason == "finished" else 1


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except Exception:
        sys.exit("Investigation failed. Check the local services and provider configuration.")
