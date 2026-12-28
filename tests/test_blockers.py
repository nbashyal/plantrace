"""Exercise real frozen planning data with GitHub traffic confined to MockTransport."""

import asyncio
from contextlib import contextmanager
from datetime import date
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app import github, main
from app.models.blockers import BlockedObservation
from app.models.evidence import WorkItemIdentity
from app.models.metrics import MonthlyMetrics
from app.services import blockers


OCTOBER = "/blockers/live?month=2025-10"
MARCH = "/blockers/live?month=2025-03"


def success(request, state="closed", pr=False):
    _, _, owner, repo, _, number = request.url.path.split("/")
    url = f"https://github.com/{owner}/{repo}/{'pull' if pr else 'issues'}/{number}"
    data = {"state": state, "number": int(number), "html_url": url, "body": "not public output"}
    if pr:
        data["pull_request"] = {"html_url": url}
    return httpx.Response(200, json=data)


@contextmanager
def api(monkeypatch, handler=success):
    calls = []

    def respond(request):
        assert request.method == "GET" and request.url.host == "api.github.com"
        assert request.url.scheme == "https" and not request.url.query
        calls.append(request)
        return handler(request)

    monkeypatch.setattr(main, "github_client", lambda: github.github_client(httpx.MockTransport(respond)))
    with TestClient(main.app) as client:
        yield client, calls
    assert main.app.state.github.http.is_closed


def test_october_plan_current_status_and_historical_isolation(monkeypatch):
    monkeypatch.setenv("PLANTRACE_POOL_SIZE", "1")

    def handle(request):
        assert "authorization" not in request.headers
        assert main.app.state.pool.get_stats()["pool_available"] == 1
        if request.url.path.endswith("/938"):
            return success(request, "open")
        return success(request, pr=request.url.path.endswith("/272892"))

    with api(monkeypatch, handle) as (client, calls):
        before = client.get("/metrics?month=2025-10").json()
        assert not calls
        response = client.get(OCTOBER)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        data = response.json()
        assert data["month"] == "2025-10-01"
        assert data["sources"][0]["source_url"] == before["metrics"]["sources"][0]["source_url"]
        assert data["sources"][0]["retrospective"]
        assert data["blocked_observations"] == before["metrics"]["blocked_rows"] == 4
        assert data["deferred_blocked_observations"] == 2
        assert data["unlinked_observations"] == 0
        assert data["distinct_targets"] == data["github_requests"] == len(calls) == 4
        assert [r["line_number"] for r in data["observations"]] == [50, 59, 147, 148]
        assert [r["deferred"] for r in data["observations"]] == [False, False, True, True]
        assert data["observations"][0]["linked_targets"] == [data["targets"][0]["target"]]
        assert {c.url.path for c in calls} == {
            "/repos/microsoft/vscode-python-environments/issues/938",
            *(f"/repos/microsoft/vscode/issues/{n}" for n in (272892, 251621, 248725)),
        }
        assert (data["open_targets"], data["closed_targets"], data["closed_fraction"]) == (1, 3, .75)
        assert data["targets"][0]["kind"] == "issue"
        assert data["targets"][1]["kind"] == "pull_request"
        assert data["targets"][1]["source_url"] == "https://github.com/microsoft/vscode/pull/272892"
        assert all(t["retrieved_at"].endswith("Z") for t in data["targets"])
        assert "not public output" not in response.text
        assert client.get("/metrics?month=2025-10").json() == before
        assert client.get("/capabilities").json() == {"hosted_insights_available": False}


def test_multiple_links_and_missing_links(monkeypatch):
    with api(monkeypatch) as (client, calls):
        data = client.get("/blockers/live?month=2025-11").json()
        assert data["blocked_observations"] == 2
        assert len(data["observations"][0]["linked_targets"]) == 3
        assert len(calls) == data["distinct_targets"] == 4
        data = client.get("/blockers/live?month=2025-09").json()
        assert data["unlinked_observations"] == 1 and data["blocked_observations"] == 3
        assert data["observations"][1]["linked_targets"] == []
        assert data["observations"][1]["deferred"]
        assert data["distinct_targets"] == data["github_requests"] == 2


def test_empty_invalid_missing_and_no_caller_selected_targets(monkeypatch):
    with api(monkeypatch) as (client, calls):
        for query in ("", "month=0000-01", "month=2025-9", "month=2025-13", "month=2025-10-01",
                      "month=2025-10&url=https://example.invalid", "month=2025-10&target=private",
                      "month=2025-10&owner=other&repository=other&number=1"):
            response = client.get("/blockers/live?" + query)
            assert response.status_code == 422
            expected = ("Expected a valid reporting month" if query == "month=0000-01"
                        else "Provide only month in YYYY-MM format")
            assert response.json() == {"detail": expected}
        assert client.get("/blockers/live?month=2024-12").status_code == 404
        response = client.get("/blockers/live?month=2025-06")
        assert response.status_code == 200
        data = response.json()
        assert data["blocked_observations"] == data["distinct_targets"] == 0
        assert data["sources"] and data["targets"] == data["observations"] == []
        assert data["closed_fraction"] is None
        missing = MonthlyMetrics(month=date(2025, 10, 1), status="missing_extraction", sources=[])
        monkeypatch.setattr(blockers, "get_monthly_metrics", AsyncMock(return_value=missing))
        assert client.get(OCTOBER).status_code == 503
        assert not calls


