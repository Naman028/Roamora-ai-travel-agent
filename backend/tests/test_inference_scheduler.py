from __future__ import annotations

import asyncio
from threading import Event
from uuid import uuid4

import httpx
import pytest

from backend.app.core.api_errors import ApiContractException
from backend.app.models.chat_models import ChatRequest, ChatResponse, DashboardPayload
from backend.app.services.inference_scheduler import InferenceScheduler, ensure_inference_active


def response(variant="base"):
    return ChatResponse(
        session_id="test",
        selected_model=variant,
        adapter_loaded=variant == "fine_tuned",
        parse_success=True,
        fallback_used=False,
        retry_used=False,
        assistant_message="Safe result",
        dashboard_payload=DashboardPayload(intent="itinerary_generation"),
    )


async def idle(scheduler):
    for _ in range(200):
        if scheduler.state().active == 0:
            return
        await asyncio.sleep(0.005)
    raise AssertionError("worker did not release its slot")


def test_one_worker_bounded_queue_and_fifo_order():
    async def scenario():
        scheduler = InferenceScheduler(1)
        entered, release = Event(), Event()
        order = []

        async def first():
            entered.set()
            assert release.wait(2)
            order.append("first")
            return response()

        async def second():
            order.append("second")
            return response()

        active = asyncio.create_task(scheduler.run(first, request_id="first", timeout=2))
        queued = None
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            queued = asyncio.create_task(scheduler.run(second, request_id="second", timeout=2))
            await asyncio.sleep(0.01)
            assert scheduler.state().waiting == 1
            with pytest.raises(ApiContractException) as rejected:
                await scheduler.run(second, request_id="excess", timeout=1)
            assert rejected.value.code == "INFERENCE_BUSY"
            assert order == []
            release.set()
            await asyncio.gather(active, queued)
            assert order == ["first", "second"]
        finally:
            release.set()
            await scheduler.close()

    asyncio.run(scenario())


def test_timeout_tracks_actual_worker_and_prevents_overlapping_retry():
    async def scenario():
        scheduler = InferenceScheduler(0)
        entered, release = Event(), Event()
        calls = []

        async def operation():
            calls.append("generation")
            entered.set()
            assert release.wait(2)
            ensure_inference_active()
            calls.append("would_retry")
            return response()

        try:
            with pytest.raises(ApiContractException) as timed:
                await scheduler.run(operation, request_id="timeout", timeout=0.03, key="owned-operation", fingerprint="same")
            assert timed.value.code == "GENERATION_TIMEOUT"
            assert scheduler.state().active == 1 and scheduler.state().draining
            with pytest.raises(ApiContractException):
                await scheduler.run(operation, request_id="retry", timeout=1, key="owned-operation", fingerprint="same")
            assert calls == ["generation"]
            release.set()
            await idle(scheduler)
            assert calls == ["generation"]
        finally:
            release.set()
            await scheduler.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("cancel_kind", ["task", "disconnect", "queue_deadline"])
def test_cancelled_queued_work_never_executes(cancel_kind):
    async def scenario():
        scheduler = InferenceScheduler(1)
        entered, release = Event(), Event()
        calls = []

        async def blocking():
            entered.set()
            assert release.wait(2)
            return response()

        async def queued_work():
            calls.append("unexpected")
            return response()

        async def disconnected():
            return True

        active = asyncio.create_task(scheduler.run(blocking, request_id="active", timeout=2))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            queued = asyncio.create_task(
                scheduler.run(
                    queued_work,
                    request_id="queued",
                    timeout=1,
                    queue_timeout=0.01 if cancel_kind == "queue_deadline" else 1,
                    disconnected=disconnected if cancel_kind == "disconnect" else None,
                )
            )
            if cancel_kind == "task":
                await asyncio.sleep(0.01)
                queued.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await queued
            else:
                with pytest.raises(ApiContractException) as cancelled:
                    await queued
                assert cancelled.value.code in {"GENERATION_CANCELLED", "INFERENCE_QUEUE_TIMEOUT"}
            assert scheduler.state().waiting == 0
            release.set()
            await active
            assert calls == []
        finally:
            release.set()
            await scheduler.close()

    asyncio.run(scenario())


def test_duplicate_owned_operation_shares_worker_and_preserves_other_subscriber():
    async def scenario():
        scheduler = InferenceScheduler(1)
        entered, release = Event(), Event()
        calls = []

        async def operation():
            calls.append(1)
            entered.set()
            assert release.wait(2)
            ensure_inference_active()
            return response()

        first = asyncio.create_task(scheduler.run(operation, request_id="one", timeout=2, key="owner-operation", fingerprint="original"))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            second = asyncio.create_task(scheduler.run(operation, request_id="two", timeout=2, key="owner-operation", fingerprint="original"))
            await asyncio.sleep(0.01)
            with pytest.raises(ApiContractException) as changed:
                await scheduler.run(operation, request_id="changed", timeout=1, key="owner-operation", fingerprint="different")
            assert changed.value.code == "OPERATION_CONFLICT"
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            assert not scheduler.state().draining
            release.set()
            assert (await second).selected_model == "base"
            assert len(calls) == 1
        finally:
            release.set()
            await scheduler.close()

    asyncio.run(scenario())


def test_provider_timeout_is_not_swallowed_by_polling():
    async def scenario():
        scheduler = InferenceScheduler()

        async def operation():
            raise TimeoutError("private provider failure")

        try:
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(scheduler.run(operation, request_id="provider", timeout=2), 0.5)
        finally:
            await scheduler.close()

    asyncio.run(scenario())


