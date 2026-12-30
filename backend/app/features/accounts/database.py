from __future__ import annotations

import os
from contextlib import contextmanager
from functools import lru_cache
from collections.abc import Iterator
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.core.api_errors import ApiContractException

from .auth import failure


@lru_cache(maxsize=1)
def engine() -> Engine:
    value = os.getenv("DATABASE_URL", "")
    try:
        url = make_url(value)
        if url.drivername != "postgresql+psycopg":
            raise ValueError("PostgreSQL is required")
        return create_engine(
            url,
            echo=False,
            hide_parameters=True,
            pool_size=5,
            max_overflow=0,
            pool_timeout=5,
            pool_pre_ping=True,
            connect_args={"connect_timeout": 5, "keepalives_idle": 30, "keepalives_interval": 10, "keepalives_count": 3, "tcp_user_timeout": 15000},
        )
    except (ValueError, SQLAlchemyError, ImportError) as exc:
        raise failure(503, "ACCOUNT_UNAVAILABLE", "Account storage is not configured.") from exc


def reachable() -> bool:
    try:
        with engine().connect() as connection:
            return bool(connection.scalar(text("SELECT 1")) == 1)
    except (SQLAlchemyError, ApiContractException):
        return False


@contextmanager
def transaction(owner: UUID) -> Iterator[Session]:
    try:
        with Session(engine(), expire_on_commit=False) as session, session.begin():
            session.execute(text("SET LOCAL statement_timeout = '5s'"))
            session.execute(text("SET LOCAL lock_timeout = '2s'"))
            role = session.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one()
            owns_tables = session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_class WHERE relname IN ('profiles','conversations','messages','trips','trip_versions','plans','plan_versions') AND relowner = (SELECT oid FROM pg_roles WHERE rolname = current_user))"
                )
            )
            if role.rolsuper or role.rolbypassrls or owns_tables:
                raise failure(503, "UNSAFE_DATABASE_ROLE", "Account storage requires a restricted runtime role.")
            session.execute(text("SELECT set_config('request.jwt.claim.sub', :owner, true)"), {"owner": str(owner)})
            yield session
    except SQLAlchemyError as exc:
        raise failure(503, "SAVE_UNAVAILABLE", "Account storage is temporarily unavailable. Retry with the same request.") from exc
