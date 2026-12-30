"""Account-only request transport limits; these do not change /chat."""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import pytest
from fastapi import Request
from starlette.types import Message

from backend.app.core.api_errors import ApiContractException
from backend.app.features.accounts import request_boundary
from backend.app.features.accounts.contracts import MessageInput
from backend.app.features.accounts.router import message_limit


def incoming(chunks: list[bytes], headers: list[tuple[bytes, bytes]] | None = None) -> Request:
    index = 0

    async def receive() -> Message:
        nonlocal index
        if index >= len(chunks):
            return {"type": "http.disconnect"}
        chunk = chunks[index]
        index += 1
        return {"type": "http.request", "body": chunk, "more_body": index < len(chunks)}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/account/conversations",
        "headers": headers or [(b"content-type", b"application/json")],
        "state": {"request_id": "account-boundary-test"},
    }
    return Request(scope, receive=receive)


def test_chunked_body_without_length_rejected_before_parser():
    request = incoming([b"a" * 8192, b"b" * 8193])
    with pytest.raises(ApiContractException) as oversized:
        asyncio.run(request_boundary.bounded_json_request(request))
    assert oversized.value.status_code == 413
    assert oversized.value.code == "REQUEST_TOO_LARGE"


@pytest.mark.parametrize("length", [b"16385", b"9" * 5000])
def test_declared_oversize_never_reads_body(length):
    request = incoming([], [(b"content-type", b"application/json"), (b"content-length", length)])
    with pytest.raises(ApiContractException) as oversized:
        asyncio.run(request_boundary.bounded_json_request(request))
    assert oversized.value.status_code == 413


@pytest.mark.parametrize("content_type", [b"text/plain", b"multipart/form-data", b"application/problem+json"])
def test_non_json_media_rejected(content_type):
    request = incoming([b"{}"], [(b"content-type", content_type)])
    with pytest.raises(ApiContractException) as media:
        asyncio.run(request_boundary.bounded_json_request(request))
    assert media.value.status_code == 415


def test_nul_character_is_refused_but_not_the_text_about_it():
    with pytest.raises(ApiContractException) as refused:
        asyncio.run(request_boundary.bounded_json_request(incoming([rb'{"title":"a\\\u0000"}'])))
    assert refused.value.status_code == 422
    asyncio.run(request_boundary.bounded_json_request(incoming([rb'{"title":"a\\u0000"}'])))


def test_message_limit_counts_per_user(monkeypatch):
    monkeypatch.setenv("BACKEND_RATE_LIMIT_PER_MINUTE", "1")

    async def send(owner: UUID, message: str = "Hello") -> None:
        async for _ in message_limit(MessageInput(message=message, model_variant="base", operation_id=uuid4(), expected_revision=0), owner):
            pass

    first, second = uuid4(), uuid4()
    asyncio.run(send(first))
    with pytest.raises(ApiContractException) as limited:
        asyncio.run(send(first))
    assert limited.value.code == "RATE_LIMITED"
    asyncio.run(send(second))
    asyncio.run(send(first, "My wife collapsed and is not breathing"))


def test_exact_limit_replayed_once_and_preserves_request_state():
    async def run():
        original = incoming([b"a" * 8192, b"b" * 8192], [(b"content-type", b"application/json; charset=utf-8")])
        replay = await request_boundary.bounded_json_request(original)
        assert replay is not original
        assert replay.scope is original.scope
        assert replay.state.request_id == "account-boundary-test"
        assert await replay.body() == b"a" * 8192 + b"b" * 8192
        assert (await replay.receive())["type"] == "http.disconnect"

    asyncio.run(run())


def test_slow_body_has_absolute_deadline(monkeypatch):
    monkeypatch.setattr(request_boundary, "ACCOUNT_BODY_TIMEOUT_SECONDS", 0.001)

    async def receive() -> Message:
        await asyncio.sleep(60)
        return {"type": "http.request", "body": b"{}", "more_body": False}

    request = Request({"type": "http", "method": "POST", "headers": [(b"content-type", b"application/json")]}, receive=receive)
    with pytest.raises(ApiContractException) as timeout:
        asyncio.run(request_boundary.bounded_json_request(request))
    assert timeout.value.status_code == 408
    assert timeout.value.retryable is True


def test_account_route_enforces_boundary_before_dependencies():
    from fastapi.testclient import TestClient
    from backend.app.main import app

    client = TestClient(app, raise_server_exceptions=False)
    media = client.post("/account/conversations", content="{}", headers={"content-type": "text/plain"})
    assert media.status_code == 415
    assert media.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"
    assert media.json()["error"]["request_id"] == media.headers["x-request-id"]
    oversized = client.post("/account/conversations", content=b"a" * 16385, headers={"content-type": "application/json"})
    assert oversized.status_code == 413
