import logging
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import blockers, health, insights, metrics
from app.config import Settings
from app.db import create_pool
from app.github import github_client
from app.services.insights import InsightsService, provider_client


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()
    async with create_pool(settings) as pool, github_client() as github, AsyncExitStack() as hosted:
        app.state.pool = pool
        app.state.github = github
        app.state.insights = None
        if settings.hosted_enabled:
            try:
                client = await hosted.enter_async_context(await provider_client())
                app.state.insights = await InsightsService.create(pool, client, settings)
            except Exception:
                await hosted.aclose()
                logging.getLogger(__name__).warning("Hosted insights unavailable at startup")
        try:
            yield
        finally:
            app.state.insights = None


app = FastAPI(title="PlanTrace", lifespan=lifespan)
app.include_router(health.router)
app.include_router(metrics.router)
app.include_router(blockers.router)
app.include_router(insights.router)

dashboard = Path(__file__).resolve().parent.parent / "frontend" / "dist"
app.mount("/assets", StaticFiles(directory=dashboard / "assets", check_dir=False), name="assets")


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(dashboard / "index.html", headers={"Cache-Control": "no-cache"})


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Do not echo question text or unexpected fields from invalid investigation requests.
    if request.scope.get("endpoint") is blockers.live_blockers:
        return JSONResponse({"detail": "Provide only month in YYYY-MM format"}, status_code=422)
    if request.scope.get("endpoint") is insights.post_insights:
        return JSONResponse({"detail": "Invalid insights request"}, status_code=422)
    return await request_validation_exception_handler(request, exc)
