import asyncio
from datetime import UTC, datetime
from threading import Event
from time import perf_counter
from uuid import UUID, uuid4

import pytest

from backend.app.finance.cursors import Cursors
from backend.app.finance.domain import (
    BIGINT_MIN,
    Operation,
    Pair,
    canonical_pair,
    settlement_amount,
)
from backend.app.finance.queue import COLLECTION_WINDOW, PairQueue, name_key
from backend.app.shared.api_error import ApiError


def test_canonical_signs_and_settlement_overflow() -> None:
    a, b = UUID(int=1), UUID(int=2)
    pair = Pair(uuid4(), *canonical_pair(b, a), 7)
    assert pair.relative(a, 100) == 100
    assert pair.relative(b, 100) == -100
    assert settlement_amount(pair, b, 100, "7", "-100") == -100
    with pytest.raises(ApiError, match="VALIDATION_ERROR"):
        settlement_amount(pair, a, BIGINT_MIN, "7", str(BIGINT_MIN))
    with pytest.raises(ApiError, match="FINANCE_STATE_CHANGED") as error:
        settlement_amount(pair, b, 100, "6", "-100")
    assert error.value.details == {"current_version": "7", "current_balance": "-100"}


def test_operation_parties_describe_actual_direction() -> None:
    a, b = UUID(int=1), UUID(int=2)
    pair = Pair(uuid4(), a, b, 2)
    debt = Operation(
        uuid4(), pair.id, 1, "DEBT", a, 500, None, datetime.now(UTC), None, False
    )
    settlement = Operation(
        uuid4(), pair.id, 2, "SETTLEMENT", a, -500, None, datetime.now(UTC), None, False
    )
    assert debt.parties(pair) == settlement.parties(pair) == (b, a)


def test_cursor_is_signed_and_bound_to_owner_and_pair() -> None:
    cursors = Cursors(b"test-only")
    actor, pair = uuid4(), uuid4()
    token = cursors.encode(actor, pair, "7", 12)
    assert cursors.decode(token, actor, pair) == ("7", 12)
    for invalid, owner, target in (
        (token, uuid4(), pair),
        (token, actor, None),
        ("A" + token, actor, pair),
    ):
        with pytest.raises(ApiError, match="VALIDATION_ERROR"):
            cursors.decode(invalid, owner, target)


def test_queue_window_and_ties() -> None:
    async def scenario() -> None:
        queue = PairQueue()
        pair = (uuid4(), uuid4())
        order = []
        started = perf_counter()
        # All items are submitted before the first dispatch, in server arrival order.
        await asyncio.gather(
            queue.submit(
                pair, "Яна", "z", lambda: order.append(("yana", perf_counter()))
            ),
            queue.submit(
                pair, "аННа", "b", lambda: order.append(("anna-b", perf_counter()))
            ),
            queue.submit(
                pair, "АННА", "a", lambda: order.append(("anna-a1", perf_counter()))
            ),
            queue.submit(
                pair, "анна", "a", lambda: order.append(("anna-a2", perf_counter()))
            ),
        )
        assert [name for name, _ in order] == ["anna-a1", "anna-a2", "anna-b", "yana"]
        assert order[0][1] - started >= COLLECTION_WINDOW - 0.001
        assert name_key("Елена") < name_key("Ёлка") < name_key("Жанна")

    asyncio.run(scenario())


def test_started_work_is_not_interrupted_and_pairs_are_independent() -> None:
    async def scenario() -> None:
        queue = PairQueue()
        pair, other = (uuid4(), uuid4()), (uuid4(), uuid4())
        started, release = Event(), Event()
        order = []

        def first():
            started.set()
            assert release.wait(4)
            order.append("first-finished")

        task = asyncio.create_task(queue.submit(pair, "Яна", "z", first))
        assert await asyncio.to_thread(started.wait, 2)
        later = asyncio.create_task(
            queue.submit(pair, "Анна", "a", lambda: order.append("later"))
        )
        try:
            await asyncio.wait_for(
                queue.submit(other, "Лев", "l", lambda: order.append("independent")), 2
            )
            assert order == ["independent"]
        finally:
            release.set()
        await asyncio.gather(task, later)
        assert order == ["independent", "first-finished", "later"]

    asyncio.run(scenario())
