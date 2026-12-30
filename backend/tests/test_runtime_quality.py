from __future__ import annotations

import logging
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.features.planner.data.guard import ProviderRefused
from backend.app.core.observability import (
    bind_request_id,
    log_operation_failure,
    reset_request_id,
)
from backend.app.core.runtime_health import (
    configured_preload_variant,
    runtime_readiness,
)
from backend.app.core.request_controls import generation_request_controller
from backend.app.features.accounts.auth import require_identity
from backend.app.features.safety.second_look import model_client
from backend.app.main import app


@pytest.fixture(autouse=True)
def reset_runtime_environment(monkeypatch):
    monkeypatch.setenv("BACKEND_PRELOAD_MODEL", "none")
    app.state.lifecycle_ready = False
    yield
    app.state.lifecycle_ready = False


def test_failure_log_keeps_safe_metadata_and_omits_exception_text(caplog):
    token = bind_request_id("request-safe-123")
    try:
        with caplog.at_level(logging.ERROR):
            log_operation_failure(
                logging.getLogger("runtime-quality-test"),
                operation="provider_call",
                error=RuntimeError("provider-secret-value"),
            )
    finally:
        reset_request_id(token)

    assert "operation=provider_call" in caplog.text
    assert "request_id=request-safe-123" in caplog.text
    assert "error_type=RuntimeError" in caplog.text
    assert "provider-secret-value" not in caplog.text


def test_liveness_is_stable_and_does_not_require_readiness():
    client = TestClient(app, raise_server_exceptions=False)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_tracks_lifecycle_without_invoking_generation(monkeypatch):
    def generation_must_not_run(*_args, **_kwargs):
        raise AssertionError("readiness must not invoke generation")

    monkeypatch.setattr(
        "backend.app.main.preload_model",
        generation_must_not_run,
    )
    client = TestClient(app, raise_server_exceptions=False)

    not_ready = client.get("/ready")
    app.state.lifecycle_ready = True
    ready = client.get("/ready")

    assert not_ready.status_code == 503
    assert not_ready.json()["status"] == "not_ready"
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "chat": "v1", "model_choice": True}
    monkeypatch.setenv("ROAMORA_MODEL_URL", "http://127.0.0.1:1")
    assert client.get("/ready").json() == {"status": "ready", "chat": "v2", "model_choice": False}, "the model server has one model"


def test_without_a_model_server_the_chat_is_off_and_production_is_not_ready(monkeypatch):
    monkeypatch.delenv("ROAMORA_ALLOW_V1")
    app.state.lifecycle_ready = True
    client = TestClient(app)
    assert client.get("/ready").json() == {"status": "ready", "chat": "off", "model_choice": False}

    monkeypatch.setenv("BACKEND_ENV", "production")
    monkeypatch.setenv("BACKEND_API_KEY", "configured-secret")
    refused = client.get("/ready")
    assert (refused.status_code, refused.json()["chat"]) == (503, "off")
    assert runtime_readiness(lifecycle_ready=True).failed_checks == ("chat_model",)


@pytest.mark.parametrize("url, allowed", [("", ""), ("", "yes"), ("http://127.0.0.1:1", "true")])
def test_v1_never_answers_without_the_choice_of_the_operator(monkeypatch, url, allowed):
    """No model server, or one that is down: an honest error. A call for help is still answered."""
    def never(*_args, **_kwargs):
        raise AssertionError("V1 must not run")

    monkeypatch.setattr("backend.app.services.generation_service.generate_travel_response", never)
    monkeypatch.setattr("backend.app.features.accounts.service.prepare_message", lambda *_args: None)
    monkeypatch.setitem(app.dependency_overrides, require_identity, uuid4)
    monkeypatch.setenv("ROAMORA_MODEL_URL", url)
    monkeypatch.setenv("ROAMORA_ALLOW_V1", allowed)
    generation_request_controller.reset()
    model_client.cache_clear()
    client = TestClient(app, raise_server_exceptions=False)
    saved = f"/account/conversations/{uuid4()}/messages"
    try:
        assert configured_preload_variant() is None
        for path, more in (("/chat", {}), ("/api/model/test", {}), (saved, {"operation_id": str(uuid4()), "expected_revision": 0})):
            refused = client.post(path, json={"message": "Weather in Rome", "model_variant": "base", **more})
            assert (refused.status_code, refused.json()["error"]["code"]) == (503, "MODEL_UNAVAILABLE"), path
        helped = client.post("/chat", json={"message": "My child cannot breathe"})
        assert helped.status_code == 200 and "emergency" in helped.json()["assistant_message"]
    finally:
        model_client.cache_clear()
        generation_request_controller.reset()


