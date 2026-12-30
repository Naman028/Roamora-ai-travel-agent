from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal, cast, get_args

from pydantic import BaseModel, Field

from backend.app.core.security import configured_api_key, is_production_environment
from backend.app.models.chat_models import ModelVariant


def chat_model() -> Literal["v2", "v1", "off"]:
    """What answers the chat. The older built-in V1 only if the operator asked for it, and never beside or instead of a model server."""

    if os.getenv("ROAMORA_MODEL_URL", "").strip():
        return "v2"
    return "v1" if os.getenv("ROAMORA_ALLOW_V1", "").strip().lower() == "true" else "off"


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    chat: Literal["v2", "v1", "off"] = Field(default_factory=chat_model)  # what is set up, not whether it answers right now
    # Only the older built-in model comes in two versions. With the model server there is nothing to choose.
    model_choice: bool = Field(default_factory=lambda: chat_model() == "v1")


@dataclass(frozen=True)
class ReadinessReport:
    ready: bool
    failed_checks: tuple[str, ...] = ()


def configured_preload_variant() -> ModelVariant | None:
    """Which version of the older built-in model to load at the start. None of them unless it answers the chat."""

    if chat_model() != "v1":
        return None
    value = os.getenv("BACKEND_PRELOAD_MODEL", "fine_tuned").strip()
    if value == "none":
        return None
    if value not in get_args(ModelVariant):
        raise ValueError("invalid_backend_preload_model")
    return cast(ModelVariant, value)


def runtime_readiness(*, lifecycle_ready: bool) -> ReadinessReport:
    """Evaluate cheap provider-neutral readiness checks without generation."""

    failed_checks: list[str] = []
    if not lifecycle_ready:
        failed_checks.append("lifecycle")

    try:
        configured_preload_variant()
    except ValueError:
        failed_checks.append("preload_configuration")

    if is_production_environment() and configured_api_key() is None:
        failed_checks.append("api_key_configuration")
    if is_production_environment() and chat_model() == "off":
        failed_checks.append("chat_model")

    return ReadinessReport(
        ready=not failed_checks,
        failed_checks=tuple(failed_checks),
    )
