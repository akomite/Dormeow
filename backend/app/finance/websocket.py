import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime

from anyio.to_thread import run_sync
from fastapi import APIRouter, FastAPI, Response, WebSocket, WebSocketDisconnect

from backend.app.auth.application import AuthService
from backend.app.auth.csrf import SESSION_COOKIE
from backend.app.auth.presentation import Auth
from backend.app.finance.connections import (
    CHECK_INTERVAL,
    Connection,
    FinanceConnections,
)
from backend.app.finance.infrastructure import is_pair_member, notification_members
from backend.app.shared.api_error import ApiError
from backend.app.shared.infrastructure.metrics import WS_ACTIVE, WS_MESSAGES, WS_SEND

WS_PATH = "/ws/v1/finance"
router = APIRouter()
logger = logging.getLogger(__name__)


class StripFinanceWebSocketQuery(logging.Filter):
    """Uvicorn 0.40 logs handshake paths, including rejected URLs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                WS_PATH
                if isinstance(arg, str) and arg.startswith(f"{WS_PATH}?")
                else arg
                for arg in record.args
            )
        return True


@asynccontextmanager
async def finance_ws_lifespan(app: FastAPI) -> AsyncIterator[None]:
    connections = FinanceConnections(notification_members)
    app.state.finance_connections = connections
    redact = StripFinanceWebSocketQuery()
    loggers = [logging.getLogger(name) for name in ("uvicorn.error", "uvicorn.access")]
    for server_logger in loggers:
        server_logger.addFilter(redact)
    try:
        yield
    finally:
        await connections.shutdown()
        for server_logger in loggers:
            server_logger.removeFilter(redact)


def check_access(auth: AuthService, connection: Connection) -> None:
    if datetime.now(UTC) >= connection.expires_at:
        raise ApiError("AUTH_REQUIRED")
    session = auth.session_by_hash(connection.session_hash)
    if session.account.id != connection.user_id:
        raise ApiError("AUTH_REQUIRED")
    auth.require_complete(session)


async def receive(websocket: WebSocket) -> int | None:
    message = await websocket.receive()
    return None if message["type"] == "websocket.disconnect" else 1008


async def monitor(auth: AuthService, connection: Connection) -> None:
    while True:
        until_expiry = (connection.expires_at - datetime.now(UTC)).total_seconds()
        await asyncio.sleep(max(0, min(CHECK_INTERVAL, until_expiry)))
        await run_sync(check_access, auth, connection)


async def send(websocket: WebSocket, auth: AuthService, connection: Connection) -> None:
    while True:
        event = await connection.outbox.get()
        member = await run_sync(is_pair_member, event.pair_id, connection.user_id)
        await run_sync(check_access, auth, connection)
        if datetime.now(UTC) >= connection.expires_at:
            raise ApiError("AUTH_REQUIRED")
        if connection.close_requested.done():
            return
        if member:
            try:
                with WS_SEND.time():
                    await websocket.send_json(event.payload())
            except Exception:
                WS_MESSAGES.labels("send_error").inc()
                raise
            WS_MESSAGES.labels("sent").inc()


async def serve(
    websocket: WebSocket, auth: AuthService, connection: Connection
) -> None:
    tasks = [
        asyncio.create_task(receive(websocket)),
        asyncio.create_task(send(websocket, auth, connection)),
        asyncio.create_task(monitor(auth, connection)),
    ]
    try:
        done, _ = await asyncio.wait(
            [*tasks, connection.close_requested],
            return_when=asyncio.FIRST_COMPLETED,
        )
        if tasks[0] in done and tasks[0].result() is None:
            return
        if connection.close_requested in done:
            close_code = connection.close_requested.result()
        else:
            for task in tasks[1:]:
                if task in done:
                    task.result()
            close_code = tasks[0].result() if tasks[0] in done else 1011
    except ApiError as error:
        close_code = 4401 if error.code == "AUTH_REQUIRED" else 4403
    except (WebSocketDisconnect, OSError):
        return
    except Exception:
        logger.error("Finance WebSocket connection failed")
        close_code = 1011
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    with suppress(WebSocketDisconnect, OSError, TimeoutError):
        # ASGI close may itself wait for the network when a peer has stopped reading.
        async with asyncio.timeout(2):
            await websocket.close(code=close_code)


@router.websocket(WS_PATH)
async def finance_websocket(websocket: WebSocket, auth: Auth) -> None:
    settings = websocket.app.state.auth_settings
    try:
        settings.check_origin(websocket.headers.getlist("origin"))
        if websocket.scope["query_string"] or (
            settings.secure_cookies and websocket.url.scheme != "wss"
        ):
            raise ApiError("ACCESS_DENIED")
        session = await run_sync(auth.session, websocket.cookies.get(SESSION_COOKIE))
        auth.require_complete(session)
    except ApiError as error:
        status = 401 if error.code == "AUTH_REQUIRED" else 403
        await websocket.send_denial_response(
            Response(status_code=status, headers={"Cache-Control": "no-store"})
        )
        return
    except Exception:
        logger.error("Finance WebSocket handshake check failed")
        await websocket.send_denial_response(
            Response(status_code=503, headers={"Cache-Control": "no-store"})
        )
        return

    connections = websocket.app.state.finance_connections
    await websocket.accept()
    connection = connections.add(
        session.account.id, session.token_hash, session.expires_at
    )
    try:
        with WS_ACTIVE.track_inprogress():
            await serve(websocket, auth, connection)
    finally:
        connections.remove(connection)
