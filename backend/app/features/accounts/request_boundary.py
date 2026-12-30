"""Bound account JSON bodies before framework parsing and authentication work."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Coroutine

from fastapi import Request, Response
from fastapi.routing import APIRoute
from starlette.requests import ClientDisconnect
from starlette.types import Message

from backend.app.core.api_errors import ApiContractException
from .auth import failure

MAX_ACCOUNT_BODY_BYTES = 16 * 1024  # 4,000 characters of Hindi or Thai take 12,000 bytes
ACCOUNT_BODY_TIMEOUT_SECONDS = 10
NUL = re.compile(rb"(?<!\\)(?:\\\\)*\\u0000")


async def bounded_json_request(request: Request) -> Request:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise failure(415, "UNSUPPORTED_MEDIA_TYPE", "Send account requests as application/json.")
    declared = request.headers.get("content-length")
    if declared is not None:
        if not declared.isascii() or not declared.isdecimal():
            raise failure(400, "INVALID_CONTENT_LENGTH", "The request body length is invalid.")
        if len(declared) > 20 or int(declared) > MAX_ACCOUNT_BODY_BYTES:
            raise failure(413, "REQUEST_TOO_LARGE", "The account request is too large.")
    body = bytearray()
    try:
        async with asyncio.timeout(ACCOUNT_BODY_TIMEOUT_SECONDS):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_ACCOUNT_BODY_BYTES:
                    raise failure(413, "REQUEST_TOO_LARGE", "The account request is too large.")
                body.extend(chunk)
    except TimeoutError as exc:
        raise ApiContractException(status_code=408, code="REQUEST_TIMEOUT", message="The account request took too long to arrive.", retryable=True) from exc
    except ClientDisconnect as exc:
        raise failure(400, "REQUEST_INTERRUPTED", "The account request was interrupted.") from exc
    if NUL.search(body):  # PostgreSQL text cannot hold it, and the error would look like an outage
        raise failure(422, "INVALID_TEXT", "The text contains a character that cannot be saved.")
    replayed = False

    async def receive() -> Message:
        nonlocal replayed
        if not replayed:
            replayed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}
        return await request.receive()

    # Reuse the ASGI scope, including request ID/state, without mutating private caches.
    return Request(request.scope, receive=receive)


class AccountRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[object, object, Response]]:
        handler = super().get_route_handler()

        async def account_handler(request: Request) -> Response:
            if request.method == "POST":
                request = await bounded_json_request(request)
            return await handler(request)

        return account_handler
