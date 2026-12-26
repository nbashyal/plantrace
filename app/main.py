from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import health, metrics
from app.config import Settings
from app.db import create_pool


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with create_pool(Settings()) as pool:
        app.state.pool = pool
        yield


app = FastAPI(title="PlanTrace", lifespan=lifespan)
app.include_router(health.router)
app.include_router(metrics.router)