def test_shutdown_refuses_admission_until_actual_worker_finishes():
    async def scenario():
        scheduler = InferenceScheduler()
        entered, release = Event(), Event()

        async def operation():
            entered.set()
            assert release.wait(2)
            return response()

        active = asyncio.create_task(scheduler.run(operation, request_id="closing", timeout=2))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            assert await scheduler.close(0.01) is False
            assert scheduler.state().active == 1 and not scheduler.state().accepting
            with pytest.raises(ApiContractException):
                await scheduler.run(operation, request_id="late", timeout=1)
            release.set()
            await asyncio.gather(active, return_exceptions=True)
            assert await scheduler.close() is True
        finally:
            release.set()

    asyncio.run(scenario())


def test_health_identity_and_history_respond_while_worker_is_blocked(monkeypatch):
    from backend.app.main import app
    from backend.app.features.accounts.auth import require_identity
    from backend.app.features.accounts import service
    from backend.app.features.accounts.contracts import ConversationList
    from backend.app.services import generation_service
    from backend.app.core.request_controls import generation_request_controller

    scheduler = InferenceScheduler()
    entered, release = Event(), Event()

    async def slow_generation(request):
        entered.set()
        assert release.wait(2)
        return response(request.model_variant)

    verified = []

    async def identity():
        verified.append(True)
        return uuid4()

    monkeypatch.setattr(generation_service, "get_inference_scheduler", lambda: scheduler)
    monkeypatch.setattr(generation_service, "generate_travel_response", slow_generation)
    monkeypatch.setattr(service, "list_conversations", lambda owner, offset: ConversationList(items=[]))
    app.dependency_overrides[require_identity] = identity
    generation_request_controller.reset()

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            active = asyncio.create_task(client.post("/chat", json={"message": "Plan a trip", "model_variant": "base"}))
            try:
                assert await asyncio.to_thread(entered.wait, 1)
                health, history = await asyncio.wait_for(asyncio.gather(client.get("/health"), client.get("/account/conversations")), 0.5)
                assert health.status_code == history.status_code == 200
                assert verified == [True] and not release.is_set()
                release.set()
                assert (await active).status_code == 200
            finally:
                release.set()
                await scheduler.close()

    try:
        asyncio.run(scenario())
    finally:
        app.dependency_overrides.pop(require_identity, None)
        generation_request_controller.reset()


@pytest.mark.parametrize("blocking_phase", ["load", "generate"])
def test_production_checkpoints_stop_generation_or_retry_after_timeout(monkeypatch, blocking_phase):
    from backend.app.services import ai_model_service
    from backend.app.services.api_context_service import api_context_service

    scheduler = InferenceScheduler(0)
    entered, release = Event(), Event()
    calls = []

    async def context(*args):
        return {"travel_info": {"origin": "Berlin", "destination": "Paris", "duration_days": 3}}

    def load(*args):
        calls.append("load")
        if blocking_phase == "load":
            entered.set()
            assert release.wait(2)
        return object(), object()

    def generate(*args):
        calls.append("generate")
        entered.set()
        assert release.wait(2)
        return '{"incomplete":'

    monkeypatch.setattr(api_context_service, "build_api_context_from_message", context)
    monkeypatch.setattr(ai_model_service, "MOCK_MODEL", False)
    monkeypatch.setattr(ai_model_service, "_get_model", load)
    monkeypatch.setattr(ai_model_service, "generate_text", generate)

    async def scenario():
        task = asyncio.create_task(
            scheduler.run(lambda: ai_model_service.generate_travel_response(ChatRequest(message="Plan 3 days from Berlin to Paris")), request_id="checkpoint", timeout=0.1)
        )
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            with pytest.raises(ApiContractException) as expired:
                await task
            assert expired.value.code == "GENERATION_TIMEOUT"
            assert scheduler.state().draining
            release.set()
            await idle(scheduler)
            assert calls == (["load"] if blocking_phase == "load" else ["load", "generate"])
        finally:
            release.set()
            await scheduler.close()

    asyncio.run(scenario())


def test_submitted_intent_is_snapshotted_and_public_session_cannot_share_worker(monkeypatch):
    from backend.app.services import generation_service

    scheduler = InferenceScheduler()
    entered, release = Event(), Event()
    observed = []
    keys = []
    original_run = scheduler.run

    async def record_run(operation, **kwargs):
        keys.append(kwargs["key"])
        return await original_run(operation, **kwargs)

    async def generate(request):
        entered.set()
        assert release.wait(2)
        observed.append((request.message, request.model_variant))
        return response(request.model_variant)

    monkeypatch.setattr(scheduler, "run", record_run)
    monkeypatch.setattr(generation_service, "get_inference_scheduler", lambda: scheduler)
    monkeypatch.setattr(generation_service, "generate_travel_response", generate)

    async def scenario():
        request = ChatRequest(session_id="account:public-input", message="Plan a trip", model_variant="base")
        task = asyncio.create_task(generation_service.run_travel_generation(request, request_id="snapshot"))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            request.message = "Different intent"
            request.model_variant = "fine_tuned"
            release.set()
            assert (await task).selected_model == "base"
            assert observed == [("Plan a trip", "base")]
            assert keys == [None]
        finally:
            release.set()
            await scheduler.close()

    asyncio.run(scenario())
