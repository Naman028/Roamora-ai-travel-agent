"""Runs a chat turn for a request: remembers the talk, turns failures into safe errors, and writes the stream."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from fastapi import Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend.app.core.api_errors import ApiContractException
from backend.app.core.observability import log_operation_failure
from backend.app.features.planner import talks
from backend.app.models.chat_models import ApiError, ChatRequest, ChatResponse

logger = logging.getLogger(__name__)
STREAM = "application/x-ndjson"
Talk = tuple[str, str] | None  # who, and which chat; None: nothing is remembered


async def chat_parts(request: ChatRequest, talk: Talk, model: Any) -> AsyncIterator[tuple[str, Any]]:
    """("step", name), ("part", ChatResponse) and, once, ("done", ChatResponse)."""
    from backend.app.features.chat.turn import ChatState, Step, take_turn
    from backend.app.features.planner.assistant import travel_services
    from backend.app.features.planner.data import planning_data
    from backend.fine_tuning.v2.engine_client import ModelUnavailable

    state = talks.recall(*talk) if talk else None
    try:
        async for part in take_turn(request.message, state or ChatState(), model, travel_services(), planning_data()):
            if isinstance(part, Step):
                yield "step", part.name
                continue
            response = ChatResponse(
                session_id=request.session_id,
                selected_model=request.model_variant,
                adapter_loaded=True,
                parse_success=True,
                fallback_used=False,
                retry_used=False,
                assistant_message=part.message,
                dashboard_payload=part.payload,
            )
            if part.last and talk:
                talks.keep(*talk, part.state)
            yield "done" if part.last else "part", response
    except ModelUnavailable as error:
        log_operation_failure(logger, operation="chat_model", error=error)
        raise ApiContractException(status_code=503, code="MODEL_UNAVAILABLE", message="The travel model is busy or not available. Please try again.", retryable=True) from error
    except ApiContractException:
        raise
    except Exception as error:
        log_operation_failure(logger, operation="chat_turn", error=error)
        raise ApiContractException(status_code=500, code="GENERATION_FAILED", message="Travel generation could not be completed.", retryable=True) from error


async def whole_answer(request: ChatRequest, talk: Talk, model: Any) -> ChatResponse:
    async for kind, value in chat_parts(request, talk, model):
        if kind == "done":
            return value
    raise RuntimeError("the turn ended without an answer")


def wants_stream(request: Request) -> bool:
    return STREAM in request.headers.get("accept", "")


def stream(parts: AsyncIterator[tuple[str, Any]], request: Request, finish: Callable[[ChatResponse], Awaitable[BaseModel]] | None = None) -> StreamingResponse:
    """One JSON object per line. ``finish`` stores the answer; its result closes the stream, so nothing is called done before it is saved."""
    request_id = getattr(request.state, "request_id", "unavailable")

    async def lines() -> AsyncIterator[str]:
        try:
            async for kind, value in parts:
                if kind == "done" and finish:
                    value = await finish(value)
                body = value.model_dump(mode="json", exclude_none=not finish or kind != "done") if isinstance(value, BaseModel) else value
                yield json.dumps({"type": kind, "value": body}, ensure_ascii=False) + "\n"
        except ApiContractException as error:
            problem = ApiError(code=error.code, message=error.public_message, request_id=request_id, retryable=error.retryable)
            yield json.dumps({"type": "error", "status": error.status_code, "value": problem.model_dump()}) + "\n"
        except Exception as error:
            log_operation_failure(logger, operation="chat_stream", error=error, request_id=request_id)
            problem = ApiError(code="INTERNAL_ERROR", message="The service encountered an unexpected error.", request_id=request_id, retryable=True)
            yield json.dumps({"type": "error", "status": 500, "value": problem.model_dump()}) + "\n"

    return StreamingResponse(lines(), media_type=STREAM, headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
