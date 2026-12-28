import asyncio
import json
from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.agent.context import InvestigationState
from app.agent.orchestrator import _context
from app.config import Settings
from app.db import create_pool
from app.retrieval.corpus import load_corpus
from app.services.evidence import EvidenceService
from app.services.search import SearchService
from evals.ablations import SETS, variants
from evals.cases import CASES, COMMENT, EDGE, INTRO, LSP, MERGE, NEW, REPLACEMENT, Case
from evals.history import summarize
from evals.runner import evaluate, reference, replay
from evals.scoring import PUBLIC, groups, identity, score, usage
from evals.scripts import CALLS, candidate


CASES_BY_ID = {c.id: c for c in CASES}


@pytest.fixture(scope="module")
def reports():
    return asyncio.run(evaluate(CASES))


def test_oracles_are_valid_and_isolated():
    assert len(CASES) == len(CASES_BY_ID) == len(CALLS) == 10
    for case in CASES:
        state = InvestigationState(case.question, case.scope)
        context = _context(state)
        assert context["question"] == case.question and context["evidence"] == {}
        wire = json.dumps(context)
        for private in (case.grading, case.facts, case.unsupported, case.interpretation):
            assert private not in wire
        assert set(Case.model_fields).intersection(context) == {"scope", "question"}
    with pytest.raises(ValidationError):
        Case.model_validate(CASES[0].model_dump() | {"summary_range": (5, 1)})
    with pytest.raises(ValidationError):
        Case.model_validate(CASES[0].model_dump() | {"required": {"missing": ()}})


def test_end_to_end_dimensions_and_repeatability(reports):
    assert reports == asyncio.run(evaluate(CASES))
    assert reports["mode"] == "scripted"
    for name, row in reports["cases"].items():
        assert row["termination"] == "finished" and row["structure_valid"]
        assert row["citation_integrity"] and row["resolution_agreement"]
        assert row["semantic_review"] == "required" and row["usage"]["total_tokens"] is None
        assert row["claims_with_resolved_support"] == row["claims"]
        assert row["acquired"]["missing"] == (["context"] if name == "attribution" else [])
        assert not row["missing_confidence"]
    assert reports["cases"]["attribution"]["acquired"]["recall"] == 0.5
    assert reports["cases"]["unenriched"]["confidence"] == {}
    assert reports["cases"]["september-context"]["marked_counterevidence"] == ["recurrence:8:9"]
    assert reports["cases"]["september-context"]["confidence"]["hypothesis"]["in_range"]


def test_temporal_pair_and_revision_boundaries(reports):
    before, after = (reports["cases"][key] for key in ("python-early", "python-late"))
    assert CASES_BY_ID["python-early"].question == CASES_BY_ID["python-late"].question
    assert before["resolution"] == "partial" and after["resolution"] == "complete"
    for row in (before, after):
        assert row["behavior"]["max_queried_depth"] == 2
        assert row["behavior"]["history"][NEW]["timeline"] == "partial"
    checks = reports["temporal"]
    assert checks["merged:21173216347"]["boundary"] == "2025-11-25T20:09:51Z"
    assert checks["commented:3077947572"]["boundary"] == "2025-07-16T21:32:56Z"
    for key in ("merged:21173216347", "commented:3077947572"):
        assert checks[key]["before_at_after"] == [False, False, True]
    assert checks[NEW] == {"eligible": 0, "status": "enriched", "timeline": "partial"}
    assert checks[LSP] == {"eligible": None, "status": "unenriched", "timeline": None}


def test_ablation_inputs_exclude_equivalent_views_and_control(reports):
    async def check():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            docs = await load_corpus(conn)
            for name, (full, _) in SETS.items():
                case = CASES_BY_ID[name]
                catalog = await reference(conn, docs, case.scope)
                original = deepcopy(catalog)
                assert groups(case, set(full))["recall"] == 1
                for kept, meta in variants(name, catalog):
                    keys = {identity(PUBLIC.validate_python(row | {"alias": "E1"})) for row in kept.values()}
                    assert keys == set(full) - set(meta["removed"])
                    assert len(keys) == len(kept)
                    if REPLACEMENT in meta["removed"]:
                        assert EDGE not in keys and REPLACEMENT not in keys
                    if COMMENT in meta["removed"]:
                        assert len(catalog[COMMENT]) >= 2
                assert original == catalog
            early = await reference(conn, docs, CASES_BY_ID["python-early"].scope)
            assert MERGE not in early and REPLACEMENT not in early and COMMENT in early

    asyncio.run(check())
    observed = reports["cases"]["python-late"]["ablations"]
    assert [a["observed"]["missing"] for a in observed] == [["integration"], ["remaining work"], ["replacement"], []]
    assert observed[-1]["expected_strength"] == "unchanged"
    assert reports["cases"]["september-context"]["ablations"][-1]["observed"]["optional"] == []


