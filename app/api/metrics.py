from datetime import date
from typing import Annotated

import psycopg
from fastapi import APIRouter, HTTPException, Query, Request
from psycopg_pool import AsyncConnectionPool

from app.models.metrics import MetricsResponse, MetricsWithTargets
from app.services import analytics

router = APIRouter()
_MONTH = r"^[0-9]{4}-(0[1-9]|1[0-2])$"


@router.get(
    "/metrics",
    responses={
        404: {"description": "No planning document for the requested month."},
        422: {"description": "Invalid parameters or comparison month order."},
        503: {"description": "Database or current checklist extraction unavailable."},
    },
)
async def get_metrics(
    request: Request,
    month: Annotated[str, Query(pattern=_MONTH, description="Reporting month (YYYY-MM).")],
    compare_to: Annotated[
        str | None, Query(pattern=_MONTH, description="Earlier baseline month (YYYY-MM).")
    ] = None,
    include_targets: Annotated[
        bool, Query(description="Include recurring target identities and source lines in both plans.")
    ] = False,
) -> MetricsWithTargets | MetricsResponse:
    """Return microsoft/vscode checklist metrics and target recurrence.

    Recurrence always uses the previous calendar month, independent of compare_to.
    Missing historical coverage returns 200 with explicit statuses and null values.
    Without compare_to, comparison is null.
    """
    try:
        current = date.fromisoformat(f"{month}-01")
        baseline = date.fromisoformat(f"{compare_to}-01") if compare_to else None
    except ValueError:
        raise HTTPException(422, "Expected a valid calendar month in YYYY-MM format") from None
    if baseline is not None and baseline >= current:
        raise HTTPException(422, "compare_to must precede month")

    pool: AsyncConnectionPool = request.app.state.pool
    try:
        async with pool.connection() as conn:
            comparison = None
            if baseline is None:
                metrics = await analytics.get_monthly_metrics(conn, current)
            else:
                comparison = await analytics.compare_periods(conn, baseline, current)
                metrics = comparison.current

            if metrics.status == "missing_plan":
                raise HTTPException(404, "Planning month not found")
            if metrics.status == "missing_extraction":
                raise HTTPException(503, "Current planning data unavailable")
            recurrence = await analytics.get_recurring_targets(conn, current)
    except (psycopg.Error, TimeoutError):
        raise HTTPException(503, "Database unavailable") from None

    # Pydantic serializes only the fields declared by each response model.
    response = MetricsWithTargets if include_targets else MetricsResponse
    return response(metrics=metrics, recurrence=recurrence, comparison=comparison)
