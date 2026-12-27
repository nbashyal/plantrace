import asyncio

import psycopg
from fastapi import APIRouter, HTTPException, Request
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

router = APIRouter()


class Capabilities(BaseModel):
    hosted_insights_available: bool


@router.get("/capabilities")
async def capabilities(request: Request) -> Capabilities:
    """Report local initialization without contacting the hosted provider."""
    return Capabilities(hosted_insights_available=request.app.state.insights is not None)


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", responses={503: {"description": "Database unavailable"}})
async def ready(request: Request) -> dict[str, str]:
    pool: AsyncConnectionPool = request.app.state.pool
    try:
        async with asyncio.timeout(pool.timeout):
            async with pool.connection() as connection:
                await connection.execute("SELECT 1")
    except (psycopg.Error, TimeoutError):
        raise HTTPException(status_code=503, detail="Database unavailable") from None
    return {"status": "ready"}
