"""Real ASGI, dispatcher, PostgreSQL and SDK. Provider traffic stays in process."""

import asyncio
import json
from contextlib import asynccontextmanager, contextmanager
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from pydantic import ValidationError

from app import main
from app.config import Settings
from app.models.investigation import ExecutionBudget
from app.services import insights


REQUEST = {
    "question": "  How did checklist completion change?  ", "month": "2025-09",
    "compare_to": "2025-08", "cutoff": "2025-11-26T01:00:00+01:00", "target": None,
}
ENV = {"owner": "microsoft", "repository": "vscode-python-environments", "number": 938}
PET = {"owner": "microsoft", "repository": "python-environment-tools", "number": 261}
OCTOBER = {**REQUEST, "question": "What happened to October's blocked Python work?",
           "month": "2025-10", "compare_to": None}
ABSTAIN = {
    "resolution": "insufficient_evidence", "summary": None, "observations": [], "hypothesis": None,
    "recommended_actions": [], "limitations": ["No eligible delivery record."],
}
METRICS = {"action": "tool", "name": "get_metrics", "arguments": {"month": "2025-09", "compare_to": "2025-08"}}


def claim(text, aliases, score, rationale, counter=()):
    return {"text": text, "citations": aliases, "confidence": {
        "score": score, "rationale": rationale, "counterevidence": list(counter), "evidence_needed": None,
    }}


def comparison():
    return {
        "resolution": "complete",
        "summary": claim("Completion fell by 25.10 pp.", ["E1"], 5, "Computed from both plans."),
        "observations": [{"text": "55/106 fell to 15/56.", "citations": ["E1"]}],
        "hypothesis": claim("Reduced development time may have contributed.", ["E3", "E1"], 3,
                            "The calendar is relevant, but the work mix also changed.", ["E2"]),
        "recommended_actions": [], "limitations": ["Causality is uncertain."],
    }


def response(body, decision, *, usage=True):
    if decision.get("action") == "tool":
        name = decision["name"]
        schema = next(tool["parameters"] for tool in body["tools"] if tool["name"] == name)
        args = dict.fromkeys(schema["required"]) | decision["arguments"]
        item = {"type": "function_call", "id": "fc_test", "status": "completed", "call_id": "call_test",
                "name": name, "arguments": json.dumps(args)}
    else:
        text = json.dumps({"action": "finish", "brief": decision})
        item = {"type": "message", "role": "assistant", "id": "msg_test", "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}]}
    return httpx.Response(200, json={
        "id": "resp_test", "object": "response", "created_at": 1, "status": "completed", "error": None,
        "model": "mock-reported-model", "output": [item],
        "usage": {"input_tokens": 100, "cached_tokens": 4, "input_tokens_details": {"cached_tokens": 4},
                  "output_tokens": 20, "output_tokens_details": {"reasoning_tokens": 7}, "total_tokens": 120}
        if usage else None,
    })


def enable(monkeypatch, handler):
    monkeypatch.setenv("PLANTRACE_HOSTED_ENABLED", "true")
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = AsyncOpenAI(api_key="offline", http_client=http, max_retries=0)
    monkeypatch.setattr(main, "provider_client", AsyncMock(return_value=client))
    return http


@contextmanager
def hosted(monkeypatch, *steps):
    requests = []
    actions = iter(steps)

    async def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        step = next(actions)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, httpx.Response):
            return step
        if callable(step):
            return step(body)
        return response(body, step)

    http = enable(monkeypatch, handle)
    with TestClient(main.app) as client:
        yield client, requests
    assert http.is_closed and main.app.state.pool.closed


def test_disabled_and_openapi(monkeypatch):
    provider = AsyncMock()
    monkeypatch.setattr(main, "provider_client", provider)
    with TestClient(main.app) as client:
        assert client.post("/insights", json=REQUEST).status_code == 503
        provider.assert_not_called()
        assert client.get("/metrics?month=2025-09").status_code == 200
        doc = client.get("/openapi.json").json()
        assert set(doc["paths"]["/insights"]["post"]["responses"]) >= {"200", "404", "422", "502", "503", "504"}
        schemas = doc["components"]["schemas"]
        assert schemas["InsightRequest"]["additionalProperties"] is False
        assert schemas["PublicConfidence"]["properties"]["label"]["readOnly"]
        assert "decisions" not in schemas["InsightResponse"]["properties"]


