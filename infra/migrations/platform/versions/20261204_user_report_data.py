"""Data two reports need: a history of user access changes, and the dates of an RBI examiner's engagement.

Additive only: one new table and three nullable columns on platform.local_auth_accounts.

Revision ID: 20261204_user_report_data
Revises: 20261123_review_reminders
Create Date: 2026-12-04
"""
from alembic import op

revision = "20261204_user_report_data"
down_revision = "20261123_review_reminders"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS platform.user_access_events ("
        "event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(), bank_id TEXT NOT NULL, user_id TEXT NOT NULL, "
        "change TEXT NOT NULL, changed_by TEXT NOT NULL, changed_at TIMESTAMPTZ NOT NULL DEFAULT now())")
    op.execute("CREATE INDEX IF NOT EXISTS ix_user_access_events_bank_at "
               "ON platform.user_access_events (bank_id, changed_at)")
    for column in ("engagement_data_from", "engagement_data_to", "engagement_ends_on"):
        op.execute(f"ALTER TABLE platform.local_auth_accounts ADD COLUMN IF NOT EXISTS {column} DATE")


def downgrade() -> None:
    for column in ("engagement_data_from", "engagement_data_to", "engagement_ends_on"):
        op.execute(f"ALTER TABLE platform.local_auth_accounts DROP COLUMN IF EXISTS {column}")
    op.execute("DROP TABLE IF EXISTS platform.user_access_events")
