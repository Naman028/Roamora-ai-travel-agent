"""Protection around one provider: cache, joined requests, timeout, quota and a pause after failures."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Hashable
from datetime import UTC, date, datetime
from typing import Any, Literal

import httpx


class ProviderRefused(Exception):
    """No answer, and none was asked for or awaited any longer. ``reason`` is safe to log and show."""

    def __init__(self, reason: Literal["quota_used_up", "paused", "timeout"]) -> None:
        super().__init__(reason)
        self.reason = reason


def _today() -> date:
    return datetime.now(UTC).date()


class Guard:
    # shortcut: in memory, so a restart or a second worker starts counting at 0; move to a table before running more than one process.
    def __init__(
        self,
        *,
        ttl: float,
        timeout: float,
        size: int = 500,
        monthly_limit: int | None = None,
        reset_day: int = 1,
        gap: float = 0,
        failures: int = 3,
        pause: float = 60,
        limit_pause: float = 60,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], date] = _today,
    ) -> None:
        self._ttl, self._timeout, self._size = ttl, timeout, size
        self._limit, self._reset_day = monthly_limit, reset_day
        self._gap, self._failures, self._pause, self._limit_pause = gap, failures, pause, limit_pause
        self._clock, self._today = clock, today
        self._cache: dict[Hashable, tuple[float, Any]] = {}
        self._running: dict[Hashable, asyncio.Task[Any]] = {}
        self._period: tuple[int, int] | None = None
        self._used = self._failed = 0
        self._paused_until = self._next_start = float("-inf")

    async def call(self, key: Hashable, fetch: Callable[[], Awaitable[Any]], *, ttl: float | None = None, keep: Callable[[Any], bool] = lambda _: True) -> Any:
        """``fetch`` makes exactly one request. Do not change the result: others get the same object.

        A result is remembered only if ``keep`` accepts it. Errors of ``fetch`` are passed on and never remembered.
        """
        hit = self._cache.get(key)
        if hit and hit[0] > self._clock():
            return hit[1]
        task = self._running.get(key)
        if task is None or task.get_loop() is not asyncio.get_running_loop():
            task = asyncio.create_task(self._fetch(key, fetch, self._ttl if ttl is None else ttl, keep))
            self._running[key] = task
            task.add_done_callback(lambda done: self._finished(key, done))
        # One caller going away must not cancel the request of the others.
        return await asyncio.shield(task)

    def _finished(self, key: Hashable, task: asyncio.Task[Any]) -> None:
        if self._running.get(key) is task:
            del self._running[key]
        if not task.cancelled():
            task.exception()  # read, so that no warning is logged when every caller has gone

    async def _fetch(self, key: Hashable, fetch: Callable[[], Awaitable[Any]], ttl: float, keep: Callable[[Any], bool]) -> Any:
        now = self._clock()
        if now < self._paused_until:
            raise ProviderRefused("paused")
        wait = max(self._next_start - now, 0)
        if wait > self._timeout:
            raise ProviderRefused("paused")
        self._count()
        self._next_start = now + wait + self._gap
        if wait:
            await asyncio.sleep(wait)
        try:
            async with asyncio.timeout(self._timeout):
                value = await fetch()
        except Exception as exc:
            self._note_failure(exc)
            if isinstance(exc, TimeoutError):
                raise ProviderRefused("timeout") from exc
            raise
        self._failed = 0
        if keep(value):
            self._cache.pop(key, None)
            while len(self._cache) >= self._size:
                del self._cache[next(iter(self._cache))]
            self._cache[key] = (self._clock() + ttl, value)
        return value

    def _count(self) -> None:
        """Counted before sending: a request without an answer may still have cost one."""
        if self._limit is None:
            return
        today = self._today()
        month = today.year * 12 + today.month - (today.day < self._reset_day)
        period = divmod(month, 12)
        if period != self._period:
            self._period, self._used = period, 0
        if self._used >= self._limit:
            raise ProviderRefused("quota_used_up")
        self._used += 1

    def _note_failure(self, error: Exception) -> None:
        self._failed += 1
        if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 429:
            self._paused_until = self._clock() + self._limit_pause
        elif self._failed >= self._failures:
            self._paused_until, self._failed = self._clock() + self._pause, 0