@pytest.mark.parametrize("patch", [
    {"question": "   "}, {"question": "a" * 2001}, {"month": "2025-9"}, {"month": "0000-01"},
    {"month": "2025-09-01"}, {"compare_to": "2025-13"}, {"compare_to": "2025-09"},
    {"compare_to": "2025-10"}, {"cutoff": "2025-11-26T00:00:00"}, {"cutoff": "2025-02-30T00:00:00Z"},
    {"cutoff": 1000000000}, {"target": ENV | {"owner": "a/b"}}, {"target": ENV | {"number": "938"}},
    {"target": ENV | {"number": 0}}, {"target": ENV | {"extra": "private"}},
    {"model": "private"}, {"max_tool_calls": 100}, {"system": "private"},
])
def test_invalid_inputs_are_private(patch):
    with TestClient(main.app) as client:
        result = client.post("/insights", json=REQUEST | patch)
        assert result.status_code == 422 and "private" not in result.text


def test_month_and_target_authorization(monkeypatch):
    with hosted(monkeypatch, ABSTAIN, ABSTAIN) as (client, requests):
        assert client.get("/capabilities").json() == {"hosted_insights_available": True}
        assert not requests
        assert client.post("/insights", json=REQUEST | {"month": "2026-01"}).status_code == 404
        for target in (PET, ENV | {"owner": "someone"}, ENV | {"repository": "vscode"}):
            assert client.post("/insights", json=OCTOBER | {"target": target}).status_code == 422
        assert client.post("/insights", json=REQUEST | {"target": ENV}).status_code == 422
        assert not requests
        for body in [OCTOBER, REQUEST | {"month": "2025-11", "compare_to": "2025-10"}]:
            target = ENV if body == OCTOBER else {"owner": "microsoft", "repository": "vscode", "number": 248725}
            result = client.post("/insights", json=body | {"target": target})
            assert result.status_code == 200
            assert json.loads(requests[-1]["input"])["targets"][0]["target"] == target


def test_planning_comparison_and_telemetry(monkeypatch):
    plan = {"action": "tool", "name": "get_plan_context", "arguments": {"month": "2025-09"}}
    monkeypatch.setenv("PLANTRACE_OPENAI_MODEL", "gpt-5.4")
    monkeypatch.setenv("PLANTRACE_OPENAI_REASONING_EFFORT", "low")
    monkeypatch.setenv("PLANTRACE_MAX_TOOL_CALLS", "5")
    monkeypatch.setenv("PLANTRACE_MAX_MODEL_DECISIONS", "6")
    with hosted(monkeypatch, METRICS, plan, comparison()) as (client, requests):
        result = client.post("/insights", json=REQUEST)
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["scope"]["cutoff"] == "2025-11-26T00:00:00Z"
        first = json.loads(requests[0]["input"])
        assert first["question"] == REQUEST["question"].strip()
        assert first["remaining"]["tool_calls"] == first["remaining"]["model_decisions"] == 5
        assert all(r["store"] is False and r["parallel_tool_calls"] is False for r in requests)
        brief = body["brief"]
        assert brief["summary"]["confidence"]["label"] == "Established"
        assert brief["hypothesis"]["confidence"]["label"] == "Moderate"
        assert brief["hypothesis"]["confidence"]["counterevidence"] == ["E2"]
        assert [e["alias"] for e in body["evidence"]] == ["E1", "E3", "E2"]
        delta, intro, recurrence = body["evidence"]
        assert delta["values"]["baseline"]["checked_rows"] == 55
        assert delta["values"]["current"]["total_rows"] == 56
        assert intro["excerpt"]["start_line"] == 1 and intro["source_url"].endswith("/266653")
        assert recurrence["values"]["recurring_target_count"] == 46
        meta = body["metadata"]
        assert meta.pop("latency_ms") > 0
        assert meta == {"requested_model": "gpt-5.4", "reported_model": "mock-reported-model",
                        "reasoning_effort": "low", "tool_calls": 2, "model_decisions": 3,
                        "input_tokens": 300, "cached_input_tokens": 12, "output_tokens": 60, "reasoning_tokens": 21}
        trace = body["trace"]
        assert trace["resolution"] == "complete" and trace["termination_reason"] == "finished"
        assert trace["cited_aliases"] == ["E1", "E3", "E2"]
        assert trace["budget"]["max_tool_calls"] == 5
        steps = trace["steps"]
        assert [s["action"] for s in steps] == ["tool", "tool", "finish"]
        assert [s["remaining_model_decisions"] for s in steps] == [5, 4, 3]
        assert [s["remaining_tool_calls"] for s in steps] == [4, 3, 3]
        assert all(s["model_latency_ms"] > 0 for s in steps)
        assert all(s["tool_latency_ms"] > 0 for s in steps[:2])
        assert steps[-1]["tool_latency_ms"] is None and not steps[-1]["dispatched"]
        for key in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens"):
            assert sum(s[key] for s in steps) == meta[key]
        assert set(body) == {"termination_reason", "scope", "brief", "evidence", "metadata", "trace"}
        assert not any(key in result.text for key in ("content_hash", "parser_version", "instructions", "provider_request_id"))


