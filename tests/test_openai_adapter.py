"""Exercise the real async SDK over an in-process HTTP transport."""

import asyncio
import json
from dataclasses import asdict
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic import ValidationError

from app.agent import live
from app.agent.context import InvestigationState
from app.agent.openai_adapter import OpenAIAdapter, ProviderError
from app.agent.orchestrator import run_investigation
from app.agent.tools import ToolDispatcher, tool_definitions
from app.config import Settings
from app.models.evidence import Evidence, PlanSnapshot
from app.models.investigation import InvestigationScope
from app.services import insights
from app.services.evidence import EvidenceService
from app.services.search import SearchService


MODEL = "gpt-5.4-mini"
SUPPORT = {"score": 5, "rationale": "The plan names maintenance.", "counterevidence": [], "evidence_needed": None}
BRIEF = {
    "resolution": "complete",
    "summary": {"confidence": SUPPORT, "text": "September includes maintenance.", "citations": ["E1"]},
    "observations": [{"text": "The plan lists maintenance.", "citations": ["E1"]}],
    "hypothesis": None, "recommended_actions": [], "limitations": [],
}
FINISH = {"action": "finish", "brief": BRIEF}
ABSTAIN = {"action": "finish", "brief": {
    "resolution": "insufficient_evidence", "summary": None, "observations": [],
    "hypothesis": None, "recommended_actions": [], "limitations": ["No supporting records available."],
}}


def function(name="get_plan_context", arguments='{"month":"2025-09"}'):
    return {"type": "function_call", "id": "fc_1", "status": "completed",
            "call_id": "call_1", "name": name, "arguments": arguments}


def message(value):
    return {"type": "message", "role": "assistant", "id": "msg_1", "status": "completed",
            "content": [{"type": "output_text", "text": json.dumps(value), "annotations": []}]}


def response(*items, **fields):
    return httpx.Response(200, json={
        "id": "resp_1", "object": "response", "created_at": 1, "model": MODEL,
        "status": "completed", "output": list(items), "error": None, "usage": None, **fields,
    })


def execute(*responses, model=MODEL, reasoning_effort=None, target=None):
    requests = []
    script = iter(responses)

    async def handle(request):
        requests.append((request.url.path, json.loads(request.content), request.extensions["timeout"]))
        reply = next(script)
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def run():
        now = datetime(2025, 10, 1, tzinfo=UTC)
        scope = InvestigationScope(month=date(2025, 9, 1), cutoff=now, target=target)
        source = PlanSnapshot(
            snapshot_id=1, reporting_period=scope.month, parser_version="test",
            source_url="https://github.com/microsoft/vscode/issues/1", content_hash="private-metadata",
            created_at=now, updated_at=now, observed_at=now,
        )
        docs = [Evidence(source_type="plan_intro", source=source, start_line=1, end_line=1,
                         retrieval_text="Maintenance is planned.")]
        state = InvestigationState("What is planned?", scope)
        dispatcher = ToolDispatcher(state, EvidenceService(docs), SearchService(docs), Mock())
        http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        async with AsyncOpenAI(api_key="offline", http_client=http) as client:
            adapter = OpenAIAdapter(client, model, reasoning_effort=reasoning_effort)
            await run_investigation(dispatcher, adapter)
        dispatcher.pool.connection.assert_not_called()
        return state, adapter.decisions, requests

    return asyncio.run(run())


def assert_strict(schema):
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    assert all("default" not in field for field in schema["properties"].values())
    for nested in schema.get("$defs", {}).values():
        assert_strict(nested)


def assert_no_ref_siblings(node):
    if isinstance(node, dict):
        if "$ref" in node:
            assert set(node) == {"$ref"}, node
        for value in node.values():
            assert_no_ref_siblings(value)
    elif isinstance(node, list):
        for item in node:
            assert_no_ref_siblings(item)


def test_serialized_target_state_separates_history_from_expansion():
    target = {"owner": "example", "repository": "project", "number": 7}
    _, _, requests = execute(response(message(ABSTAIN)), target=target)
    payload = json.loads(requests[0][1]["input"])
    assert payload["targets"] == [{
        "target": target, "history_authorized": True, "history_queried": False,
        "remaining_expansion_hops": 2,
    }]
    assert "Zero remaining_expansion_hops still permits authorized direct history" in payload["target_semantics"]
    assert "history_queried means attempted" in payload["target_semantics"]


