from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from functools import lru_cache
from types import SimpleNamespace
from uuid import uuid4

import asyncio
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from backend.app.core.api_errors import ApiContractException
from backend.app.features.accounts import auth, service
from backend.app.features.accounts.contracts import MessageInput
from backend.app.features.accounts.models import Base, Conversation, Message, Profile, Trip, TripVersion
from backend.app.features.planner import service as planner
from backend.app.features.planner.contracts import Add, Destination, Edit, OperationInput, PlanInput
from backend.app.main import app
from backend.app.models.chat_models import ChatResponse, DashboardPayload, ItineraryItem
from backend.app.services.inference_scheduler import InferenceScheduler


@pytest.fixture
def store(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})  # one database for every thread

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)

    @contextmanager
    def transaction(owner):
        with Session(engine, expire_on_commit=False) as session, session.begin():
            yield session

    monkeypatch.setattr(service, "transaction", transaction)
    owner = uuid4()
    other = uuid4()
    with transaction(owner) as session:
        session.add_all([Profile(id=owner), Profile(id=other)])
        session.flush()
        conversation = Conversation(owner_id=owner, title="Trip")
        session.add(conversation)
        session.flush()
        identifier = conversation.id
    yield owner, other, identifier, transaction
    engine.dispose()


def response():
    return ChatResponse(
        session_id="isolated",
        selected_model="base",
        adapter_loaded=False,
        parse_success=True,
        fallback_used=False,
        retry_used=False,
        assistant_message="Draft",
        dashboard_payload=DashboardPayload(intent="plan", trip_summary={"destination": "Berlin"}, itinerary=[ItineraryItem(day=1, activity="Walk")]),
    )


def command(revision=0, operation=None):
    return MessageInput(message="Plan a trip", model_variant="base", operation_id=operation or uuid4(), expected_revision=revision)


def test_saved_pair_retrieval_idempotency_and_ownership(store):
    owner, other, identifier, transaction = store
    request = command()
    result = service.save_message(owner, identifier, request, response())
    assert result.conversation_revision == 1
    recovered = service.prepare_message(owner, identifier, request)
    assert recovered is not None
    assert recovered.assistant_message.id == result.assistant_message.id
    assert service.save_message(owner, identifier, request, response()).assistant_message.id == result.assistant_message.id
    detail = service.conversation_detail(owner, identifier)
    assert [item.role for item in detail.messages] == ["user", "assistant"]
    assert detail.messages[1].response == response()
    with pytest.raises(ApiContractException) as denied:
        service.conversation_detail(other, identifier)
    assert denied.value.status_code == 404
    with transaction(owner) as session:
        assert len(list(session.scalars(select(Message)))) == 2


def test_revision_conflict_and_operation_reuse(store):
    owner, _, identifier, _ = store
    request = command()
    service.save_message(owner, identifier, request, response())
    with pytest.raises(ApiContractException) as stale:
        service.save_message(owner, identifier, command(), response())
    assert stale.value.code == "REVISION_CONFLICT"
    for change in ({"message": "Different"}, {"model_variant": "fine_tuned"}):
        with pytest.raises(ApiContractException) as reused:
            service.prepare_message(owner, identifier, request.model_copy(update=change))
        assert reused.value.code == "OPERATION_CONFLICT"


def test_generation_failure_and_deleted_conversation_never_save(store):
    owner, _, identifier, transaction = store
    assert service.prepare_message(owner, identifier, command()) is None
    with transaction(owner) as session:
        assert not list(session.scalars(select(Message)))
    service.delete_data(owner)
    with pytest.raises(ApiContractException) as deleted:
        service.save_message(owner, identifier, command(), response())
    assert deleted.value.status_code == 404
    with transaction(owner) as session:
        assert session.get(Profile, owner) is None


