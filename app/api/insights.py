"""HTTP boundary for an explicitly enabled hosted investigation."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, computed_field, field_validator

from app.agent.tools import Month, Target
from app.agent.trace import InvestigationTrace
from app.models.citations import ResolvedEvidence
from app.models.insights import AssessedClaim, ConfidenceAssessment, ManagerBrief
from app.models.investigation import InvestigationScope, TerminationReason
from app.services.insights import (
    CapacityExceeded, EvidenceResolutionError, ExecutionMetadata, InsightsService, InvestigationResult,
)

router = APIRouter()


class InsightRequest(BaseModel, extra="forbid"):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    month: Month
    compare_to: Month | None = Field(None, description="Earlier reporting month in YYYY-MM format.")
    cutoff: AwareDatetime = Field(description="Exclusive execution cutoff with Z or numeric UTC offset.")
    target: Target | None = Field(None, description="Direct checklist link in either requested plan.")

    @field_validator("cutoff", mode="before")
    @classmethod
    def require_timestamp(cls, value):
        # Exclude Unix timestamps and numeric strings accepted by Pydantic.
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("Expected an ISO timestamp with an offset")
        return value

    def scope(self) -> InvestigationScope:
        return InvestigationScope(
            month=date.fromisoformat(self.month + "-01"),
            compare_to=date.fromisoformat(self.compare_to + "-01") if self.compare_to else None,
            cutoff=self.cutoff, target=self.target.model_dump() if self.target else None,
        )


# Keep derived labels out of the model's strict input schema and the saved CLI format.
class PublicConfidence(ConfidenceAssessment):
    label = computed_field(ConfidenceAssessment.label)


class PublicClaim(AssessedClaim):
    confidence: PublicConfidence


class PublicBrief(ManagerBrief):
    summary: PublicClaim | None
    hypothesis: PublicClaim | None


class InsightResponse(BaseModel):
    termination_reason: Literal["finished"]
    scope: InvestigationScope
    brief: PublicBrief
    evidence: list[ResolvedEvidence]
    metadata: ExecutionMetadata
    trace: InvestigationTrace


class InsightError(BaseModel):
    detail: str
    termination_reason: TerminationReason | None = None
    trace: InvestigationTrace | None = None


def _failure(result: InvestigationResult) -> JSONResponse:
    reason = result.termination_reason
    last = result.decisions[-1] if result.decisions else None
    if reason == "deadline" or (last and (last.error == "timeout" or last.http_status in (408, 504))):
        status, detail = 504, "Investigation timed out"
    elif reason in ("tool_calls", "model_decisions", "evidence_bytes"):
        status, detail = 503, "Investigation limit reached"
    elif reason == "model_error" and last and (
        last.error == "connection_error" or last.http_status == 429 or (last.http_status or 0) >= 500
    ):
        status, detail = 503, "Hosted inference unavailable"
    elif reason in ("model_error", "invalid_decision"):
        status, detail = 502, "Provider request failed or returned an invalid decision"
    else:
        status, detail = 503, "Investigation dependency unavailable"
    error = InsightError(detail=detail, termination_reason=reason, trace=result.trace)
    return JSONResponse(error.model_dump(mode="json"), status_code=status)


@router.post("/insights", response_model=InsightResponse, responses={
    404: {"model": InsightError, "description": "Reporting plan not found."},
    422: {"model": InsightError, "description": "Invalid question, period, cutoff or target scope."},
    500: {"model": InsightError, "description": "Internal investigation failure."},
    502: {"model": InsightError, "description": "Provider rejection or invalid decision."},
    503: {"model": InsightError, "description": "Unavailable, saturated or allowance exhausted."},
    504: {"model": InsightError, "description": "Investigation or provider timeout."},
})
async def post_insights(request: Request, body: InsightRequest) -> InsightResponse | JSONResponse:
    """Investigate a reporting period. Partial answers and explicit abstentions are successful results."""
    try:
        scope = body.scope()
    except (ValueError, OverflowError):
        raise HTTPException(422, "Invalid month, comparison order or cutoff") from None
    service: InsightsService | None = request.app.state.insights
    if service is None:
        raise HTTPException(503, "Hosted insights disabled or unavailable")
    try:
        service.validate_public_scope(scope)
    except LookupError:
        raise HTTPException(404, "Planning month not found") from None
    except ValueError:
        raise HTTPException(422, "Target must be linked from a requested plan") from None

    try:
        result = await service.investigate(body.question, scope)
    except CapacityExceeded:
        raise HTTPException(503, "Investigation capacity exhausted") from None
    except EvidenceResolutionError as exc:
        error = InsightError(detail="Investigation failed", trace=exc.trace)
        return JSONResponse(error.model_dump(mode="json", exclude={"termination_reason"}), status_code=500)
    except Exception:
        raise HTTPException(500, "Investigation failed") from None
    if result.termination_reason != "finished" or result.brief is None:
        return _failure(result)
    # An alternative retrieval can still support a cited brief after a tool failure.
    if not result.evidence and any(call.outcome == "error" for call in result.calls):
        return _failure(result)
    return InsightResponse.model_validate(result, from_attributes=True)