def test_serialized_strict_schemas_have_no_ref_siblings():
    _, _, requests = execute(response(message(ABSTAIN)))
    body = requests[0][1]
    for tool in body["tools"]:
        assert_no_ref_siblings(tool["parameters"])
    assert_no_ref_siblings(body["text"]["format"]["schema"])


def test_serialized_brief_schema_requires_claim_citations_and_nullable_fields():
    _, _, requests = execute(response(message(ABSTAIN)))
    body = requests[0][1]
    schema = body["text"]["format"]["schema"]
    assert_strict(schema)
    assert set(schema["properties"]) == {"action", "brief"}
    assert schema["properties"]["brief"] == {"$ref": "#/$defs/ManagerBrief"}
    fields = schema["$defs"]["ManagerBrief"]["properties"]
    assert set(fields) == {
        "resolution", "summary", "observations", "hypothesis", "recommended_actions", "limitations",
    }
    assert fields["resolution"]["enum"] == ["complete", "partial", "insufficient_evidence"]
    claim = {"$ref": "#/$defs/CitedClaim"}
    for name in ("summary", "hypothesis"):
        assert fields[name]["anyOf"] == [{"$ref": "#/$defs/AssessedClaim"}, {"type": "null"}]
    for name in ("observations", "recommended_actions"):
        assert fields[name]["items"] == claim
    claim_fields = schema["$defs"]["CitedClaim"]["properties"]
    assert set(claim_fields) == {"text", "citations"}
    assert claim_fields["citations"]["minItems"] == 1
    assert claim_fields["citations"]["items"]["pattern"] == "^E[1-9][0-9]*$"
    assert "never in prose" in body["instructions"]


def test_tool_documentation_reaches_responses_request():
    _, _, requests = execute(response(message(ABSTAIN)))
    tools = {tool["name"]: tool for tool in requests[0][1]["tools"]}
    expected = {
        "get_metrics": ("recurrence", "prior calendar month", "delivery"),
        "get_plan_context": ("introduction", "empty sections", "Excludes checklist"),
        "get_checklist_items": ("source order", "AND", "authorize"),
        "get_target_history": ("authorized identity from targets", "before cutoff", "neighbors", "partial"),
        "search_evidence": ("BM25", "explicit links", "before cutoff"),
    }
    assert tools.keys() == expected.keys()
    for name, terms in expected.items():
        assert all(term in tools[name]["description"] for term in terms)
        schema = tools[name]["parameters"]
        assert_strict(schema)
        for obj in (schema, *schema.get("$defs", {}).values()):
            for field in obj["properties"].values():
                assert set(field) == {"$ref"} or field.get("description", "").strip()

    fields = {name: tool["parameters"]["properties"] for name, tool in tools.items()}
    checklist = fields["get_checklist_items"]
    for name in ("checked", "deferred", "blocked"):
        assert {s["type"] for s in checklist[name]["anyOf"]} == {"boolean", "null"}
        assert "false" in checklist[name]["description"] and "null" in checklist[name]["description"]
    assert "Exact case-insensitive" in checklist["heading"]["description"]
    assert fields["get_target_history"]["target"] == {"$ref": "#/$defs/Target"}
    for params in (checklist, fields["search_evidence"]):
        assert "authorized" in params["target"]["description"].lower()
    search = fields["search_evidence"]
    assert "lexical" in search["query"]["description"]
    assert "reporting month" in search["month"]["description"]
    sources = search["source_types"]["description"]
    assert "work_item" in sources and "comment" in sources and "entire request" in sources


def test_strict_pagination_preserves_descriptions_and_defaults():
    for tool in tool_definitions():
        fields = tool["parameters"]["properties"]
        if "limit" not in fields:
            continue
        search = tool["name"] == "search_evidence"
        default, maximum = (5, 20) if search else (10, 25)
        limit = fields["limit"]
        assert (limit["minimum"], limit["maximum"]) == (1, maximum)
        assert "Maximum" in limit["description"] and f"Default value is {default}." in limit["description"]
        if not search:
            offset = fields["offset"]
            assert offset["minimum"] == 0
            assert "skip" in offset["description"] and "Default value is 0." in offset["description"]