def test_trips_immutable_versions_and_source_ownership(store):
    owner, other, identifier, transaction = store
    result = service.save_message(owner, identifier, command(), response())
    source = result.assistant_message.id
    with pytest.raises(ApiContractException):
        service.create_trip(other, "Stolen", source)
    with pytest.raises(ApiContractException):
        service.create_trip(owner, "Wrong role", result.user_message.id)
    trip = service.create_trip(owner, "Draft", source)
    version = service.append_version(owner, trip.id, source, 1)
    assert version.version == 2
    with pytest.raises(ApiContractException) as stale:
        service.append_version(owner, trip.id, source, 1)
    assert stale.value.code == "VERSION_CONFLICT"
    service.delete_conversation(owner, identifier)
    detail = service.trip_detail(owner, trip.id)
    assert len(detail.versions) == 2
    assert all(item.snapshot == response() for item in detail.versions)
    service.delete_data(owner)
    with transaction(owner) as session:
        assert not list(session.scalars(select(TripVersion)))


def test_conversations_and_trips_have_a_last_revision(store):
    owner, _, identifier, transaction = store
    source = service.save_message(owner, identifier, command(), response()).assistant_message.id
    empty = response().model_copy(update={"dashboard_payload": DashboardPayload(intent="plan")})
    without = service.save_message(owner, identifier, command(1), empty).assistant_message.id
    trip = service.create_trip(owner, "Draft", source)
    with transaction(owner) as session:
        session.get(Conversation, identifier).revision = session.get(Trip, trip.id).version = 100
    for code, call in {
        "CONVERSATION_LIMIT": lambda: service.save_message(owner, identifier, command(100), response()),
        "VERSION_LIMIT": lambda: service.append_version(owner, trip.id, source, 100),
        "ITINERARY_REQUIRED": lambda: service.create_trip(owner, "Empty", without),
    }.items():
        with pytest.raises(ApiContractException) as refused:
            call()
        assert refused.value.code == code


def test_plan_versions_without_providers(store, monkeypatch):
    owner, other, _, transaction = store
    monkeypatch.setattr(planner, "transaction", transaction)

    class Down:
        async def destination(self, name, country):
            return Destination(name=name, country="DE", latitude=48, longitude=11)

        async def context(self, *_):
            raise RuntimeError("private provider detail")

    def change(operation, version, *, who=owner, operation_id=None):
        return asyncio.run(planner.change_plan(who, plan.id, OperationInput(operation_id=operation_id or uuid4(), expected_version=version, operation=operation), Down()))

    def refused(code, call):
        with pytest.raises(ApiContractException) as error:
            call()
        assert error.value.code == code

    plan = asyncio.run(planner.create_plan(owner, PlanInput(title="Trip", destination="Munich", start_date=date(2027, 5, 3), days=1), Down()))
    assert "provider_unavailable" in {notice.code for notice in plan.notices}
    added = change(Add(day=0, title="Opera", start=1200, cost_cents=900), 1)
    stop, again = added.itinerary.days[0].stops[0], uuid4()
    assert change(Edit(stop_id=stop.id, note="x"), 2, operation_id=again).itinerary.days[0].stops[0].cost_cents == 900
    refused("OPERATION_CONFLICT", lambda: change(Edit(stop_id=stop.id, note="x", cost_cents=None), 2, operation_id=again))
    refused("VERSION_CONFLICT", lambda: change(Edit(stop_id=stop.id, note="y"), 2))
    refused("NOT_FOUND", lambda: change(Edit(stop_id=stop.id, note="y"), 3, who=other))
    monkeypatch.setattr(planner, "MAX_SNAPSHOT_BYTES", 100)
    refused("PLAN_TOO_LARGE", lambda: change(Edit(stop_id=stop.id, note="y"), 3))
    monkeypatch.setattr(planner, "MAX_VERSIONS", 3)
    refused("VERSION_LIMIT", lambda: change(Edit(stop_id=stop.id, note="y"), 3))


def test_model_mismatch_and_size_do_not_persist(store):
    owner, _, identifier, _ = store
    wrong = response().model_copy(update={"selected_model": "fine_tuned"})
    with pytest.raises(ApiContractException) as mismatch:
        service.save_message(owner, identifier, command(), wrong)
    assert mismatch.value.code == "MODEL_MISMATCH"
    oversized = response().model_copy(update={"assistant_message": "x" * 50000})
    with pytest.raises(ApiContractException) as size:
        service.save_message(owner, identifier, command(), oversized)
    assert size.value.code == "RESPONSE_TOO_LARGE"
    assert service.conversation_detail(owner, identifier).messages == []


