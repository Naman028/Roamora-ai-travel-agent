"""Plans against a disposable local PostgreSQL, see test_persistence_postgresql for ROAMORA_TEST_DATABASE_URL."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from datetime import date
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import DBAPIError

from backend.app.core.api_errors import ApiContractException
from backend.app.features.accounts import database
from backend.app.features.accounts import service as accounts
from backend.app.features.planner import service, talks
from backend.app.features.planner.contracts import (
    Add,
    DayWeather,
    Destination,
    Edit,
    OperationInput,
    PlanDetail,
    PlanError,
    PlanInput,
    PlanningContext,
    Preferences,
    Remove,
    Replan,
    Restore,
    SetLock,
    Undo,
)
from backend.tests.test_planner_engine import SOURCE, place

START = date(2027, 5, 3)


class Data:
    """Providers of a test. ``down`` makes every call fail."""

    down = False

    async def destination(self, name: str, country: str | None) -> Destination:
        if self.down:
            raise PlanError("place_unavailable")
        return Destination(name=name, country="DE", latitude=48.1, longitude=11.5)

    async def context(self, destination: Destination, start: date, days: int, preferences: Preferences) -> PlanningContext:
        if self.down:
            raise RuntimeError("private provider detail")
        # Fails if the caller still holds a connection or a lock.
        assert database.engine().pool.checkedout() == 0
        weather = {start: DayWeather(date=start, low=8, high=17, rain_chance=20, summary="Cloudy", source=SOURCE)}
        return PlanningContext(places=tuple(place(number) for number in range(1, 30)), travel=lambda a, b, mode: 10, weather=weather)


@pytest.fixture
def admin(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    value = os.getenv("ROAMORA_TEST_DATABASE_URL")
    if not value:
        pytest.skip("No disposable local PostgreSQL configured")
    url = make_url(value)
    assert url.host in {"localhost", "127.0.0.1", "::1"} and (url.database or "").startswith("roamora_test")
    from alembic import command
    from alembic.config import Config

    monkeypatch.setenv("MIGRATION_DATABASE_URL", value)
    config, engine, role = Config("backend/alembic.ini"), create_engine(url), f"roamora_test_{uuid4().hex}"
    command.upgrade(config, "0002_facts")
    command.upgrade(config, "head")
    try:
        # A real restricted login, so that the runtime checks of ``transaction`` run as in production.
        with engine.begin() as connection:
            connection.execute(text(f'CREATE ROLE "{role}" LOGIN NOSUPERUSER NOBYPASSRLS'))
            connection.execute(text(f'GRANT USAGE ON SCHEMA public TO "{role}"'))
            connection.execute(text(f'GRANT SELECT,INSERT,DELETE ON profiles,plans TO "{role}"'))
            connection.execute(text(f'GRANT UPDATE ON plans TO "{role}"'))
            connection.execute(text(f'GRANT SELECT,INSERT ON plan_versions TO "{role}"'))
        monkeypatch.setenv("DATABASE_URL", url.set(username=role).render_as_string(hide_password=False))
        database.engine.cache_clear()
        yield engine
    finally:
        if database.engine.cache_info().currsize:
            database.engine().dispose()
        database.engine.cache_clear()
        command.downgrade(config, "0002_facts")
        assert not {"plans", "plan_versions"} & set(inspect(engine).get_table_names())
        command.downgrade(config, "base")
        with engine.begin() as connection:
            connection.execute(text(f'DROP OWNED BY "{role}"'))
            connection.execute(text(f'DROP ROLE "{role}"'))
        engine.dispose()


def create(owner: UUID, data: Data) -> PlanDetail:
    return asyncio.run(service.create_plan(owner, PlanInput(title="Trip", destination="Munich", start_date=START, days=2), data))


def send(owner: UUID, plan: PlanDetail, operation: object, data: Data, *, version: int | None = None, operation_id: UUID | None = None) -> PlanDetail:
    command = OperationInput(operation_id=operation_id or uuid4(), expected_version=version or plan.version, operation=operation)
    return asyncio.run(service.change_plan(owner, plan.id, command, data))


def refused(code: str, call: object) -> None:
    with pytest.raises((ApiContractException, PlanError)) as error:
        call()
    assert error.value.code == code


def test_create_change_and_repeat(admin: Engine) -> None:
    owner, data = uuid4(), Data()
    plan = create(owner, data)
    assert (plan.version, plan.can_undo, plan.changes, [item.operation for item in plan.versions]) == (1, False, [], ["create"])
    assert all(day.stops for day in plan.itinerary.days) and plan.itinerary.days[0].weather
    identifier, edit = uuid4(), Remove(stop_id=plan.itinerary.days[0].stops[0].id)
    preview = asyncio.run(service.preview_plan(owner, plan.id, OperationInput(operation_id=identifier, expected_version=1, operation=edit), data))
    changed = send(owner, plan, edit, data, operation_id=identifier)
    assert preview.version == 1 and preview.itinerary == changed.itinerary and preview.changes == changed.changes
    assert changed.version == 2 and changed.can_undo and "removed" in {item.change for item in changed.changes}
    # The answer of the first request got lost, and the plan has moved on since.
    later = send(owner, changed, SetLock(stop_id=changed.itinerary.days[1].stops[0].id, locked=True), data)
    again = send(owner, plan, edit, data, operation_id=identifier)
    assert (again.version, again.itinerary) == (2, changed.itinerary) and len(again.versions) == 3
    refused("OPERATION_CONFLICT", lambda: send(owner, later, Undo(), data, operation_id=identifier))
    refused("VERSION_CONFLICT", lambda: send(owner, plan, Undo(), data))
    assert asyncio.run(service.plan_detail(owner, plan.id, data)).itinerary == later.itinerary
    offered = asyncio.run(service.places(owner, plan.id, data))
    used = {stop.place.id for day in later.itinerary.days for stop in day.stops if stop.place}
    assert offered.items and not used & {item.id for item in offered.items}


def test_a_repeated_creation_makes_one_plan_and_plans_are_limited(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    owner, data = uuid4(), Data()
    request = PlanInput(operation_id=uuid4(), title="Trip", destination="Munich", start_date=START, days=2)
    first, second = (asyncio.run(service.create_plan(owner, request, data)) for _ in range(2))
    assert first.id == second.id and len(service.list_plans(owner, 0).items) == 1
    refused("OPERATION_CONFLICT", lambda: asyncio.run(service.create_plan(owner, request.model_copy(update={"days": 3}), data)))
    assert service.country(owner, first.id) == first.itinerary.destination.country
    monkeypatch.setattr(service, "MAX_PLANS", 1)
    refused("PLAN_LIMIT", lambda: create(owner, data))
    talks.keep(owner, first.id, "said")
    service.delete_plan(owner, first.id)
    assert talks.recall(owner, first.id) is None


def test_undo_walks_back_and_restore_goes_anywhere(admin: Engine) -> None:
    owner, data = uuid4(), Data()
    first = create(owner, data)
    refused("nothing_to_undo", lambda: send(owner, first, Undo(), data))
    second = send(owner, first, Add(day=0, title="A", start=1200), data)
    third = send(owner, second, Add(day=1, title="B", start=1200), data)
    back = send(owner, third, Undo(), data)
    assert (back.version, back.itinerary, back.can_undo) == (4, second.itinerary, True)
    start = send(owner, back, Undo(), data)
    assert (start.version, start.itinerary, start.can_undo) == (5, first.itinerary, False)
    # A change after an undo is undone to the state in which it was made.
    fresh = send(owner, start, Add(day=1, title="C", start=1200), data)
    undone = send(owner, fresh, Undo(), data)
    assert undone.itinerary == first.itinerary and not undone.can_undo
    restored = send(owner, undone, Restore(version=3), data)
    assert restored.itinerary == third.itinerary
    assert send(owner, restored, Undo(), data).itinerary == first.itinerary
    refused("unknown_version", lambda: send(owner, restored, Restore(version=400), data, version=9))


def test_edits_work_while_providers_are_down(admin: Engine) -> None:
    owner, data = uuid4(), Data()
    plan = create(owner, data)
    data.down = True
    stop = plan.itinerary.days[0].stops[0]
    noted = send(owner, plan, Edit(stop_id=stop.id, note="Bring the tickets"), data)
    locked = send(owner, noted, SetLock(stop_id=stop.id, locked=True), data)
    assert locked.itinerary.days[0].stops[0].note == "Bring the tickets" and "provider_unavailable" in {item.code for item in locked.notices}
    refused("place_unavailable", lambda: send(owner, locked, Replan(days=[0]), data))
    assert send(owner, locked, Undo(), data).itinerary == noted.itinerary
    refused("place_unavailable", lambda: create(owner, data))


def test_owner_isolation_append_only_and_cascade(admin: Engine) -> None:
    owner, other, data = uuid4(), uuid4(), Data()
    plan = create(owner, data)
    create(other, data)
    refused("NOT_FOUND", lambda: asyncio.run(service.plan_detail(other, plan.id, data)))
    refused("NOT_FOUND", lambda: send(other, plan, Undo(), data))
    refused("NOT_FOUND", lambda: service.delete_plan(other, plan.id))
    assert [item.id for item in service.list_plans(owner, 0).items] == [plan.id]
    with database.transaction(other) as session:  # without any filter in the query
        assert session.scalar(text("SELECT count(*) FROM plans")) == 1 and session.scalar(text("SELECT count(*) FROM plan_versions")) == 1
    copy = "INSERT INTO plan_versions SELECT plan_id, 2, {owner}, 1, 'x', gen_random_uuid(), digest, {snapshot}, now() FROM plan_versions WHERE plan_id = '{plan}'"
    with admin.connect() as connection:
        for statement, reason in (
            (copy.format(owner=f"'{other}'::uuid", snapshot="snapshot", plan=plan.id), "foreign key"),
            (copy.format(owner="owner_id", snapshot="to_json(repeat('x', 262144))", plan=plan.id), "check constraint"),
            ("UPDATE plan_versions SET operation = 'x'", "plan versions cannot be changed"),
        ):
            with pytest.raises(DBAPIError, match=reason):
                connection.execute(text(statement))
            connection.rollback()
    service.delete_plan(owner, plan.id)
    create(owner, data)
    accounts.delete_data(owner)
    with admin.connect() as connection:
        assert connection.execute(text("SELECT DISTINCT owner_id FROM plan_versions UNION SELECT owner_id FROM plans")).scalars().all() == [other]
        assert connection.execute(text("SELECT bool_and(relrowsecurity AND relforcerowsecurity) FROM pg_class WHERE relname IN ('plans','plan_versions')")).scalar()


def test_two_changes_at_once_save_only_one(admin: Engine) -> None:
    owner, data = uuid4(), Data()
    plan = create(owner, data)
    command = OperationInput(operation_id=uuid4(), expected_version=1, operation=Add(day=0, title="A", start=1200))
    rival = OperationInput(operation_id=uuid4(), expected_version=1, operation=Add(day=0, title="B", start=1200))

    async def race() -> list[object]:
        return await asyncio.gather(*(service.change_plan(owner, plan.id, item, data) for item in (command, rival)), return_exceptions=True)

    # Both have read version 1 before either of them writes.
    ready = asyncio.Barrier(2)
    collect = data.context

    async def together(*values: object) -> PlanningContext:
        await ready.wait()
        return await collect(*values)

    data.context = together
    results = asyncio.run(race())
    assert sorted(type(item).__name__ for item in results) == ["ApiContractException", "PlanDetail"]
    assert next(item for item in results if isinstance(item, ApiContractException)).code == "VERSION_CONFLICT"


def test_the_table_owner_is_not_accepted_as_runtime_role(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    owner_role = f"roamora_test_{uuid4().hex}"
    with admin.begin() as connection:
        connection.execute(text(f'CREATE ROLE "{owner_role}" LOGIN NOSUPERUSER NOBYPASSRLS'))
        connection.execute(text(f'ALTER TABLE plan_versions OWNER TO "{owner_role}"'))
    try:
        monkeypatch.setenv("DATABASE_URL", admin.url.set(username=owner_role).render_as_string(hide_password=False))
        database.engine.cache_clear()
        refused("UNSAFE_DATABASE_ROLE", lambda: service.list_plans(uuid4(), 0))
        database.engine().dispose()
    finally:
        with admin.begin() as connection:
            connection.execute(text("ALTER TABLE plan_versions OWNER TO CURRENT_USER"))
            connection.execute(text(f'DROP ROLE "{owner_role}"'))
