from __future__ import annotations

import asyncio
import os
from uuid import UUID
from urllib.parse import urlsplit

import httpx
from fastapi import Header
from pydantic import BaseModel, ConfigDict, ValidationError

from backend.app.core.api_errors import ApiContractException
from backend.app.core.tls import tls_context


def failure(status: int, code: str, message: str) -> ApiContractException:
    return ApiContractException(status_code=status, code=code, message=message, retryable=status >= 500)


class VerifiedIdentity(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: UUID


async def require_identity(authorization: str | None = Header(default=None)) -> UUID:
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.query or parsed.fragment or parsed.path or not key:
        raise failure(503, "ACCOUNT_UNAVAILABLE", "Account services are not configured.")
    if not authorization or not authorization.isascii() or not authorization.startswith("Bearer ") or not 8 <= len(authorization) <= 8192:
        raise failure(401, "LOGIN_REQUIRED", "Please sign in again.")
    try:
        async with asyncio.timeout(10), httpx.AsyncClient(timeout=8, follow_redirects=False, verify=tls_context()) as client:
            async with client.stream("GET", f"{url}/auth/v1/user", headers={"Authorization": authorization, "apikey": key}) as response:
                if response.status_code in {401, 403}:
                    raise failure(401, "LOGIN_REQUIRED", "Please sign in again.")
                if response.status_code != 200:
                    raise failure(503, "IDENTITY_UNAVAILABLE", "Sign-in verification is temporarily unavailable.")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 65536:
                        raise failure(502, "IDENTITY_INVALID", "Sign-in verification returned an invalid response.")
                return VerifiedIdentity.model_validate_json(bytes(body)).id
    except (httpx.HTTPError, ValidationError, TimeoutError) as exc:
        raise failure(503, "IDENTITY_UNAVAILABLE", "Sign-in verification is temporarily unavailable.") from exc