def test_equal_clock_preserves_user_assistant_order(store, monkeypatch):
    owner, _, identifier, _ = store
    monkeypatch.setattr(service, "now", lambda: datetime(2026, 1, 1, tzinfo=timezone.utc))
    service.save_message(owner, identifier, command(), response())
    service.save_message(owner, identifier, command(revision=1), response())
    assert [item.role for item in service.conversation_detail(owner, identifier).messages] == ["user", "assistant", "user", "assistant"]


def test_verified_identity_remote_checks_and_revocation(monkeypatch):
    identifier = uuid4()

    def success(request):
        assert request.url == "https://project.supabase.co/auth/v1/user"
        assert request.headers["authorization"] == "Bearer token"
        return httpx.Response(200, json={"id": str(identifier)})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(auth.httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(success), **kwargs))
    assert asyncio.run(auth.require_identity("Bearer token")) == identifier

    def denied(request):
        return httpx.Response(401)

    monkeypatch.setattr(auth.httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(denied), **kwargs))
    with pytest.raises(ApiContractException) as revoked:
        asyncio.run(auth.require_identity("Bearer token"))
    assert revoked.value.code == "LOGIN_REQUIRED"


def test_identity_malformed_timeout_and_missing_header_fail_safe(monkeypatch):
    with pytest.raises(ApiContractException):
        asyncio.run(auth.require_identity(None))
    real_client = httpx.AsyncClient

    def invalid(request):
        return httpx.Response(200, json={"id": "invalid"})

    monkeypatch.setattr(auth.httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(invalid), **kwargs))
    with pytest.raises(ApiContractException) as malformed:
        asyncio.run(auth.require_identity("Bearer token"))
    assert malformed.value.code == "IDENTITY_UNAVAILABLE"

    def timeout(request):
        raise httpx.ReadTimeout("secret payload")

    monkeypatch.setattr(auth.httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(timeout), **kwargs))
    with pytest.raises(ApiContractException) as timed:
        asyncio.run(auth.require_identity("Bearer token"))
    assert "secret" not in timed.value.public_message


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (httpx.Response(500, json={"id": str(uuid4())}), "IDENTITY_UNAVAILABLE"),
        (httpx.Response(403), "LOGIN_REQUIRED"),
        (httpx.Response(200, content=b" " * 65537), "IDENTITY_INVALID"),
    ],
)
def test_only_a_small_and_successful_answer_is_an_identity(monkeypatch, answer, code):
    real_client = httpx.AsyncClient
    monkeypatch.setattr(auth.httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(lambda _: answer), **kwargs))
    with pytest.raises(ApiContractException) as refused:
        asyncio.run(auth.require_identity("Bearer token"))
    assert refused.value.code == code


@pytest.mark.parametrize("url", ["", "http://project.supabase.co", "https://user@project.supabase.co", "https://project.supabase.co/other"])
def test_a_login_is_never_sent_to_a_doubtful_address(monkeypatch, url):
    monkeypatch.setenv("SUPABASE_URL", url)
    with pytest.raises(ApiContractException) as refused:
        asyncio.run(auth.require_identity("Bearer token"))
    assert refused.value.code == "ACCOUNT_UNAVAILABLE"


@pytest.mark.parametrize("operation", ["prepare", "save", "delete", "list"])
def test_conversation_operations_enforce_owner(store, operation):
    owner, other, identifier, _ = store
    if operation == "list":
        assert service.list_conversations(other, 0).items == []
        return
    with pytest.raises(ApiContractException) as denied:
        if operation == "prepare":
            service.prepare_message(other, identifier, command())
        elif operation == "save":
            service.save_message(other, identifier, command(), response())
        else:
            service.delete_conversation(other, identifier)
    assert denied.value.status_code == 404
    assert service.conversation_detail(owner, identifier).messages == []