def test_a_wrong_model_server_address_stops_the_start(monkeypatch):
    monkeypatch.setenv("ROAMORA_MODEL_URL", "http://example.com:8765")
    model_client.cache_clear()
    with pytest.raises(ValueError, match="this computer"), TestClient(app):
        pass


def test_production_readiness_requires_backend_api_key(monkeypatch):
    monkeypatch.setenv("BACKEND_ENV", "production")

    missing_key = runtime_readiness(lifecycle_ready=True)
    monkeypatch.setenv("BACKEND_API_KEY", "configured-secret")
    configured = runtime_readiness(lifecycle_ready=True)

    assert missing_key.ready is False
    assert missing_key.failed_checks == ("api_key_configuration",)
    assert configured.ready is True


def test_preload_configuration_uses_exact_supported_values(monkeypatch):
    monkeypatch.setenv("BACKEND_PRELOAD_MODEL", "base")
    assert configured_preload_variant() == "base"

    monkeypatch.setenv("BACKEND_PRELOAD_MODEL", "fine_tuned")
    assert configured_preload_variant() == "fine_tuned"

    monkeypatch.setenv("BACKEND_PRELOAD_MODEL", "BASE")
    with pytest.raises(ValueError, match="invalid_backend_preload_model"):
        configured_preload_variant()


def test_openapi_documents_runtime_health_contracts():
    schema = app.openapi()

    assert schema["paths"]["/health"]["get"]["responses"]["200"]
    assert schema["paths"]["/ready"]["get"]["responses"]["503"]
    assert schema["paths"]["/api/health"]["get"]["deprecated"] is True


def test_python_dependency_files_are_exact_and_separated():
    backend_root = Path(__file__).resolve().parents[1]
    runtime_lines = _requirement_lines(backend_root / "requirements.txt")
    ci_lines = _requirement_lines(backend_root / "requirements-ci.txt")
    constraint_lines = _requirement_lines(
        backend_root / "constraints-runtime.txt"
    )

    assert all("==" in line for line in runtime_lines)
    assert all("==" in line for line in ci_lines)
    assert "anyio==4.14.2" in ci_lines
    assert not any(line.startswith("pytest==") for line in runtime_lines)
    assert any(line.startswith("pytest==") for line in ci_lines)
    assert "httpx2==2.12.0" in ci_lines
    assert "torch==2.13.0" in runtime_lines
    assert "transformers==5.25.1" in runtime_lines
    assert "protobuf==6.33.5" in runtime_lines
    assert constraint_lines == ["setuptools==84.1.0"]


def test_platform_launchers_preserve_the_cuda_runtime():
    backend_root = Path(__file__).resolve().parents[1]
    launchers = (
        backend_root / "start_backend_windows.ps1",
        backend_root / "start_backend_wsl.sh",
    )

    for launcher in launchers:
        content = launcher.read_text(encoding="utf-8")
        assert "https://download.pytorch.org/whl/cu126" in content
        assert "torch==2.13.0+cu126" in content
        assert "--no-deps" in content


def test_backend_logging_has_no_known_raw_data_patterns():
    backend_root = Path(__file__).resolve().parents[1]
    sources = list((backend_root / "app").rglob("*.py"))
    sources.append(backend_root / "fine_tuning" / "scripts" / "adapter_loader.py")
    combined = "\n".join(path.read_text(encoding="utf-8") for path in sources)

    banned_patterns = (
        "logger.exception(",
        "response.text",
        "response.url",
        "request.url",
        "DIRECT WEATHER CITY",
        "FLIGHT EXTRACTED ORIGIN",
        "FLIGHT EXTRACTED DESTINATION",
        "Local adapter   :",
    )
    assert all(pattern not in combined for pattern in banned_patterns)


def _requirement_lines(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
        and not line.lstrip().startswith(("#", "-"))
    ]


def test_the_log_names_why_a_provider_gave_nothing(caplog: pytest.LogCaptureFixture) -> None:
    refused = httpx.HTTPStatusError("https://places.test/?key=secret", request=httpx.Request("GET", "https://places.test"), response=httpx.Response(429))
    for error in (refused, ProviderRefused("paused"), OSError("secret")):
        log_operation_failure(logging.getLogger("test"), operation="places", error=error)
    assert "reason=429" in caplog.text and "reason=paused" in caplog.text and "reason=-" in caplog.text and "secret" not in caplog.text
