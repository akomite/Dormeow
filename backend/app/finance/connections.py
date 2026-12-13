import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from anyio.to_thread import run_sync

from backend.app.shared.infrastructure.metrics import WS_MESSAGES

logger = logging.getLogger(__name__)
CHECK_INTERVAL = 5.0
OUTBOX_LIMIT = 100
PUBLISH_LIMIT = 1000


@dataclass(frozen=True)
class FinanceUpdate:
    pair_id: UUID
    version: int

    def payload(self) -> dict[str, str]:
        return {
            "type": "finance.updated",
            "pair_id": str(self.pair_id),
            "version": str(self.version),
        }


@dataclass(eq=False)
class Connection:
    user_id: UUID
    session_hash: str = field(repr=False)
    expires_at: datetime
    outbox: asyncio.Queue[FinanceUpdate] = field(repr=False)
    close_requested: asyncio.Future[int] = field(repr=False)

    def stop(self, code: int) -> None:
        if not self.close_requested.done():
            self.close_requested.set_result(code)

    def offer(self, event: FinanceUpdate) -> None:
        if self.close_requested.done():
            return
        try:
            self.outbox.put_nowait(event)
        except asyncio.QueueFull:
            WS_MESSAGES.labels("outbox_full").inc()
            self.stop(1013)


class FinanceConnections:
    """The connection registry belongs to one event loop and one worker."""

    def __init__(
        self,
        members: Callable[[UUID], tuple[UUID, ...]],
        *,
        outbox_limit: int = OUTBOX_LIMIT,
    ) -> None:
        self.loop = asyncio.get_running_loop()
        self.members = members
        self.outbox_limit = outbox_limit
        self.connections: dict[UUID, set[Connection]] = {}
        self.pending: asyncio.Queue[FinanceUpdate] = asyncio.Queue(
            maxsize=PUBLISH_LIMIT
        )
        self.stopping = False
        self.dispatcher = asyncio.create_task(self._dispatch())

    def add(self, user_id: UUID, session_hash: str, expires_at: datetime) -> Connection:
        connection = Connection(
            user_id,
            session_hash,
            expires_at,
            asyncio.Queue(maxsize=self.outbox_limit),
            self.loop.create_future(),
        )
        if self.stopping:
            connection.stop(1012)
        else:
            self.connections.setdefault(user_id, set()).add(connection)
        return connection

    def remove(self, connection: Connection) -> None:
        tabs = self.connections.get(connection.user_id)
        if tabs is not None:
            tabs.discard(connection)
            if not tabs:
                del self.connections[connection.user_id]

    def publish(self, pair_id: UUID, version: int) -> None:
        # This callback is called on a FINANCE worker thread after commit.
        self.loop.call_soon_threadsafe(self._offer, FinanceUpdate(pair_id, version))

    def _offer(self, event: FinanceUpdate) -> None:
        if self.stopping or not self.connections:
            return
        try:
            self.pending.put_nowait(event)
        except asyncio.QueueFull:
            WS_MESSAGES.labels("publish_full").inc()
            logger.warning("Finance WebSocket publication queue full")

    async def _dispatch(self) -> None:
        while True:
            event = await self.pending.get()
            try:
                members = await run_sync(self.members, event.pair_id)
            except Exception:
                WS_MESSAGES.labels("routing_error").inc()
                logger.error("Finance WebSocket routing lookup failed")
                continue
            for user in members:
                for connection in self.connections.get(user, ()):
                    connection.offer(event)

    async def shutdown(self) -> None:
        self.stopping = True
        for tabs in self.connections.values():
            for connection in tabs:
                connection.stop(1012)
        self.dispatcher.cancel()
        await asyncio.gather(self.dispatcher, return_exceptions=True)
