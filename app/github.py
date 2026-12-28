"""Bounded, read-only lookups of issue and PR state for the frozen planning corpus."""

import asyncio
import re
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Literal

import httpx
from pydantic import BaseModel

from app.models.blockers import TargetStatus
from app.models.evidence import WorkItemIdentity


# The only public repositories linked from blocked rows in this baseline.
_REPOS = {"vscode", "vscode-docs", "vscode-python-environments"}
_TOKEN = Path("/run/secrets/github_token")
_CACHE_SIZE = 64
_TTL = 300


class _Issue(BaseModel, strict=True):
    number: int
    state: Literal["open", "closed"]
    html_url: str
    pull_request: dict | None = None


def _headers() -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "PlanTrace"}
    try:
        token = _TOKEN.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return headers
    except (OSError, UnicodeError):
        raise RuntimeError("Cannot read GitHub credential") from None
    if not re.fullmatch(r"[A-Za-z0-9_-]+", token):
        raise RuntimeError("Invalid GitHub credential")
    headers["Authorization"] = f"Bearer {token}"
    return headers


@asynccontextmanager
async def github_client(transport: httpx.AsyncBaseTransport | None = None):
    async with httpx.AsyncClient(
        base_url="https://api.github.com", headers=await asyncio.to_thread(_headers),
        timeout=5, follow_redirects=False, trust_env=False, transport=transport,
    ) as http:
        client = GitHubClient(http)
        try:
            yield client
        finally:
            await asyncio.gather(*client.pending.values(), return_exceptions=True)


class GitHubClient:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self._slots = asyncio.Semaphore(4)
        self._cache: dict[WorkItemIdentity, tuple[float, TargetStatus]] = {}
        self.pending: dict[WorkItemIdentity, asyncio.Task[TargetStatus]] = {}

    async def lookup(self, target: WorkItemIdentity) -> tuple[TargetStatus, bool]:
        """Return the status and whether this caller initiated the HTTP request."""
        if target.owner != "microsoft" or target.repository not in _REPOS or target.number < 1:
            return TargetStatus(target=target, state="unavailable", reason="invalid_target"), False
        cached = self._cache.get(target)
        if cached and cached[0] > monotonic():
            return cached[1], False

        # No await between inspection and insertion. One cancelled waiter cannot cancel shared work.
        task = self.pending.get(target)
        started = task is None
        if task is None:
            task = asyncio.create_task(self._fetch(target))
            self.pending[target] = task
            task.add_done_callback(lambda _: self.pending.pop(target))
        return await asyncio.shield(task), started

    async def _fetch(self, target: WorkItemIdentity) -> TargetStatus:
        repo = f"{target.owner}/{target.repository}"
        path = f"{repo}/issues/{target.number}"
        try:
            async with self._slots, asyncio.timeout(6):
                response = await self.http.get(f"/repos/{path}")
            if response.status_code == 200:
                issue = _Issue.model_validate_json(response.content)
                pr = issue.pull_request is not None
                url = f"https://github.com/{repo}/{'pull' if pr else 'issues'}/{target.number}"
                if issue.number != target.number or issue.html_url.lower() != url:
                    raise ValueError("Mismatched GitHub identity")
                status = TargetStatus(
                    target=target, state=issue.state, kind="pull_request" if pr else "issue",
                    source_url=url, retrieved_at=datetime.now(UTC),
                )
                self._cache.pop(target, None)
                if len(self._cache) >= _CACHE_SIZE:
                    self._cache.pop(next(iter(self._cache)))
                self._cache[target] = monotonic() + _TTL, status
                return status
            code = response.status_code
            if code == 429 or (code == 403 and (
                response.headers.get("x-ratelimit-remaining") == "0"
                or "retry-after" in response.headers or b"rate limit" in response.content.lower()
            )):
                reason = "rate_limited"
            elif code in (404, 410):
                reason = "not_found"
            elif code in (401, 403):
                reason = "access_denied"
            else:
                reason = "upstream_error"
        except (TimeoutError, httpx.TimeoutException):
            reason = "timeout"
        except httpx.HTTPError:
            reason = "upstream_error"
        except ValueError:
            reason = "invalid_response"
        return TargetStatus(target=target, state="unavailable", reason=reason,
                            source_url=f"https://github.com/{path}")
