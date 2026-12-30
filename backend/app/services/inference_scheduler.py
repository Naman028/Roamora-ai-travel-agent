"""Bounded process-local ownership of the model and its actual worker lifetime."""
from __future__ import annotations

import asyncio
import atexit
import logging
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import Context, ContextVar, copy_context
from typing import Any
from dataclasses import dataclass, field
from threading import Event, RLock
from time import monotonic

from backend.app.core.api_errors import ApiContractException
from backend.app.models.chat_models import ChatResponse

logger = logging.getLogger(__name__)
_stop: ContextVar[Event | None] = ContextVar("inference_stop", default=None)


def ensure_inference_active() -> None:
    """Cancellation is observed between protected phases, never during a GPU kernel."""
    signal = _stop.get()
    if signal is not None and signal.is_set():
        raise asyncio.CancelledError


def scheduling_error(code: str, message: str, status: int = 429) -> ApiContractException:
    return ApiContractException(status_code=status, code=code, message=message,
                               retryable=status in {429, 503, 504},
                               headers={"Retry-After": "1"} if status == 429 else None)


@dataclass(eq=False)
class _Job:
    operation: Callable[[], Coroutine[Any, Any, ChatResponse]]
    request_id: str
    key: str | None
    fingerprint: str
    context: Context = field(default_factory=copy_context)
    enqueued: float = field(default_factory=monotonic)
    started: float | None = None
    stop: Event = field(default_factory=Event)
    result: Future[ChatResponse] = field(default_factory=Future)
    task: asyncio.Task[ChatResponse] | None = None
    subscribers: int = 1


@dataclass(frozen=True)
class SchedulerState:
    accepting: bool
    active: int
    waiting: int
    draining: bool