def test_october_execution_history(monkeypatch):
    checklist = {"action": "tool", "name": "get_checklist_items", "arguments": {
        "month": "2025-10", "heading": "Python", "blocked": True, "limit": 10, "offset": 0,
    }}

    def history(target):
        return {"action": "tool", "name": "get_target_history",
                "arguments": {"target": target, "limit": 25, "offset": 0}}

    def finish(body):
        records = json.loads(body["input"])["evidence"]
        merge = next(k for k, e in records.items() if e["type"] == "merged" and e["target"].endswith("#263"))
        note = next(k for k, e in records.items() if e["type"] == "commented" and e["target"].endswith("#938"))
        return response(body, {
            "resolution": "partial",
            "summary": claim("The replacement merged. Deployment is unverified.", [merge], 5,
                             "The PR timeline records integration."),
            "observations": [{"text": "The blocked item closed with PET work outstanding then.",
                              "citations": ["E1", note]}],
            "hypothesis": None, "recommended_actions": [], "limitations": ["Partial timelines."],
        }, usage=False)

    with hosted(monkeypatch, checklist, history(ENV), history(PET), history(PET | {"number": 263}), finish) as (client, _):
        result = client.post("/insights", json=OCTOBER)
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["brief"]["resolution"] == "partial" and body["brief"]["hypothesis"] is None
        merge, item, comment = body["evidence"]
        assert merge["source_url"].endswith("/pull/263") and merge["occurred_at"] == "2025-11-25T20:09:51Z"
        assert item["excerpt"]["start_line"] == 50 and item["linked_targets"] == [ENV]
        assert comment["source_url"].endswith("#issuecomment-3492360091")
        assert body["metadata"]["input_tokens"] is None and body["metadata"]["reasoning_tokens"] is None
        trace = body["trace"]
        assert trace["max_depth"] == 2 and trace["resolution"] == "partial"
        root, first, second, last, finish_step = trace["steps"]
        assert root["new_targets"] == [{"target": ENV, "depth": 0}]
        assert {"target": PET, "depth": 1} in first["new_targets"]
        assert second["new_targets"] == [{"target": PET | {"number": 263}, "depth": 2}]
        assert [s["target_depth"] for s in (first, second, last)] == [0, 1, 2]
        assert not last["new_targets"] and last["coverage"]["graph_depth_limit"]
        assert last["coverage"]["timeline"] == "partial" and last["outcome"] == "success"
        seen = set()
        for index, step in enumerate(trace["steps"], 1):
            assert step["index"] == index
            returned = set(step["returned_aliases"])
            assert returned - seen == set(step["new_aliases"])
            assert returned & seen == set(step["reused_aliases"])
            seen |= returned
        assert second["reused_aliases"] and last["reused_aliases"]
        assert len(seen) > len(trace["cited_aliases"]) == 3
        assert finish_step["input_tokens"] is None and finish_step["reasoning_tokens"] is None
        assert finish_step["evidence_bytes"] == last["evidence_bytes"] > first["evidence_bytes"] > 0
        assert comment["excerpt"] not in json.dumps(trace, ensure_ascii=False)


def test_missing_secret_keeps_metrics_available(monkeypatch):
    monkeypatch.setenv("PLANTRACE_HOSTED_ENABLED", "true")
    path = Mock()
    path.return_value.read_text.side_effect = PermissionError("private")
    monkeypatch.setattr(insights, "Path", path)
    with TestClient(main.app) as client:
        assert client.get("/capabilities").json() == {"hosted_insights_available": False}
        res = client.post("/insights", json=REQUEST)
        assert res.status_code == 503 and "private" not in res.text
        assert client.get("/metrics?month=2025-09").status_code == 200


def test_failed_corpus_load_releases_client(monkeypatch):
    http = enable(monkeypatch, AsyncMock())
    monkeypatch.setattr(insights, "load_corpus", AsyncMock(side_effect=RuntimeError("private")))
    with TestClient(main.app) as client:
        assert http.is_closed and client.post("/insights", json=REQUEST).status_code == 503
        assert client.get("/ready").status_code == 200
    assert main.app.state.pool.closed


