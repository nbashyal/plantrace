from datetime import date
from typing import Annotated

import psycopg
from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.models.blockers import LiveBlockers
from app.services.blockers import blocked_plan, verify_blockers

router = APIRouter()


class BlockerQuery(BaseModel, extra="forbid"):
    month: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")


@router.get("/blockers/live", responses={
    404: {"description": "Planning month not found."},
    502: {"model": LiveBlockers, "description": "No GitHub target could be verified."},
    503: {"description": "Planning data unavailable or GitHub rate limit reached."},
    504: {"model": LiveBlockers, "description": "All GitHub lookups timed out."},
})
async def live_blockers(
    request: Request, response: Response, query: Annotated[BlockerQuery, Query()],
) -> LiveBlockers:
    """Check current GitHub state for linked blockers. Partial coverage and empty plans return 200."""
    try:
        month = date.fromisoformat(query.month + "-01")
    except ValueError:
        raise HTTPException(422, "Expected a valid reporting month") from None
    try:
        async with request.app.state.pool.connection() as conn:
            sources, rows = await blocked_plan(conn, month)
    except LookupError:
        raise HTTPException(404, "Planning month not found") from None
    except (ValueError, psycopg.Error, TimeoutError):
        raise HTTPException(503, "Planning data unavailable") from None

    result = await verify_blockers(request.app.state.github, month, sources, rows)
    response.headers["Cache-Control"] = "no-store"
    if result.unavailable_targets and result.closed_fraction is None:
        reasons = {t.reason for t in result.targets if t.state == "unavailable"}
        if "rate_limited" in reasons:
            response.status_code = 503
        elif reasons == {"timeout"}:
            response.status_code = 504
        else:
            response.status_code = 502
    return result