class InferenceScheduler:
    def __init__(self, queue_capacity: int = 1) -> None:
        if not 0 <= queue_capacity <= 4:
            raise ValueError("invalid_inference_queue_capacity")
        self._capacity = queue_capacity
        self._lock = RLock()
        self._waiting: deque[_Job] = deque()
        self._active: _Job | None = None
        self._actual: Future[ChatResponse] | None = None
        self._accepting = True
        self._cleanup_failed = False
        # Created before request-scoped network guards. The worker owns execution;
        # providers retain asynchronous behavior on this private loop.
        self._loop = asyncio.new_event_loop()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="roamora-inference")
        atexit.register(self._exit)

    def state(self) -> SchedulerState:
        with self._lock:
            return SchedulerState(self._accepting, int(self._active is not None),
                                  len(self._waiting), bool(self._active and self._active.stop.is_set()))

    @property
    def closed(self) -> bool:
        return self._loop.is_closed()

    def _submit(self, operation: Callable[[], Coroutine[Any, Any, ChatResponse]], request_id: str,
                key: str | None, fingerprint: str) -> _Job:
        with self._lock:
            if not self._accepting:
                raise scheduling_error("INFERENCE_UNAVAILABLE", "Inference is not accepting requests.", 503)
            candidates = ([self._active] if self._active is not None else []) + list(self._waiting)
            for prior in candidates:
                if key is not None and prior.key == key:
                    if prior.fingerprint != fingerprint:
                        raise scheduling_error("OPERATION_CONFLICT", "The operation identifier has different submitted intent.", 409)
                    if prior.stop.is_set() or prior.subscribers >= 2:
                        raise scheduling_error("INFERENCE_BUSY", "This operation is still being released. Try again after it finishes.")
                    prior.subscribers += 1
                    return prior
            if self._active is not None and len(self._waiting) >= self._capacity:
                raise scheduling_error("INFERENCE_BUSY", "The inference queue is full. Try again later.")
            job = _Job(operation, request_id, key, fingerprint)
            if self._active is None:
                self._start_locked(job)
            else:
                self._waiting.append(job)
            return job

    def _start_locked(self, job: _Job) -> None:
        self._active = job
        job.started = monotonic()
        actual = self._executor.submit(job.context.run, self._execute, job)
        self._actual = actual
        # A finished future may invoke its callback inline; the state lock is
        # reentrant so completion can safely advance even very short jobs.
        self._loop_callback(actual, job)

    def _loop_callback(self, actual: Future[ChatResponse], job: _Job) -> None:
        def completed(future: Future[ChatResponse]) -> None:
            try:
                result = future.result()
            except asyncio.CancelledError:
                outcome = "cancelled"
                job.result.cancel()
            except Exception as exc:
                outcome = "failed"
                job.result.set_exception(exc)
            else:
                outcome = "completed"
                job.result.set_result(result)
            logger.info("inference_worker_finished request_id=%s outcome=%s queue_seconds=%.6f execution_seconds=%.6f abandoned=%s",
                        job.request_id, outcome, (job.started or job.enqueued) - job.enqueued,
                        monotonic() - (job.started or job.enqueued), job.stop.is_set())
            self._advance(job)
        actual.add_done_callback(completed)

    def _advance(self, job: _Job) -> None:
        with self._lock:
            if self._active is not job:
                return
            self._active = None
            self._actual = None
            if self._accepting and self._waiting:
                self._start_locked(self._waiting.popleft())

    def _execute(self, job: _Job) -> ChatResponse:
        asyncio.set_event_loop(self._loop)
        token = _stop.set(job.stop)
        try:
            ensure_inference_active()
            task = self._loop.create_task(job.operation())
            job.task = task
            return self._loop.run_until_complete(task)
        finally:
            # The legacy provider lifecycle can leave sibling tasks on failure.
            # Do not let them escape into the next operation or change its data.
            pending = asyncio.all_tasks(self._loop)
            for task in pending:
                task.cancel()
            if pending:
                self._loop.run_until_complete(asyncio.wait(pending, timeout=2))
                for task in pending:
                    if task.done() and not task.cancelled():
                        task.exception()
                if any(not task.done() for task in pending):
                    with self._lock:
                        self._accepting = False
                        self._cleanup_failed = True
            _stop.reset(token)

    def _release(self, job: _Job) -> None:
        with self._lock:
            job.subscribers -= 1
            if job.subscribers or job.result.done():
                return
            job.stop.set()
            if job in self._waiting:
                self._waiting.remove(job)
                job.result.cancel()
            else:
                self._loop.call_soon_threadsafe(self._cancel_task, job)

    @staticmethod
    def _cancel_task(job: _Job) -> None:
        # Read task ownership on its loop, including cancellation during startup.
        if job.task is not None:
            job.task.cancel()

    async def run(self, operation: Callable[[], Coroutine[Any, Any, ChatResponse]], *, request_id: str,
                  timeout: float, queue_timeout: float = 10,
                  disconnected: Callable[[], Awaitable[bool]] | None = None,
                  key: str | None = None, fingerprint: str = "") -> ChatResponse:
        job = self._submit(operation, request_id, key, fingerprint)
        result = asyncio.wrap_future(job.result)
        # Consume late errors when the client no longer awaits this result.
        result.add_done_callback(lambda future: None if future.cancelled() else future.exception())
        deadline = monotonic() + timeout
        try:
            while True:
                if disconnected is not None and await disconnected():
                    raise scheduling_error("GENERATION_CANCELLED", "The generation request was cancelled.", 408)
                now = monotonic()
                if now >= deadline:
                    raise scheduling_error("GENERATION_TIMEOUT", "Travel generation took too long. Please try again.", 504)
                if job.started is None and now - job.enqueued >= queue_timeout:
                    raise scheduling_error("INFERENCE_QUEUE_TIMEOUT", "The inference queue wait expired.")
                try:
                    return await asyncio.wait_for(asyncio.shield(result), min(.05, deadline - now))
                except TimeoutError:
                    if result.done():
                        return result.result()
                    continue
        finally:
            self._release(job)

    async def close(self, timeout: float = 10) -> bool:
        with self._lock:
            self._accepting = False
            for job in self._waiting:
                job.stop.set()
                job.result.cancel()
            self._waiting.clear()
            active = self._active
            actual = self._actual
            if active is not None:
                active.stop.set()
                self._loop.call_soon_threadsafe(self._cancel_task, active)
        if actual is not None:
            future = asyncio.wrap_future(actual)
            future.add_done_callback(lambda done: None if done.cancelled() else done.exception())
            try:
                await asyncio.wait_for(asyncio.shield(future), timeout)
            except (asyncio.CancelledError, Exception):
                if not actual.done():
                    return False
        if self._cleanup_failed:
            return False
        self._exit()
        return True

    def _exit(self) -> None:
        self._accepting = False
        self._executor.shutdown(wait=True, cancel_futures=True)
        if not self._loop.is_closed():
            self._loop.close()
        atexit.unregister(self._exit)


# One scheduler for the single supported serving process; no extra Uvicorn workers.
# A trip takes about 20 seconds, so three can wait and still be answered within the time limit.
WAITING = 3
inference_scheduler = InferenceScheduler(WAITING)


def get_inference_scheduler() -> InferenceScheduler:
    return inference_scheduler


def start_inference_scheduler() -> InferenceScheduler:
    global inference_scheduler
    if not inference_scheduler.state().accepting:
        if not inference_scheduler.closed:
            raise RuntimeError("inference_worker_still_draining")
        inference_scheduler = InferenceScheduler(WAITING)
    return inference_scheduler
