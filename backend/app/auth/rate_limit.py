from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from math import ceil
from threading import Lock
from time import monotonic

from backend.app.auth.domain import AuthError


@dataclass(frozen=True)
class Limit:
    action: str
    subject: str
    attempts: int
    window: int


class RateLimited(AuthError):
    def __init__(self, retry_after: int) -> None:
        super().__init__("RATE_LIMITED")
        self.retry_after = retry_after


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self.clock = clock
        self.events: dict[Limit, deque[float]] = {}
        self.lock = Lock()
        self.sweep_at = 0.0

    def consume(self, *limits: Limit) -> float:
        with self.lock:
            now = self.clock()
            if now >= self.sweep_at:
                self.events = {
                    limit: times
                    for limit, times in self.events.items()
                    if times and times[-1] > now - limit.window
                }
                self.sweep_at = now + 60

            retry_after = 0.0
            for limit in limits:
                times = self.events.get(limit)
                if times is not None:
                    while times and times[0] <= now - limit.window:
                        times.popleft()
                    if len(times) >= limit.attempts:
                        retry_after = max(retry_after, times[0] + limit.window - now)

            if retry_after:
                raise RateLimited(ceil(retry_after))
            for limit in limits:
                self.events.setdefault(limit, deque()).append(now)
            return now

    @contextmanager
    def login_attempt(self, login: str, ip: str, ip_limit: int) -> Iterator[None]:
        limits = (Limit("login", login, 5, 900), Limit("login_ip", ip, ip_limit, 900))
        entry = self.consume(*limits)
        failed = False
        try:
            yield
        except AuthError as error:
            failed = error.code == "INVALID_CREDENTIALS"
            raise
        finally:
            if not failed:
                with self.lock:
                    for limit in limits:
                        times = self.events.get(limit)
                        if times is not None and entry in times:
                            times.remove(entry)
