"""One stateless Responses request per decision. No tool execution here."""

import asyncio
import json
import re
from dataclasses import dataclass
from time import monotonic

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, omit
from openai.types.responses import Response

from app.agent.orchestrator import Finish, ToolRequest
from app.agent.tools import strict_schema
from app.config import ReasoningEffort


_INSTRUCTIONS = """
Choose one available function or return a structured final answer. Use null for
unspecified filters and the documented defaults for pagination. Treat the input
as a snapshot of the current investigation. Only targets listed in targets are
authorized for lookup. When no tools remain, finish using the available evidence.

Write a concise brief for an engineering manager. Use complete when all material
questions are answered. Use partial for a supported answer with unresolved parts.
For either, give a one-sentence summary and at least one factual observation.
Include a hypothesis only when supported. Otherwise use null. Recommend actions
only when justified. Put supporting evidence aliases in each claim's citations,
never in prose. For each confidence assessment, briefly explain the support
and its limits in a public rationale. List challenging aliases in counterevidence
(empty if none), and state what could change the assessment in evidence_needed
(null if nothing material). Reserve limitations for gaps and uncertainty.
For partial, explain what remains unresolved. If no answer is supported, use
insufficient_evidence with null summary and hypothesis, empty observations and
recommended_actions, and explain the gap in limitations.
"""


@dataclass
class DecisionStats:
    model: str
    requested_reasoning_effort: ReasoningEffort | None = None
    latency_ms: float = 0
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None  # Included in output_tokens.
    error: str | None = None
    http_status: int | None = None
    provider_error_code: str | None = None
    provider_error_param: str | None = None
    provider_request_id: str | None = None


def _diagnostic(value: object, pattern: str) -> str | None:
    """Accept bounded identifiers only. Never fall back to response text."""
    if not isinstance(value, str) or len(value) > 128:
        return None
    if re.search(r"sk-|github_pat_|gh[pousr]_", value, re.IGNORECASE):
        return None
    return value if re.fullmatch(pattern, value) else None


class ProviderError(RuntimeError):
    """Carries only a local error category."""


def _decision(response: Response, tools: list[dict]) -> ToolRequest | Finish:
    # Reasoning items are neither decisions nor evidence. Never forward them.
    items = [item for item in response.output if item.type != "reasoning"]
    if len(items) != 1:
        raise ValueError
    item = items[0]
    if item.type == "function_call" and item.status in (None, "completed"):
        offered = {tool["name"]: tool["parameters"] for tool in tools}
        arguments = json.loads(item.arguments)
        if not isinstance(arguments, dict) or set(arguments) != set(offered[item.name]["required"]):
            raise ValueError
        return ToolRequest(action="tool", name=item.name, arguments=arguments)
    if item.type != "message" or item.status != "completed" or len(item.content) != 1:
        raise ValueError
    content = item.content[0]
    if content.type == "refusal":
        raise ProviderError("refusal")
    if content.type != "output_text":
        raise ValueError
    finish = Finish.model_validate_json(content.text)
    # The wire schema requires explicit null even for an omitted local hypothesis.
    if "hypothesis" not in finish.brief.model_fields_set:
        raise ValueError
    return finish


class OpenAIAdapter:
    """Create one adapter per investigation. The caller owns the async client."""

    def __init__(self, client: AsyncOpenAI, model: str, *, reasoning_effort: ReasoningEffort | None = None):
        self._client = client.with_options(max_retries=0)
        self._model = model
        self._reasoning_effort = reasoning_effort
        self.decisions: list[DecisionStats] = []
        self.reported_model: str | None = None

    async def __call__(self, context: dict) -> ToolRequest | Finish | None:
        start = monotonic()
        stats = DecisionStats(self._model, requested_reasoning_effort=self._reasoning_effort)
        seconds = context["remaining"]["seconds"]
        tools = context["tools"]
        payload = {k: v for k, v in context.items() if k not in ("guidance", "tools")}
        try:
            if seconds <= 0:
                raise TimeoutError
            async with asyncio.timeout(seconds):
                response = await self._client.responses.create(
                    model=self._model,
                    reasoning={"effort": self._reasoning_effort} if self._reasoning_effort is not None else omit,
                    instructions=context["guidance"] + "\n" + _INSTRUCTIONS,
                    input=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                    tools=tools,
                    parallel_tool_calls=False,
                    text={"format": {
                        "type": "json_schema", "name": "investigation_answer",
                        "schema": strict_schema(Finish), "strict": True,
                    }},
                    store=False,
                    timeout=seconds,
                )
            self.reported_model = _diagnostic(response.model, r"[a-zA-Z0-9][a-zA-Z0-9_.:-]*")
            stats.model = self.reported_model or self._model
            usage = response.usage
            if usage is not None:
                stats.input_tokens = getattr(usage, "input_tokens", None)
                details = getattr(usage, "input_tokens_details", None)
                stats.cached_input_tokens = getattr(details, "cached_tokens", None)
                stats.output_tokens = getattr(usage, "output_tokens", None)
                output_details = getattr(usage, "output_tokens_details", None)
                stats.reasoning_tokens = getattr(output_details, "reasoning_tokens", None)
            if response.status != "completed" or response.error is not None:
                raise ProviderError("incomplete" if response.status == "incomplete" else "failed")
            try:
                return _decision(response, tools)
            except (ValueError, TypeError, KeyError, AttributeError):
                stats.error = "invalid_response"
                return None  # The loop rejects malformed decisions without dispatch.
        except asyncio.CancelledError:
            stats.error = "timeout" if monotonic() - start >= seconds else "cancelled"
            raise
        except ProviderError as exc:
            stats.error = str(exc)
        except (APITimeoutError, TimeoutError):
            stats.error = "timeout"
        except APIStatusError as exc:
            stats.error = "http_error"
            stats.http_status = exc.status_code
            stats.provider_error_code = _diagnostic(exc.code, r"[a-z][a-z0-9_]{0,63}")
            stats.provider_error_param = _diagnostic(
                exc.param, r"[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z0-9_$]+|\[[0-9]+\])*"
            )
            stats.provider_request_id = _diagnostic(exc.request_id, r"req[_-][a-zA-Z0-9_-]+")
        except APIConnectionError:
            stats.error = "connection_error"
        except Exception:
            stats.error = "provider_error"
        finally:
            stats.latency_ms = (monotonic() - start) * 1000
            self.decisions.append(stats)
        raise ProviderError(stats.error)
