from __future__ import annotations

import ssl
from functools import lru_cache

import httpx


@lru_cache(maxsize=1)
def tls_context() -> ssl.SSLContext:
    """One for all provider clients. Without it every new client reads the certificate file again and holds up the event loop."""
    return httpx.create_ssl_context()
