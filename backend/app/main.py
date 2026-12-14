from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from os import environ
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, ConfigDict

from backend.app.auth.lifecycle import auth_lifespan
from backend.app.auth.presentation import AVATAR_PATH, profiles_router
from backend.app.auth.presentation import router as auth_router
from backend.app.finance.presentation import router as finance_router
from backend.app.finance.websocket import finance_ws_lifespan
from backend.app.finance.websocket import router as finance_ws_router
from backend.app.quotes.lifecycle import start_quotes
from backend.app.quotes.presentation import router as quotes_router
from backend.app.shared.infrastructure.metrics import (
    READY,
    REGISTRY,
    can_scrape,
    observe_http,
)
from backend.app.shared.infrastructure.proxy import TrustedProxyScheme
from backend.app.shared.infrastructure.readiness import databases_ready


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with auth_lifespan(app), finance_ws_lifespan(app):
        await start_quotes(app)
        yield


app = FastAPI(title="Dormeow API", version="0.1.0", lifespan=lifespan)
app.middleware("http")(observe_http)
app.add_middleware(
    TrustedProxyScheme,
    peer=environ.get("DORMEOW_PROXY_PEER", ""),
    origin=environ.get("AUTH_ALLOWED_ORIGIN", ""),
)
app.include_router(auth_router)
app.include_router(profiles_router)
app.include_router(finance_router)
app.include_router(finance_ws_router)
app.include_router(quotes_router)
app.mount(
    AVATAR_PATH,
    StaticFiles(directory=Path(__file__).parent / "auth" / "avatars"),
    name="avatar-assets",
)


class Health(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "unavailable"]


@app.get(
    "/health",
    tags=["System"],
    operation_id="health",
    response_description="All three databases are available",
    responses={
        503: {"model": Health, "description": "Database readiness check failed"}
    },
)
def health(request: Request, response: Response) -> Health:
    """Check connectivity to the AUTH, FINANCE, and QUOTES databases."""
    if not is_ready(request):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return Health(status="unavailable")
    return Health(status="ok")


def is_ready(request: Request) -> bool:
    quotes = getattr(request.app.state, "quotes_service", None)
    return databases_ready() and (quotes is None or quotes.is_ready())


@app.get(
    "/metrics",
    tags=["System"],
    operation_id="metrics",
    response_class=PlainTextResponse,
    responses={404: {"description": "Metrics are private"}},
)
def metrics(request: Request) -> Response:
    if not can_scrape(request):
        raise HTTPException(status_code=404)
    READY.set(int(is_ready(request)))
    return Response(generate_latest(REGISTRY), headers={"Content-Type": CONTENT_TYPE_LATEST})