@pytest.mark.parametrize("step,status", [
    (httpx.Response(400, json={"error": {"message": "private"}}), 502),
    (httpx.Response(403, text="private"), 502),
    (httpx.Response(429, text="private"), 503),
    (httpx.Response(503, text="private"), 503),
    (httpx.Response(504, text="private"), 504),
    (httpx.ReadTimeout("private"), 504),
    (httpx.ConnectError("private"), 503),
    (httpx.Response(200, json={"status": "private"}), 502),
    (ABSTAIN | {"summary": {"text": "private"}}, 502),
    (comparison(), 502),  # Valid structure, but no registered aliases.
])
def test_provider_failures_sanitized_and_capacity_released(monkeypatch, step, status):
    monkeypatch.setenv("PLANTRACE_INSIGHTS_CONCURRENCY", "1")
    with hosted(monkeypatch, step, ABSTAIN) as (client, requests):
        failed = client.post("/insights", json=REQUEST)
        assert failed.status_code == status and len(requests) == 1
        assert set(failed.json()) == {"detail", "termination_reason", "trace"} and "private" not in failed.text
        assert failed.json()["termination_reason"] in ("model_error", "invalid_decision")
        success = client.post("/insights", json=REQUEST)
        assert success.status_code == 200 and len(requests) == 2
        assert success.json()["brief"] == ABSTAIN and not success.json()["evidence"]
        assert success.json()["metadata"]["model_decisions"] == 1
        failed_step, = failed.json()["trace"]["steps"]
        assert not failed_step["dispatched"] and failed_step["action"] in ("model_error", "invalid_decision")
        trace = success.json()["trace"]
        assert trace["steps"][0]["action"] == "abstain"
        assert trace["cited_aliases"] == [] and trace["resolution"] == "insufficient_evidence"


@pytest.mark.parametrize("budget,reason", [
    (ExecutionBudget(max_model_decisions=1), "model_decisions"),
    (ExecutionBudget(max_evidence_bytes=1), "evidence_bytes"),
    (ExecutionBudget(max_tool_calls=0), "tool_calls"),
])
def test_budget_exhaustion_returns_no_answer(monkeypatch, budget, reason):
    with hosted(monkeypatch) as (client, _):
        service = main.app.state.insights
        service.budget = budget
        # Script an out-of-contract attempt even when no provider tools are offered.
        adapter = AsyncMock(return_value=METRICS, decisions=[], reported_model=None)
        monkeypatch.setattr(insights, "OpenAIAdapter", Mock(return_value=adapter))
        result = client.post("/insights", json=REQUEST)
        assert result.status_code == 503 and reason == result.json()["termination_reason"]
        assert set(result.json()) == {"detail", "termination_reason", "trace"}
        step, = result.json()["trace"]["steps"]
        assert step["input_tokens"] is None
        assert step["dispatched"] == (reason != "tool_calls")
        if reason == "evidence_bytes":
            assert step["outcome"] == "budget_exhausted" and step["evidence_bytes"] == 0
            assert not step["new_aliases"]
        if reason == "tool_calls":
            assert step["tool"] == "get_metrics" and step["outcome"] is step["tool_latency_ms"] is None


def test_local_errors_are_sanitized(monkeypatch):
    with hosted(monkeypatch, METRICS, ABSTAIN) as (client, _):
        monkeypatch.setattr(main.app.state.pool, "connection", Mock(side_effect=RuntimeError("private SQL")))
        result = client.post("/insights", json=REQUEST)
        assert result.status_code == 503 and "private" not in result.text
        assert result.json()["trace"]["steps"][0]["outcome"] == "error"
        monkeypatch.setattr(insights, "resolve_evidence", Mock(side_effect=ValueError("private URL")))
        monkeypatch.setattr(insights, "OpenAIAdapter", Mock(return_value=AsyncMock(
            return_value={"action": "finish", "brief": ABSTAIN}, decisions=[], reported_model=None)))
        result = client.post("/insights", json=REQUEST)
        assert result.status_code == 500 and "private" not in result.text
        assert result.json()["trace"]["steps"][0]["action"] == "abstain"


