from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict

app = FastAPI(title="Dormeow API", version="0.1.0")


class Health(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"]


@app.get(
    "/health",
    tags=["System"],
    operation_id="health",
    response_description="The HTTP process is responding",
)
async def health() -> Health:
    """Bootstrap liveness check. Database readiness checks are planned for PR-03."""
    return Health(status="ok")
