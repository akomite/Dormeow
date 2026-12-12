import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from backend.app.finance import websocket
from backend.app.finance.connections import FinanceConnections, FinanceUpdate


def test_slow_tab_closes_at_outbox_limit_without_blocking_healthy_tab(
    monkeypatch,
) -> None:
    monkeypatch.setattr(websocket, "is_pair_member", lambda *_: True)

    async def scenario() -> None:
        actor, pair = uuid4(), uuid4()
        registry = FinanceConnections(lambda _: (actor,), outbox_limit=2)
        expiry = datetime.now(UTC) + timedelta(minutes=1)
        slow = registry.add(actor, "fixture-hash", expiry)
        healthy = registry.add(actor, "fixture-hash", expiry)
        socket = AsyncMock()
        sending = asyncio.Event()
        blocked = asyncio.Event()

        async def never_receive():
            await blocked.wait()

        async def blocked_send(_):
            sending.set()
            await blocked.wait()

        socket.receive.side_effect = never_receive
        socket.send_json.side_effect = blocked_send
        auth = Mock()
        auth.session_by_hash.return_value.account.id = actor
        task = asyncio.create_task(websocket.serve(socket, auth, slow))
        try:
            for version in range(1, 5):
                await asyncio.to_thread(registry.publish, pair, version)
                payload = await asyncio.wait_for(healthy.outbox.get(), 2)
                assert payload.version == version
                if version == 1:
                    await asyncio.wait_for(sending.wait(), 2)
            await asyncio.wait_for(task, 2)
            socket.close.assert_awaited_once_with(code=1013)
            assert healthy.close_requested.done() is False
        finally:
            await registry.shutdown()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_sender_rechecks_membership_and_serializes_large_version(monkeypatch) -> None:
    async def scenario() -> None:
        actor, stale_pair, valid_pair = uuid4(), uuid4(), uuid4()
        registry = FinanceConnections(lambda _: (actor,))
        connection = registry.add(
            actor, "fixture-hash", datetime.now(UTC) + timedelta(minutes=1)
        )
        socket = AsyncMock()
        sent = asyncio.Event()

        async def mark_sent(_):
            sent.set()

        socket.send_json.side_effect = mark_sent
        membership = Mock(
            side_effect=lambda pair, user: pair == valid_pair and user == actor
        )
        monkeypatch.setattr(websocket, "is_pair_member", membership)
        auth = Mock()
        auth.session_by_hash.return_value.account.id = actor
        task = asyncio.create_task(websocket.send(socket, auth, connection))
        try:
            connection.offer(FinanceUpdate(stale_pair, 1))
            connection.offer(FinanceUpdate(valid_pair, 2**63 - 1))
            await asyncio.wait_for(sent.wait(), 2)
            socket.send_json.assert_awaited_once_with(
                {
                    "type": "finance.updated",
                    "pair_id": str(valid_pair),
                    "version": "9223372036854775807",
                }
            )
            assert membership.call_count == auth.session_by_hash.call_count == 2
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await registry.shutdown()

    asyncio.run(scenario())


def test_idle_connection_closes_at_known_expiry_without_polling_delay() -> None:
    async def scenario() -> None:
        registry = FinanceConnections(lambda _: ())
        connection = registry.add(
            uuid4(), "fixture-hash", datetime.now(UTC) + timedelta(milliseconds=150)
        )
        socket = AsyncMock()
        blocked = asyncio.Event()
        socket.receive.side_effect = blocked.wait
        auth = Mock()
        auth.session_by_hash.return_value.account.id = connection.user_id
        try:
            await asyncio.wait_for(websocket.serve(socket, auth, connection), 2)
            socket.close.assert_awaited_once_with(code=4401)
        finally:
            await registry.shutdown()

    asyncio.run(scenario())