@pytest.mark.parametrize("outcome, code, reason", [
    (httpx.Response(404), 502, "not_found"),
    (httpx.Response(401), 502, "access_denied"),
    (httpx.Response(403), 502, "access_denied"),
    (httpx.Response(403, headers={"X-RateLimit-Remaining": "0"}), 503, "rate_limited"),
    (httpx.Response(403, json={"message": "secondary rate limit"}), 503, "rate_limited"),
    (httpx.Response(429), 503, "rate_limited"),
    (httpx.Response(503, text="private"), 502, "upstream_error"),
    (httpx.Response(302, headers={"Location": "https://example.invalid"}), 502, "upstream_error"),
    (httpx.ConnectError("private"), 502, "upstream_error"),
    (httpx.ReadTimeout("private"), 504, "timeout"),
    (httpx.Response(200, text="private"), 502, "invalid_response"),
    (httpx.Response(200, json={"state": "unknown"}), 502, "invalid_response"),
    (httpx.Response(200, json={"number": 243072, "state": "open", "html_url": "https://example.invalid"}),
     502, "invalid_response"),
])
def test_all_failed_without_retries_or_leaks(monkeypatch, caplog, outcome, code, reason):
    secret = "test-only-credential"
    monkeypatch.setattr(github, "_TOKEN", Mock(read_text=Mock(return_value=secret + "\n")))

    def handle(request):
        assert request.headers["authorization"] == "Bearer " + secret
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    with api(monkeypatch, handle) as (client, calls):
        response = client.get(MARCH)
        assert response.status_code == code
        assert secret not in response.text + caplog.text and "private" not in response.text
        data = response.json()
        assert data["closed_fraction"] is None and data["unlinked_observations"] == 2
        assert data["unavailable_targets"] == len(calls) == 1
        assert data["targets"][0]["reason"] == reason
        assert data["targets"][0]["retrieved_at"] is None


def test_partial_failure_cache_expiration_and_recovery(monkeypatch):
    now = Mock(return_value=100.0)
    monkeypatch.setattr(github, "monotonic", now)

    def handle(request):
        if request.url.path.endswith("/938") and now() == 100:
            return httpx.Response(500)
        return success(request)

    with api(monkeypatch, handle) as (client, calls):
        partial = client.get(OCTOBER)
        assert partial.status_code == 200
        first = partial.json()
        assert first["closed_fraction"] == 1 and first["closed_targets"] == 3
        assert first["unavailable_targets"] == 1
        now.return_value += 1
        second = client.get(OCTOBER).json()
        assert second["github_requests"] == 1 and second["closed_targets"] == 4
        assert first["targets"][1:] == second["targets"][1:]
        cached = client.get(OCTOBER).json()
        assert cached["targets"] == second["targets"] and cached["github_requests"] == 0
        now.return_value += 300
        assert client.get(OCTOBER).json()["github_requests"] == 4
        assert len(calls) == 9


def test_deduplication_limits_concurrency_and_shared_requests():
    calls = []
    active = peak = 0

    async def handle(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        calls.append(request.url.path)
        await asyncio.sleep(.01)
        active -= 1
        return success(request)

    async def run():
        targets = [WorkItemIdentity(owner="microsoft", repository="vscode", number=n) for n in range(1, 8)]
        rows = [BlockedObservation(snapshot_id=1, line_number=i, description="Synthetic", checked=False,
                                   deferred=False, linked_targets=links)
                for i, links in enumerate([targets[:2], targets[:1], targets[2:]], 1)]
        async with github.github_client(httpx.MockTransport(handle)) as client:
            reports = await asyncio.gather(*(
                blockers.verify_blockers(client, date(2025, 9, 1), [], rows) for _ in range(2)
            ))
            assert len(calls) == len(set(calls)) == sum(r.github_requests for r in reports) == 5
            assert peak == 4
            for report in reports:
                assert report.blocked_observations == 3 and report.distinct_targets == 7
                assert report.skipped_targets == 2 and report.closed_targets == 5
                assert report.targets[-1].reason == "request_limit"
                assert report.observations[0].linked_targets[0] == report.observations[1].linked_targets[0]
            for repo in ("..", "vscode/../other", "other", "https://example.invalid"):
                status, started = await client.lookup(targets[0].model_copy(update={"repository": repo}))
                assert not started and status.reason == "invalid_target"

    asyncio.run(run())


def test_bounded_cache_and_cancellation_of_one_waiter(monkeypatch):
    monkeypatch.setattr(github, "_CACHE_SIZE", 1)

    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def handle(request):
            started.set()
            await release.wait()
            return success(request, "open")

        first = WorkItemIdentity(owner="microsoft", repository="vscode", number=1)
        second = first.model_copy(update={"number": 2})
        async with github.github_client(httpx.MockTransport(handle)) as client:
            waiter = asyncio.create_task(client.lookup(first))
            await asyncio.wait_for(started.wait(), timeout=2)
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            release.set()
            status, launched = await client.lookup(first)
            assert status.state == "open" and not launched
            assert (await client.lookup(second))[1]
            assert (await client.lookup(first))[1]  # Evicted despite an unexpired TTL.

    asyncio.run(run())