def test_saved_result_integrity_and_explicit_review_labels():
    case = CASES_BY_ID["september-context"]

    async def get():
        async with create_pool(Settings()) as pool:
            async with pool.connection() as conn:
                docs = await load_corpus(conn)
                catalog = await reference(conn, docs, case.scope)
            state, result = await replay(case, pool, (EvidenceService(docs), SearchService(docs)))
            result["tool_calls"] = [{"name": c.name, "outcome": c.outcome} for c in state.tool_calls]
            return result, catalog

    result, catalog = asyncio.run(get())
    result.update(decisions=[], evidence_bytes=0)
    report = asyncio.run(evaluate([case], result))["cases"][case.id]
    assert report["citation_integrity"] and report["acquired"] is None
    assert report["behavior"]["outcomes"] == {"success": 2}
    assert report["confidence"]["summary"]["high_unsupported"] is None
    reviewed = score(case, result, catalog, unsupported={"summary"})
    assert reviewed["confidence"]["summary"]["high_unsupported"]
    assert groups(case, {"monthly:8", "monthly:9", INTRO})["recall"] == 1
    assert groups(case, {"monthly:8", INTRO})["recall"] == 0.5
    counterfeit = deepcopy(result)
    counterfeit["evidence"][0]["values"]["baseline"]["checked_rows"] += 1
    assert not score(case, counterfeit, catalog)["citation_integrity"]
    result["evidence"].pop()
    assert not score(case, result, catalog)["citation_integrity"]
    del result["brief"]["summary"]["confidence"]
    invalid = score(case, result, catalog)
    assert invalid["missing_confidence"] == ["summary"] and not invalid["structure_valid"]


def test_usage_subsets_and_missing_values():
    row = dict(input_tokens=80, cached_input_tokens=23, output_tokens=20, reasoning_tokens=8, latency_ms=3)
    assert usage([row, row])["total_tokens"] == 200
    assert usage([row, {}])["reasoning_tokens"] is None
    assert usage([])["total_tokens"] is None


def test_historical_telemetry_distinguishes_discovery_from_integration():
    trace = {"budget": {"max_tool_calls": 5, "max_model_decisions": 6}, "evidence": {},
             "calls": [{"after": {NEW: 2}}]}
    data = {"trace": trace, "result": {"termination_reason": "complete", "decisions": [{"model": "test"}]},
            "totals": {"loop_ms": 20, "output_tokens": 10}}
    row = summarize(data)
    assert row["discovered"] and not row["merge"] and row["depth"] == 2
    assert row["reasoning_tokens"] is None and row["effort"] is None
    trace["evidence"]["E1"] = {"type": "merged", "target": NEW}
    assert summarize(data)["merge"]


def test_script_does_not_receive_grading_material(monkeypatch):
    from evals import runner
    from evals.scripts import script

    calls = []
    case = CASES_BY_ID["python-late"].model_copy(update={"grading": "hidden-review-sentinel"})

    def observe(case_id, registry):
        callback = script(case_id, registry)

        async def step(view):
            calls.append(json.dumps(view))
            return await callback(view)

        return step

    monkeypatch.setattr(runner, "script", observe)
    asyncio.run(evaluate([case]))
    assert len(calls) == 5
    assert all(case.grading not in view and case.facts not in view for view in calls)


def test_no_confidence_on_failure_or_range_for_unscored_claim():
    failed = {"termination_reason": "deadline", "brief": None, "citations": [], "evidence": []}
    case = CASES_BY_ID["attribution"]
    assert score(case, failed, {})["confidence"] == {}
    synthetic = candidate("july-denominators", {"comparison:6:7": "E1"})
    limited = synthetic | {"resolution": "partial", "limitations": ["No causal evidence."]}
    result = failed | {"termination_reason": "finished", "brief": limited, "citations": ["E1"]}
    row = score(case, result, {})
    assert row["confidence"]["summary"]["in_range"] is None
    assert not row["citation_integrity"] and row["unresolved"] == ["E1"]


def test_dashboard_export_preserves_cited_only_evaluation():
    case = CASES_BY_ID["python-late"]

    async def export():
        async with create_pool(Settings()) as pool:
            async with pool.connection() as conn:
                docs = await load_corpus(conn)
            state, data = await replay(case, pool, (EvidenceService(docs), SearchService(docs)))
        data.pop("citations")
        data["brief"]["summary"]["confidence"]["label"] = state.brief.summary.confidence.label
        return dict(data, question=case.question, scope=case.scope.model_dump(mode="json"),
                    trace=state.trace.model_dump(mode="json"))

    saved = asyncio.run(export())
    result = asyncio.run(evaluate([case], saved))["cases"][case.id]
    assert result["citation_integrity"] and result["question_matches"]
    assert result["cited"]["recall"] == 1 and result["acquired"] is None
    assert result["behavior"]["calls"] == 4 and result["behavior"]["decisions"] == 5
    assert result["usage"]["total_tokens"] is None
    with pytest.raises(ValueError):
        asyncio.run(evaluate([CASES_BY_ID["python-early"]], saved))
