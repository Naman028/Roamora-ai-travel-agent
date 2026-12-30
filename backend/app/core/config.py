"""Central configuration for the Wanderly backend."""

import logging
import os
from pathlib import Path

from dotenv import load_dotenv


BACKEND_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = BACKEND_ROOT / ".env"


def _load_environment() -> None:
    # Never the example file: it says "development", which would open a server that has no .env.
    load_dotenv(ENV_PATH, override=False)
    # Fixed here because the model loader reads the example file later, without overriding what is set.
    os.environ.setdefault("BACKEND_ENV", "production")


def get_api_key(service_name: str) -> str:
    """Get API key for a specific service"""
    return os.getenv(service_name, "")


def load_dotenv_and_get_env() -> None:
    """Load backend environment variables without overriding process values."""
    _load_environment()


_load_environment()
logging.getLogger("httpx").setLevel(logging.WARNING)  # at INFO it writes request addresses, and some hold provider keys