def test_recovered_tool_failure_preserves_cited_partial_answer(monkeypatch):
    plan = {"action": "tool", "name": "get_plan_context", "arguments": {"month": "2025-09"}}
    brief = {
        "resolution": "partial",
        "summary": claim("Development time was limited.", ["E1"], 4, "The plan describes the schedule."),
        "observations": [{"text": "The plan lists one development week.", "citations": ["E1"]}],
        "hypothesis": None, "recommended_actions": [], "limitations": ["Completion counts unavailable."],
    }
    with hosted(monkeypatch, METRICS, plan, brief) as (client, requests):
        monkeypatch.setattr(main.app.state.pool, "connection", Mock(side_effect=RuntimeError("private SQL")))
        result = client.post("/insights", json=REQUEST)
        calls = json.loads(requests[-1]["input"])["tool_calls"]
        assert [call["outcome"] for call in calls] == ["error", "success"]
        assert result.status_code == 200 and "private" not in result.text
        failed, recovered, finish = result.json()["trace"]["steps"]
        assert failed["outcome"] == "error" and failed["new_aliases"] == []
        assert recovered["outcome"] == "success" and recovered["new_aliases"][0] == "E1"
        assert finish["action"] == "finish"
        assert result.json()["brief"]["resolution"] == "partial"
        assert [item["alias"] for item in result.json()["evidence"]] == ["E1"]


@asynccontextmanager
async def asynchronous_client(monkeypatch, handler):
    http = enable(monkeypatch, handler)
    async with main.app.router.lifespan_context(main.app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            yield client
    assert http.is_closed and main.app.state.pool.closed


def test_saturation_cancellation_and_deadline(monkeypatch):
    monkeypatch.setenv("PLANTRACE_INSIGHTS_CONCURRENCY", "1")
    monkeypatch.setenv("PLANTRACE_POOL_SIZE", "1")

    async def run():
        waiting = asyncio.Event()

        async def handle(request):
            body = json.loads(request.content)
            view = json.loads(body["input"])
            if view["question"] == "fast":
                return response(body, ABSTAIN)
            if not view["tool_calls"]:
                return response(body, METRICS)
            waiting.set()
            await asyncio.Event().wait()

        async with asynchronous_client(monkeypatch, handle) as client:
            service = main.app.state.insights
            task = asyncio.create_task(client.post("/insights", json=REQUEST))
            await asyncio.wait_for(waiting.wait(), 3)
            assert (await client.post("/insights", json=REQUEST)).status_code == 503
            for url in ("/health", "/ready", "/metrics?month=2025-09"):
                assert (await asyncio.wait_for(client.get(url), 2)).status_code == 200
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            service.budget = ExecutionBudget(deadline_seconds=0.1)
            assert (await client.post("/insights", json=REQUEST)).status_code == 504
            service.budget = ExecutionBudget()
            assert (await client.post("/insights", json=REQUEST | {"question": "fast"})).status_code == 200

    asyncio.run(run())


def test_concurrent_requests_isolate_registry_targets_and_telemetry(monkeypatch):
    load = AsyncMock(wraps=insights.load_corpus)
    monkeypatch.setattr(insights, "load_corpus", load)

    async def run():
        barrier = asyncio.Barrier(2)
        views = []

        async def handle(request):
            body = json.loads(request.content)
            view = json.loads(body["input"])
            month = view["scope"]["month"]
            views.append(view)
            if not view["tool_calls"]:
                await asyncio.wait_for(barrier.wait(), 3)
                return response(body, {"action": "tool", "name": "get_plan_context", "arguments": {"month": month}})
            brief = comparison()
            brief.update(hypothesis=None, summary=claim("A plan exists.", ["E1"], 5, "The introduction names it."),
                         observations=[{"text": "The month is documented.", "citations": ["E1"]}])
            return response(body, brief, usage=month == "2025-09")

        async with asynchronous_client(monkeypatch, handle) as client:
            results = await asyncio.gather(client.post("/insights", json=REQUEST),
                                           client.post("/insights", json=OCTOBER | {"target": ENV}))
            assert all(r.status_code == 200 for r in results)
            for result, month in zip(results, ("2025-09", "2025-10")):
                item, = result.json()["evidence"]
                assert item["month"] == month + "-01" and item["alias"] == "E1"
                trace = result.json()["trace"]
                assert trace["steps"][0]["arguments"] == {"month": month + "-01"}
                assert trace["max_depth"] == (None if month == "2025-09" else 0)
                assert trace["steps"][0]["new_aliases"][0] == "E1"
                meta = result.json()["metadata"]
                assert meta["model_decisions"] == 2 and meta["tool_calls"] == 1
                assert meta["input_tokens"] == (200 if month == "2025-09" else None)
            for view in views:
                targets = [entry["target"] for entry in view["targets"]]
                assert targets == ([ENV] if view["scope"]["month"] == "2025-10" else [])
                if not view["tool_calls"]:
                    assert view["evidence"] == {}
        load.assert_awaited_once()

    asyncio.run(run())


@pytest.mark.parametrize("field", ["max_tool_calls", "max_model_decisions", "insights_concurrency"])
def test_nonpositive_settings_rejected(field):
    with pytest.raises(ValidationError):
        Settings(**{field: 0})
