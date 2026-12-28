"""Verify bounded public lifecycle lookups without network access."""

import asyncio

import httpx
import pytest

from app import github
from app.models.evidence import WorkItemIdentity


def success(request, state="closed", pr=False):
    _, _, owner, repo, _, number = request.url.path.split("/")
    url = f"https://github.com/{owner}/{repo}/{'pull' if pr else 'issues'}/{number}"
    data = {"state": state, "number": int(number), "html_url": url, "body": "not public output"}
    if pr:
        data["pull_request"] = {"html_url": url}
    return httpx.Response(200, json=data)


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
