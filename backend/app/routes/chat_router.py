from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, Depends, Request, status

from backend.app.core.api_errors import ApiContractException
from backend.app.core.request_controls import generation_request_guard, visitor_key
from backend.app.core.security import require_api_key
from backend.app.features.chat.service import Talk, chat_parts, stream, wants_stream, whole_answer
from backend.app.features.safety.emergency import emergency
from backend.app.features.safety.second_look import model_client
from backend.app.models.chat_models import (
    ApiErrorResponse,
    ChatRequest,
    ChatResponse,
)
from backend.app.services.generation_service import run_travel_generation


router = APIRouter(tags=["chat"])

CHAT_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ApiErrorResponse, "description": "Invalid or missing API key"},
    422: {"model": ApiErrorResponse, "description": "Request validation failed"},
    429: {"model": ApiErrorResponse, "description": "Rate or concurrency limit"},
    500: {"model": ApiErrorResponse, "description": "Generation failed"},
    502: {"model": ApiErrorResponse, "description": "Invalid generation response"},
    503: {"model": ApiErrorResponse, "description": "Backend is misconfigured"},
    504: {"model": ApiErrorResponse, "description": "Generation timed out"},
}


async def chat_limit(chat_request: ChatRequest, request: Request) -> AsyncIterator[None]:
    if emergency(chat_request.message):  # never held up by a limit
        yield
        return
    async with asynccontextmanager(generation_request_guard)(request):
        yield


@router.get("/models")
def list_models() -> dict[str, object]:
    return {
        "models": [
            {"id": "base", "label": "Base Llama 3.2 3B"},
            {"id": "fine_tuned", "label": "Fine-tuned Wanderly LoRA"},
        ],
        "default": "fine_tuned",
    }


@router.get("/chat", include_in_schema=False)
async def disabled_chat_get() -> None:
    raise ApiContractException(
        status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
        code="METHOD_NOT_ALLOWED",
        message="Chat prompts must be sent with POST /chat.",
        retryable=False,
        headers={"Allow": "POST"},
    )


@router.post(
    "/chat",
    response_model=ChatResponse,
    response_model_exclude_none=True,
    dependencies=[
        Depends(require_api_key),
        Depends(chat_limit),
    ],
    responses=CHAT_ERROR_RESPONSES,
)
async def chat_post(chat_request: ChatRequest, request: Request, model: Any = Depends(model_client)) -> Any:
    """With ``Accept: application/x-ndjson`` every checked part is sent as soon as it is ready."""
    if model is not None:
        # The random chat ID and the visitor together: nobody can continue another visitor's chat.
        talk: Talk = (f"visitor:{visitor_key(request) or ''}", chat_request.session_id) if "session_id" in chat_request.model_fields_set else None
        if wants_stream(request):
            return stream(chat_parts(chat_request, talk, model), request)
        return await whole_answer(chat_request, talk, model)
    request_id = getattr(request.state, "request_id", "unavailable")
    return await run_travel_generation(
        chat_request,
        request_id=request_id,
        disconnected=request.is_disconnected,
    )
