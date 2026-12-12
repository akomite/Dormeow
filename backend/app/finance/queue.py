import asyncio
import heapq
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import count
from time import perf_counter
from typing import Any
from unicodedata import normalize
from uuid import UUID

from anyio.to_thread import run_sync

COLLECTION_WINDOW = 0.020


def name_key(name: str) -> tuple[int, ...]:
    # Place ё after е, independent of OS locale and database collation.
    return tuple(
        2 * ord("е") + 1 if char == "ё" else 2 * ord(char)
        for char in normalize("NFC", name).casefold()
    )


@dataclass(order=True)
class Waiting:
    priority: tuple[tuple[int, ...], str, int]
    command: Callable[[], Any] = field(compare=False)
    result: asyncio.Future = field(compare=False)


class PairQueue:
    def __init__(self) -> None:
        self.waiting: dict[tuple[UUID, UUID], list[Waiting]] = {}
        self.workers: set[asyncio.Task] = set()
        self.sequence = count()

    async def submit[T](
        self, pair: tuple[UUID, UUID], name: str, login: str, command: Callable[[], T]
    ) -> T:
        result = asyncio.get_running_loop().create_future()
        # Observe the exception even if the HTTP requester disconnects.
        result.add_done_callback(
            lambda future: future.exception() if not future.cancelled() else None
        )
        item = Waiting((name_key(name), login, next(self.sequence)), command, result)
        waiting = self.waiting.get(pair)
        if waiting is None:
            self.waiting[pair] = [item]
            worker = asyncio.create_task(
                self._dispatch(pair, perf_counter() + COLLECTION_WINDOW)
            )
            self.workers.add(worker)
            worker.add_done_callback(self.workers.discard)
        else:
            heapq.heappush(waiting, item)
        return await asyncio.shield(result)

    async def _dispatch(self, pair: tuple[UUID, UUID], deadline: float) -> None:
        # Timer resolution varies across event loops. Dispatch only after the deadline.
        while (remaining := deadline - perf_counter()) > 0:
            await asyncio.sleep(remaining)
        waiting = self.waiting[pair]
        while waiting:
            item = heapq.heappop(waiting)
            try:
                result = await run_sync(item.command)
            except Exception as error:
                item.result.set_exception(error)
            else:
                item.result.set_result(result)
        del self.waiting[pair]
