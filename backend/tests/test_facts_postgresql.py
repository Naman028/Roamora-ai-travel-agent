"""Rules the database itself enforces. Needs ROAMORA_TEST_DATABASE_URL, see test_persistence_postgresql."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

sqlalchemy = pytest.importorskip("sqlalchemy")
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import Connection, Engine, make_url  # noqa: E402
from sqlalchemy.exc import DBAPIError  # noqa: E402

from backend.app.features.facts import manage  # noqa: E402
from backend.app.features.facts.store import DatabaseFacts  # noqa: E402

REVIEWER = "Test reviewer"


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    value = os.getenv("ROAMORA_TEST_DATABASE_URL")
    if not value:
        pytest.skip("No disposable local PostgreSQL configured")
    url = make_url(value)
    assert url.host in {"localhost", "127.0.0.1", "::1"} and (url.database or "").startswith("roamora_test")
    from alembic import command
    from alembic.config import Config

    monkeypatch.setenv("MIGRATION_DATABASE_URL", value)
    config, engine = Config("backend/alembic.ini"), create_engine(url)
    command.upgrade(config, "head")
    try:
        yield engine
    finally:
        command.downgrade(config, "base")
        engine.dispose()


def folder(
    path: Path, value: dict[str, object], *, agrees: bool = True, kind: str = "government", topic: str = "emergency", verified: str | None = None, reuse: str = "open"
) -> Path:
    (path / "countries").mkdir(parents=True, exist_ok=True)
    source = {"title": "T", "url": "https://example.org/x", "authority": "A", "kind": kind, "licence": "L", "reuse": reuse}
    (path / "sources.json").write_text(json.dumps({"one": source, "two": source}), encoding="utf-8")
    day = verified or str(datetime.now(UTC).date())
    evidence = [{"source": "one", "quote": "q", "retrieved_on": day}, {"source": "two", "quote": "q", "retrieved_on": day, "agrees": agrees}]
    (path / "countries" / "CL.json").write_text(
        json.dumps(
            {
                "country": "CL",
                "entries": [{"topic": topic, "value": value, "verified_on": day, "evidence": evidence}],
                "missing": {item: "none" for item in manage.TOPICS if item != topic},
            }
        ),
        encoding="utf-8",
    )
    return path


def rows(connection: Connection, decision: str, reason: str = "") -> list[dict[str, str]]:
    return [{**{key: "" if value is None else str(value) for key, value in row.items()}, "decision": decision, "reason": reason} for row in manage.waiting(connection)]


def shown(database: Engine, country: str = "CL", topic: str = "emergency") -> list[dict[str, object]]:
    return [fact.value for fact in DatabaseFacts(database).find(country, topic) or []]


def test_a_source_with_unread_terms_cannot_be_published(database: Engine, tmp_path: Path) -> None:
    with database.begin() as connection:
        manage.import_facts(connection, folder(tmp_path, {"any": ["131"]}, reuse="unclear"))
    with pytest.raises(DBAPIError, match="no accepted source"), database.begin() as connection:
        assert rows(connection, "")[0]["licence"] == "3 terms not read"
        manage.decide(connection, rows(connection, "approve"), REVIEWER)
    assert shown(database) == []


def test_a_source_that_loses_its_clearance_takes_its_fact_off_air(database: Engine, tmp_path: Path) -> None:
    with database.begin() as connection:
        manage.import_facts(connection, folder(tmp_path, {"any": ["131"]}))
        manage.decide(connection, rows(connection, "approve"), REVIEWER)
    assert shown(database)
    with database.begin() as connection:
        manage.import_facts(connection, folder(tmp_path, {"any": ["131"]}, reuse="unclear"))
    assert shown(database) == []


def test_review_replacement_and_withdrawal(database: Engine, tmp_path: Path) -> None:
    first, second = {"any": ["131"]}, {"any": ["132"]}
    with database.begin() as connection:
        assert manage.import_facts(connection, folder(tmp_path, first))["new"] == 1
    assert shown(database) == [], "pending facts are not published"
    with database.begin() as connection:
        sheet = rows(connection, "approve")
        assert manage.decide(connection, sheet, REVIEWER)["approve"] == 1
    assert shown(database) == [first]
    with database.begin() as connection:
        assert manage.import_facts(connection, tmp_path)["unchanged"] == 1
        manage.import_facts(connection, folder(tmp_path, second))
    assert shown(database) == [first], "users keep the approved version until the new one is approved"
    with pytest.raises(ValueError, match="newest version"), database.begin() as connection:
        manage.decide(connection, sheet, REVIEWER)
    with pytest.raises(ValueError, match="was edited"), database.begin() as connection:
        manage.decide(connection, [{**row, "value": '{"any": ["999"]}'} for row in rows(connection, "approve")], REVIEWER)
    with database.begin() as connection:
        manage.decide(connection, rows(connection, "approve"), REVIEWER)
    assert shown(database) == [second]
    with database.begin() as connection:
        assert manage.dispute(connection, "CL", "emergency", None, REVIEWER, "changed")
    assert shown(database) == []
    with database.connect() as connection:
        steps = connection.execute(text("SELECT version, from_status, to_status FROM fact_reviews ORDER BY id")).all()
    assert [tuple(step) for step in steps] == [(1, "pending", "approved"), (1, "approved", "superseded"), (2, "pending", "approved"), (2, "approved", "disputed")]


def test_conflicts_expiry_and_weak_sources_cannot_be_published(database: Engine, tmp_path: Path) -> None:
    def attempt(name: str, message: str, reason: str = "", **fields: object) -> None:
        with database.begin() as connection:
            manage.import_facts(connection, folder(tmp_path / name, {"any": [str(100 + len(name))]}, **fields))  # type: ignore[arg-type]
        with pytest.raises(DBAPIError, match=message), database.begin() as connection:
            manage.decide(connection, rows(connection, "approve", reason), REVIEWER)
        assert shown(database) == []

    attempt("conflict", "needs a reason", agrees=False)
    attempt("old", "expired fact", verified="2020-01-01")
    attempt("tourism", "no accepted source", kind="tourism")
    with database.begin() as connection:
        manage.import_facts(connection, folder(tmp_path / "solved", {"any": ["133"]}, agrees=False))
        manage.decide(connection, rows(connection, "approve", "the national authority decides"), REVIEWER)
    assert shown(database) == [{"any": ["133"]}]


def test_history_is_fixed_and_a_fact_cannot_skip_the_review(database: Engine, tmp_path: Path) -> None:
    with database.begin() as connection:
        manage.import_facts(connection, folder(tmp_path, {"any": ["131"]}))
    named = "SELECT set_config('facts.reviewer', 'X Y', true)"
    for setup, statement, message in (
        ("SELECT 1", "UPDATE fact_versions SET status = 'approved'", "named reviewer"),
        (named, 'UPDATE fact_versions SET value = \'{"any": ["1"]}\'', "immutable"),
        (named, "UPDATE fact_versions SET expires_on = expires_on + 900", "immutable"),
        (named, "UPDATE fact_versions SET status = 'superseded'", "not allowed"),
        (named, "DELETE FROM fact_evidence", "history"),
        (named, "INSERT INTO fact_versions SELECT fact_id, 2, value, repeat('0', 64), 'approved', '', verified_on, expires_on FROM fact_versions", "on entry"),
    ):
        with pytest.raises(DBAPIError, match=message), database.begin() as connection:
            connection.execute(text(setup))
            connection.execute(text(statement))


def test_an_approved_fact_disappears_when_it_expires(database: Engine, tmp_path: Path) -> None:
    with database.begin() as connection:
        manage.import_facts(connection, folder(tmp_path, {"any": ["131"]}))
        manage.decide(connection, rows(connection, "approve"), REVIEWER)
    assert shown(database)
    with database.begin() as connection:  # stands for the passing of time; no normal role may do this
        connection.execute(text("ALTER TABLE fact_versions DISABLE TRIGGER fact_version_guard"))
        connection.execute(text("UPDATE fact_versions SET verified_on = current_date - 5, expires_on = current_date"))
        connection.execute(text("ALTER TABLE fact_versions ENABLE TRIGGER fact_version_guard"))
    assert shown(database) == []


@pytest.mark.skipif(not (manage.DATA / "sources.json").is_file(), reason="facts are not public before their approval")
def test_the_real_files_import_as_undecided(database: Engine) -> None:
    with database.begin() as connection:
        count = manage.import_facts(connection)
        assert count["new"] > 40 and count["disputed"] > 0 and manage.published(connection) == []
        assert manage.import_facts(connection)["unchanged"] == count["new"] + count["disputed"]


def test_the_application_role_sees_only_the_view(database: Engine, tmp_path: Path) -> None:
    role = f"roamora_test_{uuid4().hex}"
    with database.begin() as connection:
        assert manage.import_facts(connection, folder(tmp_path, {"any": ["131"]}))["new"] == 1
        connection.execute(text(f'CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOBYPASSRLS'))
        connection.execute(text(f'GRANT USAGE ON SCHEMA public TO "{role}"'))
        connection.execute(text(f'GRANT SELECT ON published_facts TO "{role}"'))
    try:
        with database.begin() as connection:
            connection.execute(text(f'SET LOCAL ROLE "{role}"'))
            assert connection.scalar(text("SELECT count(*) FROM published_facts")) == 0
        with pytest.raises(DBAPIError, match="permission denied"), database.begin() as connection:
            connection.execute(text(f'SET LOCAL ROLE "{role}"'))
            connection.execute(text("SELECT count(*) FROM fact_versions"))
    finally:
        with database.begin() as connection:
            connection.execute(text(f'DROP OWNED BY "{role}"'))
            connection.execute(text(f'DROP ROLE "{role}"'))
