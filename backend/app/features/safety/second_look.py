"""Asks the local model about messages in which the word lists found no emergency. Without the model nothing changes."""
from __future__ import annotations

import asyncio
import logging
import os
from functools import lru_cache
from typing import Any

from backend.app.core.observability import log_operation_failure
from backend.app.features.safety.emergency import Emergency

logger = logging.getLogger(__name__)
WAIT_SECONDS = 15.0  # shortcut: the model answers one request at a time, so a check may wait behind an answer; use a second worker when there are more users


@lru_cache(maxsize=1)
def model_client() -> Any:
    """``None`` without a configured service."""
    from backend.fine_tuning.v2.model_service import ModelClient

    url = os.getenv("ROAMORA_MODEL_URL", "").strip()
    return ModelClient(url) if url else None


async def second_look(message: str, model: Any) -> Emergency | None:
    if model is None:
        return None
    from backend.fine_tuning.v2.safeguards import written_language

    try:
        async with asyncio.timeout(WAIT_SECONDS):
            if not (kind := await asyncio.to_thread(model.find_danger, message)):
                return None
            language = written_language(message) or (await asyncio.to_thread(model.recognise, message)).language
    except Exception as error:  # a broken check must not stop the normal answer
        log_operation_failure(logger, operation="emergency_second_look", error=error)
        return None
    return Emergency((kind,), language)
