from __future__ import annotations
import os
from pathlib import Path
from alembic import context
from dotenv import load_dotenv
from sqlalchemy import NullPool, create_engine
from backend.app.features.accounts.models import Base

config = context.config
load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
url = os.getenv("MIGRATION_DATABASE_URL", "")
if not url.startswith("postgresql+psycopg://"):
    raise RuntimeError("Migrations require PostgreSQL with psycopg")
if context.is_offline_mode():
    # "named" as in Alembic's template: the style of psycopg doubles every % in the written SQL.
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()
else:
    with create_engine(url, hide_parameters=True, poolclass=NullPool).connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
