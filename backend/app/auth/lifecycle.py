import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from os import environ

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from backend.app.auth.csrf import AuthSettings
from backend.app.auth.infrastructure import get_auth_service
from backend.app.auth.rate_limit import RateLimiter

logger = logging.getLogger(__name__)


def clean_sessions() -> None:
    try:
        get_auth_service().cleanup_sessions()
    except Exception:
        logger.error("AUTH session cleanup failed")


@asynccontextmanager
async def auth_lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.auth_settings = AuthSettings.from_environment()
    app.state.auth_limits = RateLimiter()
    auth_enabled = bool(environ.get("AUTH_DB_PASSWORD"))
    if not auth_enabled and not environ.get("QUOTES_DB_PASSWORD"):
        yield
        return

    scheduler = BackgroundScheduler(timezone="Europe/Moscow")
    app.state.scheduler = scheduler
    if auth_enabled:
        await run_in_threadpool(get_auth_service)
        scheduler.add_job(
            clean_sessions, "interval", hours=1, next_run_time=datetime.now(UTC)
        )
    scheduler.start()
    try:
        yield
    finally:
        scheduler.shutdown(wait=True)
