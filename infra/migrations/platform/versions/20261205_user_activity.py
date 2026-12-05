"""Sign-in records that can actually be written, and the user activity record.

platform.login_events and platform.user_sessions required UUID user and session ids with a foreign key to
platform.users; real ids are neither, so every insert failed and the tables stayed empty. They are renamed (kept) and
recreated with text ids and the full IP address. platform.user_activity is new. Records are protected in the database:
no rewriting, and no deletion before 7 years.

Revision ID: 20261205_user_activity
Revises: 20261204_user_report_data
Create Date: 2026-12-05
"""
from alembic import op

revision = "20261205_user_activity"
down_revision = "20261204_user_report_data"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("login_events", "user_sessions"):
        op.execute(f"ALTER TABLE IF EXISTS platform.{table} RENAME TO {table}_legacy_uuid")
    op.execute(
        "CREATE TABLE IF NOT EXISTS platform.login_events ("
        "event_id UUID NOT NULL DEFAULT gen_random_uuid(), bank_id TEXT NOT NULL, bank_type TEXT NOT NULL, "
        "user_id TEXT NOT NULL, username TEXT, role TEXT, event_type TEXT NOT NULL, session_id TEXT, "
        "ip_address TEXT, user_agent TEXT, failure_reason TEXT, mfa_used BOOLEAN NOT NULL DEFAULT FALSE, "
        "occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(), immudb_tx_id TEXT, immudb_verified BOOLEAN NOT NULL DEFAULT FALSE, "
        "CONSTRAINT pk_login_events_text PRIMARY KEY (event_id))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_login_events_text_bank_at ON platform.login_events (bank_id, occurred_at)")
    op.execute(
        "CREATE TABLE IF NOT EXISTS platform.user_sessions ("
        "session_id TEXT NOT NULL, user_id TEXT NOT NULL, bank_id TEXT NOT NULL, "
        "issued_at TIMESTAMPTZ NOT NULL DEFAULT now(), expires_at TIMESTAMPTZ NOT NULL, last_active_at TIMESTAMPTZ, "
        "revoked_at TIMESTAMPTZ, revoke_reason TEXT, user_agent TEXT, ip_address TEXT, "
        "CONSTRAINT pk_user_sessions_text PRIMARY KEY (session_id))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_user_sessions_text_user ON platform.user_sessions (bank_id, user_id, expires_at)")
    op.execute(
        "CREATE TABLE IF NOT EXISTS platform.user_activity ("
        "activity_id UUID NOT NULL DEFAULT gen_random_uuid(), bank_id TEXT NOT NULL, user_id TEXT NOT NULL, role TEXT, "
        "session_id TEXT, visit_id TEXT, kind TEXT NOT NULL, page TEXT NOT NULL, method TEXT, status_code INTEGER, "
        "detail JSONB, ip_address TEXT, user_agent TEXT, occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT pk_user_activity PRIMARY KEY (activity_id))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_user_activity_bank_at ON platform.user_activity (bank_id, occurred_at)")
    op.execute(
        "CREATE OR REPLACE FUNCTION platform.keep_activity_records() RETURNS trigger LANGUAGE plpgsql AS $$ "
        "BEGIN IF TG_OP = 'UPDATE' THEN RAISE EXCEPTION 'activity records cannot be changed'; END IF; "
        "IF OLD.occurred_at > now() - interval '7 years' THEN "
        "RAISE EXCEPTION 'activity records are kept for at least 7 years'; END IF; RETURN OLD; END $$")
    for table in ("login_events", "user_activity"):
        op.execute(f"DROP TRIGGER IF EXISTS keep_records ON platform.{table}")
        op.execute(f"CREATE TRIGGER keep_records BEFORE UPDATE OR DELETE ON platform.{table} "
                   "FOR EACH ROW EXECUTE PROCEDURE platform.keep_activity_records()")


def downgrade() -> None:
    # The records themselves are not destroyed: the tables are renamed aside, and the old (empty) ones restored.
    for table in ("login_events", "user_sessions", "user_activity"):
        op.execute(f"ALTER TABLE IF EXISTS platform.{table} RENAME TO {table}_20261205")
    for table in ("login_events", "user_sessions"):
        op.execute(f"ALTER TABLE IF EXISTS platform.{table}_legacy_uuid RENAME TO {table}")