def test_native_call_then_structured_finish():
    usage = {
        "input_tokens": 110, "input_tokens_details": {"cached_tokens": 50},
        "output_tokens": 13, "output_tokens_details": {"reasoning_tokens": 2}, "total_tokens": 123,
    }
    reasoning = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "discard-me"}
    state, decisions, requests = execute(response(reasoning, function(), usage=usage), response(message(FINISH)))
    assert state.termination_reason == "finished" and state.citations == ("E1",)
    assert state.brief.model_dump(mode="json") == BRIEF
    assert len(state.tool_calls) == 1 and len(decisions) == len(requests) == 2
    first, second = decisions
    assert first.model == MODEL == Settings().openai_model
    assert (first.input_tokens, first.cached_input_tokens, first.output_tokens) == (110, 50, 13)
    assert first.reasoning_tokens == 2
    assert first.input_tokens + first.output_tokens == usage["total_tokens"]
    assert first.requested_reasoning_effort is second.requested_reasoning_effort is None
    assert second.input_tokens is second.cached_input_tokens is second.output_tokens is None
    assert second.reasoning_tokens is None
    assert all(d.error is None and d.latency_ms >= 0 for d in decisions)
    for path, body, timeout in requests:
        assert path == "/v1/responses" and body["model"] == MODEL
        assert "reasoning" not in body and "max_output_tokens" not in body
        assert body["parallel_tool_calls"] is False and body["store"] is False
        assert body["tools"] == tool_definitions()
        for tool in body["tools"]:
            assert tool["strict"] is True
            assert_strict(tool["parameters"])
        fmt = body["text"]["format"]
        assert fmt["type"] == "json_schema" and fmt["strict"] is True
        assert_strict(fmt["schema"])
        assert 0 < timeout["read"] <= json.loads(body["input"])["remaining"]["seconds"] <= 30
        assert "untrusted" in body["instructions"] and "What is planned?" not in body["instructions"]
        assert "discard-me" not in body["input"] and "private-metadata" not in body["input"]
    assert json.loads(requests[1][1]["input"])["evidence"]["E1"]["text"] == "Maintenance is planned."


@pytest.mark.parametrize("model", [MODEL, "gpt-5.4"])
@pytest.mark.parametrize("effort", ["none", "low", "medium", "high", "xhigh"])
def test_reasoning_effort_in_each_serialized_request(monkeypatch, model, effort):
    monkeypatch.setenv("PLANTRACE_OPENAI_MODEL", model)
    monkeypatch.setenv("PLANTRACE_OPENAI_REASONING_EFFORT", effort)
    settings = Settings()
    usage = {"input_tokens": 100, "output_tokens": 20, "output_tokens_details": {"reasoning_tokens": 0}}
    state, decisions, requests = execute(
        response(function(), usage=usage),
        response(message(FINISH), usage={"input_tokens": 120, "output_tokens": 30}),
        model=settings.openai_model, reasoning_effort=settings.openai_reasoning_effort,
    )
    assert state.termination_reason == "finished" and state.brief.resolution == "complete"
    assert len(requests) == len(decisions) == 2
    for (_, body, _), stats in zip(requests, decisions, strict=True):
        assert body["model"] == model
        assert body["reasoning"] == {"effort": effort}
        assert "max_output_tokens" not in body
        assert asdict(stats)["requested_reasoning_effort"] == effort
    assert decisions[0].reasoning_tokens == 0
    assert decisions[1].reasoning_tokens is None


def test_reasoning_effort_unset_and_invalid(monkeypatch):
    monkeypatch.delenv("PLANTRACE_OPENAI_REASONING_EFFORT", raising=False)
    assert Settings().openai_reasoning_effort is None
    monkeypatch.setenv("PLANTRACE_OPENAI_REASONING_EFFORT", "invalid")
    with pytest.raises(ValidationError):
        Settings()


def test_configured_model_and_explicit_abstention(monkeypatch):
    monkeypatch.setenv("PLANTRACE_OPENAI_MODEL", "test-model")
    state, decisions, requests = execute(response(message(ABSTAIN)), model=Settings().openai_model)
    assert requests[0][1]["model"] == "test-model" and decisions[0].model == MODEL
    assert state.termination_reason == "finished" and not state.tool_calls
    assert state.brief.model_dump(mode="json") == ABSTAIN["brief"] and not state.citations


def test_partial_provider_answer_is_a_successful_finish():
    partial = BRIEF | {"resolution": "partial", "limitations": ["Delivery is unverified."]}
    state, decisions, _ = execute(response(function()), response(message(FINISH | {"brief": partial})))
    assert state.termination_reason == "finished" and state.citations == ("E1",)
    assert state.brief.model_dump(mode="json") == partial
    assert all(d.error is None for d in decisions)


