"""Opt-in destructive migration/RLS checks against a disposable LOCAL PostgreSQL DB.

ROAMORA_TEST_DATABASE_URL must name a localhost database prefixed roamora_test.
The credential must be allowed to create/drop a temporary NOLOGIN role. Never use
an application or shared database: the test upgrades/downgrades the five tables.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from backend.app.features.accounts import service
from backend.app.features.accounts.contracts import MessageInput
from backend.app.models.chat_models import ChatResponse, DashboardPayload, ItineraryItem


def test_postgresql_migration_roundtrip_and_rls(monkeypatch):
    value = os.getenv("ROAMORA_TEST_DATABASE_URL")
    if not value:
        pytest.skip("No disposable local PostgreSQL configured; actual RLS/migrations unverified")
    url = make_url(value)
    assert url.drivername == "postgresql+psycopg"
    assert url.host in {"localhost", "127.0.0.1", "::1"}
    assert (url.database or "").startswith("roamora_test")
    from alembic import command
    from alembic.config import Config

    monkeypatch.setenv("MIGRATION_DATABASE_URL", value)
    config = Config("backend/alembic.ini")
    engine = create_engine(url, hide_parameters=True)
    role = f"roamora_test_{uuid4().hex}"
    owner = str(uuid4())
    other = str(uuid4())
    assert not set(inspect(engine).get_table_names()).intersection({"profiles", "conversations", "messages", "trips", "trip_versions"})
    role_created = False
    try:
        command.upgrade(config, "head")
        command.downgrade(config, "base")
        command.upgrade(config, "head")
        with engine.begin() as connection:
            connection.execute(text(f'CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOBYPASSRLS'))
            role_created = True
            connection.execute(text(f'GRANT USAGE ON SCHEMA public TO "{role}"'))
            connection.execute(text(f'GRANT SELECT,INSERT ON profiles,conversations,messages,trips,trip_versions TO "{role}"'))
        with engine.begin() as connection:
            connection.execute(text(f'GRANT UPDATE ON conversations,trips TO "{role}"'))
            connection.execute(text(f'GRANT DELETE ON profiles,conversations,trips TO "{role}"'))

        @contextmanager
        def runtime_transaction(identity):
            with Session(engine, expire_on_commit=False) as session, session.begin():
                session.execute(text(f'SET LOCAL ROLE "{role}"'))
                session.execute(text("SELECT set_config('request.jwt.claim.sub', :owner, true)"), {"owner": str(identity)})
                yield session

        monkeypatch.setattr(service, "transaction", runtime_transaction)
        with engine.begin() as connection:
            connection.execute(text(f'SET LOCAL ROLE "{role}"'))
            connection.execute(text("SELECT set_config('request.jwt.claim.sub', :owner, true)"), {"owner": owner})
            connection.execute(text("INSERT INTO profiles(id,created_at) VALUES (:owner,now())"), {"owner": owner})
            assert connection.scalar(text("SELECT count(*) FROM profiles")) == 1
        with engine.begin() as connection:
            connection.execute(text(f'SET LOCAL ROLE "{role}"'))
            connection.execute(text("SELECT set_config('request.jwt.claim.sub', :owner, true)"), {"owner": other})
            assert connection.scalar(text("SELECT count(*) FROM profiles")) == 0
            assert connection.execute(text("DELETE FROM profiles WHERE id = :owner"), {"owner": owner}).rowcount == 0
        with pytest.raises(DBAPIError), engine.begin() as connection:
            connection.execute(text(f'SET LOCAL ROLE "{role}"'))
            connection.execute(text("SELECT set_config('request.jwt.claim.sub', :owner, true)"), {"owner": other})
            connection.execute(text("INSERT INTO profiles(id,created_at) VALUES (:owner,now())"), {"owner": owner})
        # Exercise application services against actual PostgreSQL constraints and RLS.
        from uuid import UUID

        identity = UUID(owner)
        stranger = UUID(other)
        conversation = service.create_conversation(identity, "PostgreSQL roundtrip")
        payload = ChatResponse(
            session_id="test",
            selected_model="base",
            adapter_loaded=False,
            parse_success=True,
            fallback_used=False,
            retry_used=False,
            assistant_message="Draft",
            dashboard_payload=DashboardPayload(intent="plan", itinerary=[ItineraryItem(day=1, activity="Walk")]),
        )
        request = MessageInput(message="Plan", model_variant="base", operation_id=uuid4(), expected_revision=0)
        result = service.save_message(identity, conversation.id, request, payload)
        assert service.prepare_message(identity, conversation.id, request).assistant_message.id == result.assistant_message.id
        assert service.conversation_detail(identity, conversation.id).messages[0].response is None
        saved = service.create_trip(identity, "Saved", result.assistant_message.id)
        assert service.append_version(identity, saved.id, result.assistant_message.id, 1).version == 2
        with runtime_transaction(stranger) as session:
            for table in ("conversations", "messages", "trips", "trip_versions"):
                assert session.scalar(text(f'SELECT count(*) FROM "{table}"')) == 0
        with pytest.raises(DBAPIError), runtime_transaction(identity) as session:
            session.execute(text("UPDATE trip_versions SET version = 99"))
        service.delete_conversation(identity, conversation.id)
        assert len(service.trip_detail(identity, saved.id).versions) == 2
        service.delete_data(identity)
        with runtime_transaction(identity) as session:
            for table in ("profiles", "conversations", "messages", "trips", "trip_versions"):
                assert session.scalar(text(f'SELECT count(*) FROM "{table}"')) == 0
        with engine.begin() as connection:
            flags = connection.execute(
                text(
                    "SELECT relrowsecurity,relforcerowsecurity FROM pg_class WHERE relname IN ('profiles','conversations','messages','trips','trip_versions') AND relnamespace = 'public'::regnamespace"
                )
            ).all()
            assert len(flags) == 5 and all(enabled and forced for enabled, forced in flags)
    finally:
        command.downgrade(config, "base")
        if role_created:
            with engine.begin() as connection:
                connection.execute(text(f'DROP OWNED BY "{role}"'))
                connection.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
        engine.dispose()


def test_supabase_default_rights_open_nothing(monkeypatch):
    value = os.getenv("ROAMORA_TEST_DATABASE_URL")
    if not value:
        pytest.skip("No disposable local PostgreSQL configured")
    url = make_url(value)
    assert url.host in {"localhost", "127.0.0.1", "::1"} and (url.database or "").startswith("roamora_test")
    from alembic import command
    from alembic.config import Config

    monkeypatch.setenv("MIGRATION_DATABASE_URL", value)
    config, engine = Config("backend/alembic.ini"), create_engine(url)
    kinds = ("TABLES", "SEQUENCES", "FUNCTIONS")
    with engine.begin() as connection:
        # The role stays: other databases of the test server may use it.
        connection.execute(text("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN NOINHERIT; END IF; END $$"))
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))
        for kind in kinds:
            connection.execute(text(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON {kind} TO anon"))
    try:
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("""SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace AND CASE
                WHEN relkind IN ('r','v') THEN has_table_privilege('anon', oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
                WHEN relkind = 'S' THEN has_sequence_privilege('anon', oid, 'USAGE,SELECT,UPDATE') END
                UNION ALL SELECT proname FROM pg_proc WHERE pronamespace = 'public'::regnamespace AND has_function_privilege('anon', oid, 'EXECUTE')""")
                )
                .scalars()
                .all()
                == []
            )
            assert connection.scalar(text("SELECT bool_and(relrowsecurity) FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'"))
    finally:
        command.downgrade(config, "base")
        with engine.begin() as connection:
            for kind in kinds:
                connection.execute(text(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON {kind} FROM anon"))
        engine.dispose()


def test_offline_migration_contains_frozen_constraints_and_rls(monkeypatch):
    import io

    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    output = io.StringIO()
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql+psycopg://offline:unused@localhost/roamora_test_offline")
    config = Config("backend/alembic.ini", output_buffer=output)
    command.upgrade(config, "head", sql=True)
    sql = output.getvalue()
    for table in ("profiles", "conversations", "messages", "trips", "trip_versions"):
        assert f"CREATE TABLE {table}" in sql
        assert f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY' in sql
    assert "FOREIGN KEY(conversation_id, owner_id)" in sql
    assert "FOREIGN KEY(trip_id, owner_id)" in sql
    assert "UNIQUE (conversation_id, sequence)" in sql
    assert "request.jwt.claim.sub" in sql
    assert 'FROM "authenticated"' in sql
    assert "%%" not in sql, "the written SQL must run as it is"
