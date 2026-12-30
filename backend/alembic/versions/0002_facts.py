"""Verified travel facts: sources, versions, evidence and review history.

Revision ID: 0002_facts
"""

from alembic import op

revision = "0002_facts"
down_revision = "0001_accounts"
branch_labels = None
depends_on = None
TABLES = ("fact_topics", "fact_sources", "fact_regions", "facts", "fact_versions", "fact_evidence", "fact_reviews")


def upgrade() -> None:
    for statement in DDL:
        op.execute(statement)
    # Only the view is meant for the application; the tables are for the reviewer's tool. Supabase may grant its API
    # roles everything new in "public", also Alembic's own table (the first migration left it open) and the sequence.
    tables = [f'TABLE "{name}"' for name in (*TABLES, "published_facts", "alembic_version")]
    for name in (*tables, "SEQUENCE fact_reviews_id_seq", "FUNCTION fact_version_guard()", "FUNCTION fact_history_guard()"):
        op.execute(f"REVOKE ALL ON {name} FROM PUBLIC")
        for role in ("anon", "authenticated", "service_role"):
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN REVOKE ALL ON {name} FROM \"{role}\"; END IF; END $$")
    # Not forced: the view reads these tables as their owner, and no policy lets anybody else in.
    for name in (*TABLES, "alembic_version"):
        op.execute(f'ALTER TABLE "{name}" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    op.execute("DROP VIEW published_facts")
    for table in reversed(TABLES):
        op.drop_table(table)
    for function in ("fact_version_guard", "fact_history_guard"):
        op.execute(f"DROP FUNCTION {function}()")


DDL = (
    """CREATE TABLE fact_topics (
	topic VARCHAR(32) PRIMARY KEY,
	accepted_kinds TEXT[] NOT NULL CHECK (cardinality(accepted_kinds) > 0),
	valid_days INTEGER NOT NULL CHECK (valid_days BETWEEN 1 AND 1095)
)""",
    # What may prove a topic. Emergency numbers never rest on a tourism site alone.
    """INSERT INTO fact_topics VALUES
	('currency', ARRAY['central_bank','government'], 365),
	('electricity', ARRAY['standards_body','government','tourism'], 730),
	('tipping', ARRAY['tourism','government'], 365),
	('languages', ARRAY['government','tourism'], 730),
	('emergency', ARRAY['emergency_authority','government'], 180),
	('timezone', ARRAY['tz_database'], 180)""",
    """CREATE TABLE fact_sources (
	id VARCHAR(64) PRIMARY KEY,
	title VARCHAR(200) NOT NULL,
	url VARCHAR(500) NOT NULL CHECK (url LIKE 'https://%'),
	authority VARCHAR(160) NOT NULL,
	kind VARCHAR(32) NOT NULL CHECK (kind IN ('central_bank','government','emergency_authority','standards_body','tourism','tz_database')),
	licence VARCHAR(160) NOT NULL,
	licence_url VARCHAR(500),
	reuse VARCHAR(16) NOT NULL CHECK (reuse IN ('open','facts_only','unclear')),
	licence_note TEXT NOT NULL DEFAULT ''
)""",
    """CREATE TABLE fact_regions (
	code VARCHAR(12) PRIMARY KEY,
	country CHAR(2) NOT NULL CHECK (country ~ '^[A-Z]{2}$' AND code LIKE country || '-%'),
	names JSONB NOT NULL CHECK (jsonb_typeof(names) = 'object' AND names ? 'en'),
	area DOUBLE PRECISION[] CHECK (cardinality(area) = 4),
	UNIQUE (code, country)
)""",
    """CREATE TABLE facts (
	id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
	country CHAR(2) NOT NULL CHECK (country ~ '^[A-Z]{2}$'),
	region VARCHAR(12),
	topic VARCHAR(32) NOT NULL REFERENCES fact_topics (topic) ON DELETE RESTRICT,
	UNIQUE NULLS NOT DISTINCT (country, region, topic),
	FOREIGN KEY (region, country) REFERENCES fact_regions (code, country) ON DELETE RESTRICT
)""",
    """CREATE TABLE fact_versions (
	fact_id UUID NOT NULL REFERENCES facts (id) ON DELETE RESTRICT,
	version INTEGER NOT NULL CHECK (version >= 1),
	value JSONB NOT NULL CHECK (jsonb_typeof(value) = 'object' AND value <> '{}'),
	digest CHAR(64) NOT NULL,
	status VARCHAR(16) NOT NULL CHECK (status IN ('pending','approved','disputed','rejected','superseded')),
	note TEXT NOT NULL DEFAULT '',
	verified_on DATE NOT NULL,
	expires_on DATE NOT NULL CHECK (expires_on > verified_on),
	created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
	PRIMARY KEY (fact_id, version),
	UNIQUE (fact_id, digest)
)""",
    """CREATE UNIQUE INDEX one_approved_version ON fact_versions (fact_id) WHERE status = 'approved'""",
    """CREATE TABLE fact_evidence (
	fact_id UUID NOT NULL,
	version INTEGER NOT NULL,
	source_id VARCHAR(64) NOT NULL REFERENCES fact_sources (id) ON DELETE RESTRICT,
	quote VARCHAR(300) NOT NULL CHECK (length(quote) > 0),
	retrieved_on DATE NOT NULL,
	agrees BOOLEAN NOT NULL,
	PRIMARY KEY (fact_id, version, source_id),
	FOREIGN KEY (fact_id, version) REFERENCES fact_versions (fact_id, version) ON DELETE RESTRICT
)""",
    """CREATE TABLE fact_reviews (
	id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
	fact_id UUID NOT NULL,
	version INTEGER NOT NULL,
	from_status VARCHAR(16) NOT NULL,
	to_status VARCHAR(16) NOT NULL,
	reviewer VARCHAR(120) NOT NULL CHECK (length(trim(reviewer)) > 1),
	reason TEXT NOT NULL DEFAULT '',
	reviewed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
	FOREIGN KEY (fact_id, version) REFERENCES fact_versions (fact_id, version) ON DELETE RESTRICT
)""",
    # A version never changes: only its status moves, along fixed steps, and each step names a reviewer.
    """CREATE FUNCTION fact_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE reviewer text := current_setting('facts.reviewer', true); reason text := coalesce(current_setting('facts.reason', true), '');
BEGIN
	IF TG_OP = 'INSERT' THEN
		IF NEW.status NOT IN ('pending','disputed') THEN RAISE EXCEPTION 'a new fact version cannot be approved on entry'; END IF;
		RETURN NEW;
	END IF;
	IF (to_jsonb(NEW) - 'status') <> (to_jsonb(OLD) - 'status') THEN RAISE EXCEPTION 'fact versions are immutable'; END IF;
	IF (OLD.status || '>' || NEW.status) NOT IN ('pending>approved','pending>rejected','pending>disputed','disputed>approved',
			'disputed>rejected','approved>disputed','approved>superseded') THEN
		RAISE EXCEPTION 'status step % to % is not allowed', OLD.status, NEW.status;
	END IF;
	IF coalesce(trim(reviewer), '') = '' THEN RAISE EXCEPTION 'a named reviewer is required'; END IF;
	IF NEW.status = 'approved' THEN
		IF OLD.status = 'disputed' AND trim(reason) = '' THEN RAISE EXCEPTION 'a disputed fact needs a reason to be approved'; END IF;
		IF NEW.expires_on <= current_date THEN RAISE EXCEPTION 'an expired fact cannot be approved'; END IF;
		IF NOT EXISTS (SELECT 1 FROM fact_evidence e JOIN fact_sources s ON s.id = e.source_id JOIN facts f ON f.id = e.fact_id
				JOIN fact_topics t ON t.topic = f.topic WHERE e.fact_id = NEW.fact_id AND e.version = NEW.version AND e.agrees
				AND s.kind = ANY (t.accepted_kinds) AND s.reuse <> 'unclear') THEN
			RAISE EXCEPTION 'no accepted source supports this fact';
		END IF;
	END IF;
	INSERT INTO fact_reviews (fact_id, version, from_status, to_status, reviewer, reason)
		VALUES (NEW.fact_id, NEW.version, OLD.status, NEW.status, reviewer, reason);
	RETURN NEW;
END $$""",
    """CREATE FUNCTION fact_history_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'fact history cannot be changed'; END $$""",
    """CREATE TRIGGER fact_version_guard BEFORE INSERT OR UPDATE ON fact_versions FOR EACH ROW EXECUTE FUNCTION fact_version_guard()""",
    """CREATE TRIGGER fact_version_keep BEFORE DELETE ON fact_versions FOR EACH ROW EXECUTE FUNCTION fact_history_guard()""",
    """CREATE TRIGGER fact_evidence_keep BEFORE UPDATE OR DELETE ON fact_evidence FOR EACH ROW EXECUTE FUNCTION fact_history_guard()""",
    """CREATE TRIGGER fact_reviews_keep BEFORE UPDATE OR DELETE ON fact_reviews FOR EACH ROW EXECUTE FUNCTION fact_history_guard()""",
    # The only thing the application reads. Expiry and the terms of the source are checked on every read: a source can lose
    # its clearance after the approval.
    """CREATE VIEW published_facts AS
SELECT f.country, f.region, r.names AS region_names, r.area AS region_area, f.topic, v.version, v.value, v.verified_on, v.expires_on,
	(SELECT jsonb_agg(jsonb_build_object('title', s.title, 'url', s.url, 'authority', s.authority) ORDER BY (s.reuse = 'unclear'), array_position(t.accepted_kinds, s.kind::text), s.id)
		FROM fact_evidence e JOIN fact_sources s ON s.id = e.source_id
		WHERE e.fact_id = v.fact_id AND e.version = v.version AND e.agrees) AS sources
FROM fact_versions v JOIN facts f ON f.id = v.fact_id JOIN fact_topics t ON t.topic = f.topic LEFT JOIN fact_regions r ON r.code = f.region
WHERE v.status = 'approved' AND v.expires_on > current_date AND EXISTS (SELECT 1 FROM fact_evidence e JOIN fact_sources s ON s.id = e.source_id
	WHERE e.fact_id = v.fact_id AND e.version = v.version AND e.agrees AND s.kind = ANY (t.accepted_kinds) AND s.reuse <> 'unclear')""",
)