def test_application_controls_scope_and_last_decision():
    args = json.dumps({"target": {"owner": "microsoft", "repository": "vscode", "number": 1},
                       "limit": 10, "offset": 0})
    unauthorized = function("get_target_history", args)
    state, decisions, requests = execute(
        *(response(unauthorized) for _ in range(4)), response(message(ABSTAIN))
    )
    assert state.termination_reason == "finished" and len(decisions) == 5
    assert state.brief.resolution == "insufficient_evidence"
    assert [call.outcome for call in state.tool_calls] == ["unauthorized"] * 4
    assert requests[-1][1]["tools"] == []


def test_nullable_filters_preserve_false_and_use_local_validation():
    filters = {
        "month": "2025-09", "checked": False, "deferred": None, "blocked": None, "heading": None,
        "target": None, "limit": 10, "offset": 0,
    }
    state, _, _ = execute(
        response(function("get_checklist_items", json.dumps(filters))),
        response(function("get_checklist_items", json.dumps(filters | {"checked": "false"}))),
        response(message(ABSTAIN)),
    )
    first, invalid = state.tool_calls
    assert first.outcome == "empty" and first.arguments["checked"] is False
    assert "deferred" not in first.arguments and invalid.outcome == "invalid_arguments"


@pytest.mark.parametrize("items", [
    [], [function(), function()], [function(), message(FINISH)],
    [function(arguments="{")], [function(arguments="[]")],
    [function(arguments='{"month":"2025-09","cutoff":"2030-01-01"}')],
    [function(name="run_sql")], [message({"reason": "complete"})],
    [message({"action": "finish", "reason": "insufficient_evidence", "answer": "Unknown."})],
    [message(FINISH | {"citations": ["E1"]})],
    [message(FINISH | {"brief": {k: v for k, v in BRIEF.items() if k != "hypothesis"}})],
    [message(FINISH | {"brief": BRIEF | {"summary": {"text": "Unsupported."}}})],
    [message(FINISH | {"brief": BRIEF | {"hypothesis": {"text": "Maybe.", "citations": []}}})],
    [message(ABSTAIN | {"brief": ABSTAIN["brief"] | {"limitations": ["Unknown [E999]."]}})],
    [message({"action": "tool", "name": "get_plan_context", "arguments": {"month": "2025-09"}})],
])
def test_invalid_provider_output_never_dispatches(items):
    state, decisions, requests = execute(response(*items))
    assert state.termination_reason == "invalid_decision" and state.brief is None
    assert not state.tool_calls and decisions[0].error == "invalid_response" and len(requests) == 1


def test_unknown_citation_is_rejected_by_loop():
    state, _, _ = execute(response(message(FINISH)))
    assert state.termination_reason == "invalid_decision" and state.brief is None


@pytest.mark.parametrize("reply,category", [
    (httpx.ReadTimeout("sensitive"), "timeout"),
    (httpx.ConnectError("sensitive"), "connection_error"),
    (response(message(FINISH), status="incomplete"), "incomplete"),
    (response(status="failed", error={"code": "server_error", "message": "sensitive"}), "failed"),
    (response(message(FINISH) | {"content": [{"type": "refusal", "refusal": "sensitive"}]}), "refusal"),
])
def test_failures_are_sanitized(reply, category):
    state, decisions, requests = execute(reply)
    assert state.termination_reason == "model_error" and not state.tool_calls
    assert len(requests) == len(decisions) == 1 and decisions[0].error == category
    assert "sensitive" not in json.dumps(asdict(decisions[0]))


@pytest.mark.parametrize("status", [401, 429, 500])
def test_http_errors_have_no_hidden_retries(status):
    state, decisions, requests = execute(
        httpx.Response(status, json={"error": {"message": "sensitive"}}), reasoning_effort="low"
    )
    assert state.termination_reason == "model_error" and state.brief is None
    assert len(requests) == 1 and decisions[0].http_status == status
    assert decisions[0].error == "http_error"
    assert decisions[0].requested_reasoning_effort == "low"
    assert decisions[0].reasoning_tokens is None
    assert "sensitive" not in json.dumps(asdict(decisions[0]))


@pytest.mark.parametrize("status,code,param", [
    (400, "invalid_function_parameters", "tools[3].parameters"),
    (403, "permission_denied", None),
])
def test_http_diagnostics_only_keep_provider_identifiers(status, code, param):
    state, decisions, requests = execute(httpx.Response(
        status, headers={"x-request-id": "req_test-123", "x-private": "sensitive header"},
        json={"error": {"code": code, "param": param, "message": "sensitive evidence",
                        "type": "sensitive type"}, "extra": "sensitive body"},
    ))
    assert state.termination_reason == "model_error" and not state.tool_calls
    assert len(requests) == len(decisions) == 1
    stats = decisions[0]
    assert stats.error == "http_error" and stats.http_status == status
    assert stats.provider_error_code == code
    assert stats.provider_error_param == param
    assert stats.provider_request_id == "req_test-123"
    assert "sensitive" not in json.dumps(asdict(stats))