@pytest.mark.parametrize("operation", ["detail", "append", "delete", "list"])
def test_trip_operations_enforce_owner(store, operation):
    owner, other, identifier, _ = store
    result = service.save_message(owner, identifier, command(), response())
    trip = service.create_trip(owner, "Owned", result.assistant_message.id)
    if operation == "list":
        assert service.list_trips(other, 0).items == []
        assert [(item.id, item.destination) for item in service.list_trips(owner, 0).items] == [(trip.id, "Berlin")]
        return
    with pytest.raises(ApiContractException) as denied:
        if operation == "detail":
            service.trip_detail(other, trip.id)
        elif operation == "append":
            service.append_version(other, trip.id, result.assistant_message.id, 1)
        else:
            service.delete_trip(other, trip.id)
    assert denied.value.status_code == 404
    assert service.trip_detail(owner, trip.id).version == 1


def test_composite_foreign_key_rejects_cross_owner_child(store):
    from sqlalchemy.exc import IntegrityError

    owner, other, identifier, transaction = store
    with pytest.raises(IntegrityError), transaction(other) as session:
        session.add(Message(owner_id=other, conversation_id=identifier, operation_id=uuid4(), sequence=0, role="user", content="Denied", model_variant="base", response=None))
        session.flush()
    assert service.conversation_detail(owner, identifier).messages == []


def test_save_flush_failure_rolls_back_pair_and_revision(store, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError

    owner, _, identifier, _ = store
    original = Session.flush

    def failed_flush(session, objects=None):
        if any(isinstance(item, Message) for item in session.new):
            raise SQLAlchemyError("private-database-details")
        return original(session, objects)

    monkeypatch.setattr(Session, "flush", failed_flush)
    with pytest.raises(SQLAlchemyError):
        service.save_message(owner, identifier, command(), response())
    monkeypatch.setattr(Session, "flush", original)
    detail = service.conversation_detail(owner, identifier)
    assert detail.messages == [] and detail.revision == 0


def test_storage_configuration_failure_is_safe(monkeypatch):
    from backend.app.features.accounts import database

    database.engine.cache_clear()
    monkeypatch.setenv("DATABASE_URL", "sqlite:///private-path")
    with pytest.raises(ApiContractException) as denied:
        database.engine()
    assert denied.value.code == "ACCOUNT_UNAVAILABLE"
    assert "private-path" not in denied.value.public_message
    database.engine.cache_clear()


def test_account_api_requires_bearer_even_without_shared_key():
    from fastapi.testclient import TestClient
    from backend.app.main import app

    client = TestClient(app, raise_server_exceptions=False)
    result = client.get("/account/conversations")
    assert result.status_code == 401
    assert result.json()["error"]["code"] == "LOGIN_REQUIRED"


def test_delete_data_does_not_delete_another_owners_records(store):
    owner, other, identifier, transaction = store
    result = service.save_message(owner, identifier, command(), response())
    trip = service.create_trip(owner, "Owned", result.assistant_message.id)
    service.delete_data(other)
    assert len(service.conversation_detail(owner, identifier).messages) == 2
    assert service.trip_detail(owner, trip.id).versions[0].snapshot == response()
    with transaction(owner) as session:
        assert session.get(Profile, owner) is not None
        assert session.get(Profile, other) is None


@pytest.mark.parametrize("used", [True, False])
def test_shutdown_closes_the_database_only_if_it_was_used(monkeypatch, used):
    closed = []
    monkeypatch.setenv("BACKEND_PRELOAD_MODEL", "none")
    engine = lru_cache(maxsize=1)(lambda: SimpleNamespace(dispose=lambda: closed.append(True)))
    monkeypatch.setattr("backend.app.main.engine", engine)
    # Its own scheduler: the shared one would stay closed for every later test.
    monkeypatch.setattr("backend.app.main.start_inference_scheduler", InferenceScheduler)
    with TestClient(app):
        if used:
            engine()
    assert closed == [True] * used and engine.cache_info().currsize == used
