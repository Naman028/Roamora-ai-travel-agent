"""Day plans and their versions.

Revision ID: 0003_plans
"""

from alembic import op

revision = "0003_plans"
down_revision = "0002_facts"
branch_labels = None
depends_on = None
TABLES = ("plans", "plan_versions")


def upgrade() -> None:
    for statement in DDL:
        op.execute(statement)
    for table in TABLES:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
        expression = "owner_id = NULLIF(current_setting('request.jwt.claim.sub', true), '')::uuid"
        op.execute(f'CREATE POLICY owner_isolation ON "{table}" USING ({expression}) WITH CHECK ({expression})')
    for name in (*(f'TABLE "{table}"' for table in TABLES), "FUNCTION plan_version_guard()"):
        op.execute(f"REVOKE ALL ON {name} FROM PUBLIC")
        for role in ("anon", "authenticated", "service_role"):
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN REVOKE ALL ON {name} FROM \"{role}\"; END IF; END $$")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
    op.execute("DROP FUNCTION plan_version_guard()")


DDL = (
    """CREATE TABLE plans (
	id UUID NOT NULL,
	owner_id UUID NOT NULL,
	title VARCHAR(120) NOT NULL,
	destination VARCHAR(160) NOT NULL,
	start_date DATE NOT NULL,
	days INTEGER NOT NULL,
	version INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (id, owner_id),
	CHECK (days BETWEEN 1 AND 14),
	CHECK (version BETWEEN 1 AND 500),
	FOREIGN KEY(owner_id) REFERENCES profiles (id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_plans_owner_id ON plans (owner_id)""",
    """CREATE TABLE plan_versions (
	plan_id UUID NOT NULL,
	version INTEGER NOT NULL,
	owner_id UUID NOT NULL,
	parent_version INTEGER,
	operation VARCHAR(32) NOT NULL,
	operation_id UUID NOT NULL,
	digest CHAR(64) NOT NULL,
	snapshot JSON NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (plan_id, version),
	FOREIGN KEY(plan_id, owner_id) REFERENCES plans (id, owner_id) ON DELETE CASCADE,
	UNIQUE (plan_id, operation_id),
	CHECK (version BETWEEN 1 AND 500),
	CHECK (parent_version >= 1 AND parent_version < version),
	CHECK (octet_length(snapshot::text) <= 262144)
)""",
    """CREATE INDEX ix_plan_versions_owner_id ON plan_versions (owner_id)""",
    # Undo relies on old versions, so they never change. They still disappear with their plan.
    """CREATE FUNCTION plan_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'plan versions cannot be changed'; END $$""",
    """CREATE TRIGGER plan_version_guard BEFORE UPDATE ON plan_versions FOR EACH ROW EXECUTE FUNCTION plan_version_guard()""",
)
