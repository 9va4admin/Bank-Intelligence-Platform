"""The table behind the vault misses list, which the API read but nothing had ever created.

Revision ID: 20261205_044
Revises: 20261204_043
Create Date: 2026-12-05
"""
from alembic import op

revision = "20261205_044"
down_revision = "20261204_043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS cts.vault_miss_events ("
        "bank_id TEXT NOT NULL, instrument_id TEXT NOT NULL, account_last4 TEXT NOT NULL, vault_type TEXT NOT NULL, "
        "miss_reason TEXT NOT NULL, routed_to TEXT NOT NULL, event_time TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT pk_vault_miss_events PRIMARY KEY (bank_id, instrument_id, vault_type))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_vault_miss_events_bank_at ON cts.vault_miss_events (bank_id, event_time)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS cts.vault_miss_events")
