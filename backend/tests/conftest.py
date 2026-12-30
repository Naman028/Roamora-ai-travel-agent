"""For every backend test: the local .env decides nothing, and no provider is reached."""

from __future__ import annotations

from typing import Any

import httpx
import pytest


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    async def blocked(*_: Any, **__: Any) -> httpx.Response:
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", blocked)
    # Empty instead of deleted: importing the app reads .env, which fills only what is not set.
    for name in ("BACKEND_API_KEY", "WANDERLY_API_KEY", "ROAMORA_MODEL_URL"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("ROAMORA_ALLOW_V1", "true")  # many tests cover V1 or use its way in with a stand-in
    monkeypatch.setenv("BACKEND_ENV", "development")
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "public-key")