@pytest.mark.parametrize("reply", [
    httpx.Response(403, text="sensitive intermediary rejection"),
    httpx.Response(400, headers={"x-request-id": "req_" + "x" * 130}, json={
        "error": {"code": "sensitive text", "param": {"body": "sensitive evidence"}},
    }),
    httpx.Response(403, headers={"x-request-id": "req_sk-placeholder"}, json={
        "error": {"code": "sk-placeholder", "param": "https://example.org/sensitive"},
    }),
])
def test_untrusted_http_diagnostics_are_omitted(reply):
    state, decisions, requests = execute(reply)
    assert state.termination_reason == "model_error" and len(requests) == 1
    stats = decisions[0]
    assert stats.http_status == reply.status_code
    assert stats.provider_error_code is stats.provider_error_param is stats.provider_request_id is None
    assert "sensitive" not in json.dumps(asdict(stats))


def test_remaining_deadline_interrupts_stalled_provider():
    async def stalled(**kwargs):
        await asyncio.Event().wait()

    client = Mock()
    client.with_options.return_value.responses.create = AsyncMock(side_effect=stalled)
    adapter = OpenAIAdapter(client, MODEL)
    context = {"tools": [], "remaining": {"seconds": 0.05}, "guidance": "Test"}
    with pytest.raises(ProviderError, match="timeout"):
        asyncio.run(adapter(context))
    assert adapter.decisions[0].error == "timeout"
    with pytest.raises(ProviderError, match="timeout"):
        asyncio.run(adapter(context | {"remaining": {"seconds": 0}}))
    client.with_options.return_value.responses.create.assert_awaited_once()


def test_live_command_validates_scope_and_fails_closed_without_secret(monkeypatch, capsys):
    monkeypatch.setenv("QUESTION", "What is planned?")
    monkeypatch.setenv("MONTH", "2025-09")
    monkeypatch.setenv("CUTOFF", "2025-10-01")
    secret, client = Mock(), Mock()
    monkeypatch.setattr(insights, "Path", secret)
    monkeypatch.setattr(insights, "AsyncOpenAI", client)
    assert asyncio.run(live.main()) == 2
    secret.assert_not_called()
    monkeypatch.setenv("CUTOFF", "2025-10-01T00:00:00Z")
    secret.return_value.read_text.side_effect = PermissionError("sensitive")
    assert asyncio.run(live.main()) == 2
    secret.assert_called_once_with("/run/secrets/openai_api_key")
    client.assert_not_called()
    assert "sensitive" not in capsys.readouterr().err


def test_confidence_schema_and_distinct_assessments_through_sdk():
    hypothesis = {
        "text": "Maintenance may explain the schedule.", "citations": ["E1"],
        "confidence": {"score": 2, "rationale": "No explicit reason was recorded.",
                       "counterevidence": ["E1"], "evidence_needed": "Scheduling decision."},
    }
    brief = BRIEF | {"hypothesis": hypothesis}
    state, _, requests = execute(response(function()), response(message(FINISH | {"brief": brief})))
    assert state.brief.model_dump(mode="json") == brief
    assert state.brief.hypothesis.confidence.label == "Weak"
    schema = requests[0][1]["text"]["format"]["schema"]
    definitions = schema["$defs"]
    fields = definitions["ConfidenceAssessment"]["properties"]
    assert fields["score"]["minimum"] == 1 and fields["score"]["maximum"] == 5
    assert fields["evidence_needed"]["anyOf"][-1] == {"type": "null"}
    assert definitions["AssessedClaim"]["properties"]["confidence"] == {"$ref": "#/$defs/ConfidenceAssessment"}

    def check(node):
        if isinstance(node, dict):
            if "$ref" in node:
                assert node["$ref"] in {f"#/$defs/{name}" for name in definitions}
            assert not {"allOf", "oneOf", "not", "if", "then", "else", "const", "default"} & node.keys()
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for value in node:
                check(value)

    check(schema)


def test_provider_cannot_omit_nullable_assessment_field():
    support = {k: v for k, v in SUPPORT.items() if k != "evidence_needed"}
    brief = BRIEF | {"summary": BRIEF["summary"] | {"confidence": support}}
    state, stats, _ = execute(response(message(FINISH | {"brief": brief})))
    assert state.brief is None and stats[0].error == "invalid_response"
