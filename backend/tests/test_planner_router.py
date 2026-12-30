from __future__ import annotations

from collections.abc import Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.features.accounts.auth import require_identity
from backend.app.features.accounts.request_boundary import MAX_ACCOUNT_BODY_BYTES
from backend.app.features.planner import service
from backend.app.features.planner.contracts import PlanError, PlanList
from backend.app.features.planner.router import MESSAGES
from backend.app.main import app

BASE = "/account/plans"
OPERATION = {"operation_id": str(uuid4()), "expected_version": 1, "operation": {"op": "undo"}}


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def test_every_route_needs_a_signed_in_owner(client: TestClient) -> None:
    plan = f"{BASE}/{uuid4()}"
    new = {"title": "Trip", "destination": "Munich", "start_date": "2027-05-03", "days": 2}
    calls = [
        ("GET", BASE, None),
        ("POST", BASE, new),
        ("GET", plan, None),
        ("DELETE", plan, None),
        ("POST", f"{plan}/operations", OPERATION),
        ("POST", f"{plan}/preview", OPERATION),
        ("GET", f"{plan}/places", None),
        ("GET", f"{plan}/suggestions", None),
        ("GET", f"{plan}/stops/{uuid4()}/alternatives", None),
    ]
    for method, path, body in calls:
        answer = client.request(method, path, json=body)
        assert (answer.status_code, answer.json()["error"]["code"]) == (401, "LOGIN_REQUIRED"), path


def test_api_key_is_checked(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BACKEND_API_KEY", "test-only")
    app.dependency_overrides[require_identity] = uuid4
    assert client.get(BASE).status_code == 401
    monkeypatch.setattr(service, "list_plans", lambda owner, offset: PlanList(items=[]))
    assert client.get(BASE, headers={"X-API-Key": "test-only"}).json() == {"items": []}


def test_planner_errors_use_the_shared_shape(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    app.dependency_overrides[require_identity] = uuid4
    expected = {"unknown_stop": 404, "place_not_found": 404, "place_unavailable": 503, "place_ambiguous": 409, "stop_locked": 409, "nothing_to_undo": 409}
    for code, status in expected.items():

        async def fail(*values: object, code: str = code) -> None:
            raise PlanError(code, "private")

        monkeypatch.setattr(service, "change_plan", fail)
        answer = client.post(f"{BASE}/{uuid4()}/operations", json=OPERATION)
        error = answer.json()["error"]
        assert (answer.status_code, error["code"], error["retryable"]) == (status, code.upper(), status == 503)
        assert error["message"].startswith(MESSAGES[code])


def test_requests_that_ask_providers_are_limited_per_user(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    owners = [uuid4(), uuid4()]
    current = owners[0]
    app.dependency_overrides[require_identity] = lambda: current
    monkeypatch.setenv("PLANNER_RATE_LIMIT_PER_MINUTE", "2")

    async def missing(*_: object) -> None:
        raise PlanError("unknown_stop")

    monkeypatch.setattr(service, "suggestions", missing)
    path = f"{BASE}/{uuid4()}/suggestions"
    assert [client.get(path).status_code for _ in range(3)] == [404, 404, 429]
    current = owners[1]
    assert client.get(path).status_code == 404


def test_body_limit_and_validation(client: TestClient) -> None:
    app.dependency_overrides[require_identity] = uuid4
    path = f"{BASE}/{uuid4()}/operations"
    assert client.post(path, content=b"a" * (MAX_ACCOUNT_BODY_BYTES + 1), headers={"content-type": "application/json"}).status_code == 413
    assert client.post(path, content="{}", headers={"content-type": "text/plain"}).status_code == 415
    for operation in ({"op": "delete_everything"}, {"op": "add", "day": 0}, {"op": "remove", "stop_id": str(uuid4()), "extra": 1}):
        answer = client.post(path, json={**OPERATION, "operation": operation})
        assert (answer.status_code, answer.json()["error"]["code"]) == (422, "VALIDATION_ERROR")
    late = {"title": "Trip", "destination": "Munich", "start_date": "9999-12-31", "days": 2}
    assert client.post(BASE, json=late).json()["error"]["code"] == "INVALID_DATE"
