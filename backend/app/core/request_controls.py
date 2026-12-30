from __future__ import annotations

import hashlib
import os
import re
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from threading import Lock
from time import monotonic

from fastapi import Request, status

from backend.app.core.api_errors import ApiContractException


def _positive_int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(1, min(value, maximum))


class GenerationRequestController:
    """Process-local guard for bounded model usage.

    This deliberately protects a single backend process. A shared store is
    still required before running multiple replicas.
    """

    def __init__(self, rate: int = 20, concurrent: int = 2, prefix: str = "BACKEND") -> None:
        self._rate, self._concurrent, self._prefix = rate, concurrent, prefix
        self._lock = Lock()
        self._recent: dict[str, deque[float]] = defaultdict(deque)
        self._active: dict[str, int] = defaultdict(int)
        self._tidied = monotonic()

    def acquire(self, key: str) -> None:
        now = monotonic()
        rate_limit = _positive_int(f"{self._prefix}_RATE_LIMIT_PER_MINUTE", self._rate, 600)
        concurrency_limit = _positive_int(
            f"{self._prefix}_MAX_CONCURRENT_GENERATIONS_PER_CLIENT", self._concurrent, 20
        )

        with self._lock:
            if now - self._tidied >= 60:  # clients idle for a minute no longer count, so they are forgotten
                self._tidied = now
                for idle in [name for name, times in self._recent.items() if not times or now - times[-1] >= 60]:
                    del self._recent[idle]
            recent = self._recent[key]
            while recent and now - recent[0] >= 60:
                recent.popleft()

            if len(recent) >= rate_limit:
                retry_after = max(1, int(60 - (now - recent[0])))
                raise ApiContractException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    code="RATE_LIMITED",
                    message="Too many requests. Please try again shortly.",
                    retryable=True,
                    headers={"Retry-After": str(retry_after)},
                )

            if self._active[key] >= concurrency_limit:
                raise ApiContractException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    code="CONCURRENCY_LIMITED",
                    message="A request is already in progress. Please wait for it to finish.",
                    retryable=True,
                    headers={"Retry-After": "1"},
                )

            recent.append(now)
            self._active[key] += 1

    def release(self, key: str) -> None:
        with self._lock:
            if self._active[key] > 1:
                self._active[key] -= 1
            else:
                del self._active[key]

    def reset(self) -> None:
        with self._lock:
            self._recent.clear()
            self._active.clear()


# The model answers one request at a time; most of these places are for quick answers such as weather.
generation_request_controller = GenerationRequestController(rate=60, concurrent=8)
# A share of the limit above, so that one visitor cannot use it up for everybody.
visitor_controller = GenerationRequestController(rate=20, concurrent=4, prefix="VISITOR")
VISITOR = re.compile(r"[0-9a-f]{32}")


def visitor_key(request: Request) -> str | None:
    """The web server names its visitors, see visitorId in the frontend. Callers without a name have only the common limit."""
    value = request.headers.get("X-Visitor", "")
    return value if VISITOR.fullmatch(value) else None


@contextmanager
def visitor_share(controller: GenerationRequestController, request: Request) -> Iterator[None]:
    key = visitor_key(request)
    if key is None:
        yield
        return
    controller.acquire(key)
    try:
        yield
    finally:
        controller.release(key)


def _client_fingerprint(request: Request) -> str:
    api_key = request.headers.get("X-API-Key")
    if api_key:
        digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
        return f"key:{digest[:24]}"
    host = request.client.host if request.client else "unknown"
    return f"client:{host}"


async def generation_request_guard(request: Request) -> AsyncIterator[None]:
    fingerprint = _client_fingerprint(request)
    with visitor_share(visitor_controller, request):
        generation_request_controller.acquire(fingerprint)
        try:
            yield
        finally:
            generation_request_controller.release(fingerprint)
