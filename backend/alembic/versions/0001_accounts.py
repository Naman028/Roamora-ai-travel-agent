"""Initial owner-isolated application persistence.

Revision ID: 0001_accounts
"""
from alembic import op

revision = "0001_accounts"
down_revision = None
branch_labels = None
depends_on = None
TABLES = ("profiles", "conversations", "messages", "trips", "trip_versions")


def upgrade() -> None:
    # Frozen DDL: future model changes cannot rewrite this initial migration.
    for statement in DDL:
        op.execute(statement)
    for table in TABLES:
        owner = "id" if table == "profiles" else "owner_id"
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
        expression = f"{owner} = NULLIF(current_setting('request.jwt.claim.sub', true), '')::uuid"
        op.execute(f'CREATE POLICY owner_isolation ON "{table}" USING ({expression}) WITH CHECK ({expression})')
        op.execute(f'REVOKE ALL ON "{table}" FROM PUBLIC')
        for role in ("anon", "authenticated", "service_role"):
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN REVOKE ALL ON TABLE \"{table}\" FROM \"{role}\"; END IF; END $$")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)


DDL = (
    """CREATE TABLE profiles (
	id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
)""",
    """CREATE TABLE conversations (
	id UUID NOT NULL,
	owner_id UUID NOT NULL,
	title VARCHAR(120) NOT NULL,
	revision INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (id, owner_id),
	CHECK (revision >= 0),
	FOREIGN KEY(owner_id) REFERENCES profiles (id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_conversations_owner_id ON conversations (owner_id)""",
    """CREATE TABLE trips (
	id UUID NOT NULL,
	owner_id UUID NOT NULL,
	title VARCHAR(120) NOT NULL,
	version INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (id, owner_id),
	CHECK (version >= 1),
	FOREIGN KEY(owner_id) REFERENCES profiles (id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_trips_owner_id ON trips (owner_id)""",
    """CREATE TABLE messages (
	id UUID NOT NULL,
	owner_id UUID NOT NULL,
	conversation_id UUID NOT NULL,
	operation_id UUID NOT NULL,
	sequence INTEGER NOT NULL,
	role VARCHAR(16) NOT NULL,
	content VARCHAR NOT NULL,
	model_variant VARCHAR(16) NOT NULL,
	response JSON,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(conversation_id, owner_id) REFERENCES conversations (id, owner_id) ON DELETE CASCADE,
	UNIQUE (id, owner_id),
	UNIQUE (conversation_id, operation_id, role),
	UNIQUE (conversation_id, sequence),
	CHECK (sequence >= 0 AND sequence < 200),
	CHECK (role IN ('user', 'assistant')),
	CHECK (model_variant IN ('base', 'fine_tuned')),
	CHECK ((role = 'assistant' AND response IS NOT NULL) OR (role = 'user' AND response IS NULL))
)""",
    """CREATE INDEX ix_messages_conversation_id ON messages (conversation_id)""",
    """CREATE INDEX ix_messages_owner_id ON messages (owner_id)""",
    """CREATE TABLE trip_versions (
	id UUID NOT NULL,
	owner_id UUID NOT NULL,
	trip_id UUID NOT NULL,
	version INTEGER NOT NULL,
	source_message_id UUID NOT NULL,
	snapshot JSON NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(trip_id, owner_id) REFERENCES trips (id, owner_id) ON DELETE CASCADE,
	UNIQUE (trip_id, version),
	CHECK (version >= 1)
)""",
    """CREATE INDEX ix_trip_versions_owner_id ON trip_versions (owner_id)""",
    """CREATE INDEX ix_trip_versions_trip_id ON trip_versions (trip_id)""",
)
