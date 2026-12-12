from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Response, status
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict

from backend.app.auth.lifecycle import auth_lifespan
from backend.app.auth.presentation import AVATAR_PATH, profiles_router
from backend.app.auth.presentation import router as auth_router
from backend.app.finance.presentation import router as finance_router
from backend.app.shared.infrastructure.readiness import databases_ready

app = FastAPI(title="Dormeow API", version="0.1.0", lifespan=auth_lifespan)
app.include_router(auth_router)
app.include_router(profiles_router)
app.include_router(finance_router)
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
def health(response: Response) -> Health:
    """Check connectivity to the AUTH, FINANCE, and QUOTES databases."""
    if not databases_ready():
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return Health(status="unavailable")
    return Health(status="ok")
