from __future__ import annotations

import asyncio
import logging
import os
import hashlib
from collections.abc import Awaitable, Callable

from fastapi import status

from backend.app.core.api_errors import ApiContractException
from backend.app.core.observability import log_operation_failure
from backend.app.core.runtime_health import chat_model
from backend.app.features.safety.emergency import emergency, emergency_text
from backend.app.features.safety.second_look import model_client, second_look
from backend.app.models.chat_models import ChatRequest, ChatResponse, DashboardPayload
from backend.app.services.ai_model_service import generate_travel_response
from backend.app.services.ai_model_service import detect_user_intent
from backend.app.services.inference_scheduler import get_inference_scheduler


logger = logging.getLogger(__name__)


def generation_timeout_seconds() -> float:
    try:
        configured = float(os.getenv("BACKEND_GENERATION_TIMEOUT_SECONDS", "120"))
    except (TypeError, ValueError):
        return 120.0
    return max(1.0, min(configured, 600.0))


async def run_travel_generation(
    chat_request: ChatRequest,
    *,
    request_id: str,
    disconnected: Callable[[], Awaitable[bool]] | None = None,
    operation_key: str | None = None,
) -> ChatResponse:
    if danger := emergency(chat_request.message) or await second_look(chat_request.message, model_client()):
        # Plain wording never waits for a model, a queue or a provider. No number: this path has no verified source for one.
        return ChatResponse(
            session_id=chat_request.session_id,
            selected_model=chat_request.model_variant,
            adapter_loaded=False,
            parse_success=True,
            fallback_used=False,
            retry_used=False,
            assistant_message=emergency_text(danger, danger.language or "en", numbers=None, country=None),
            dashboard_payload=DashboardPayload(intent="clarification"),
        )
    if chat_model() != "v1":  # the only way to V1, so this one check covers the chat, saved chats and the test route
        raise ApiContractException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="MODEL_UNAVAILABLE",
            message="The chat is not available at the moment. Please try again later.",
            retryable=True,
        )
    submitted = chat_request.model_copy(deep=True)
    try:
        if detect_user_intent(submitted.message) in {"weather_query", "flight_search", "hotel_search", "events_search"}:
            response = await asyncio.wait_for(generate_travel_response(submitted), timeout=generation_timeout_seconds())
        else:
            response = await get_inference_scheduler().run(
                lambda: generate_travel_response(submitted),
                request_id=request_id,
                timeout=generation_timeout_seconds(),
                queue_timeout=generation_timeout_seconds() * 0.7,
                disconnected=disconnected,
                key=operation_key,
                fingerprint=hashlib.sha256(submitted.model_dump_json().encode()).hexdigest(),
            )
    except TimeoutError as exc:
        logger.warning("Generation timed out request_id=%s", request_id)
        raise ApiContractException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            code="GENERATION_TIMEOUT",
            message="Travel generation took too long. Please try again.",
            retryable=True,
        ) from exc
    except ApiContractException:
        raise
    except ModuleNotFoundError as exc:
        # A server without the graphics libraries: trying again cannot help.
        log_operation_failure(logger, operation="travel_model_missing", error=exc, request_id=request_id)
        raise ApiContractException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="MODEL_UNAVAILABLE",
            message="The travel model is not available on this server.",
            retryable=False,
        ) from exc
    except Exception as exc:
        log_operation_failure(
            logger,
            operation="travel_generation",
            error=exc,
            request_id=request_id,
        )
        raise ApiContractException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="GENERATION_FAILED",
            message="Travel generation could not be completed.",
            retryable=True,
        ) from exc

    if response is None:
        logger.error("Generation returned no response request_id=%s", request_id)
        raise ApiContractException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="INVALID_GENERATION_RESPONSE",
            message="Travel generation returned an invalid response.",
            retryable=True,
        )

    return response
