"""What is needed to release a held outward cheque after Human Review (encrypted), and the carried-forward register.

Revision ID: 20261205_046
Revises: 20261205_045
Create Date: 2026-12-05
"""
from alembic import op

revision = "20261205_046"
down_revision = "20261205_045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS cts.outward_held ("
        "bank_id TEXT NOT NULL, instrument_id TEXT NOT NULL, branch_id TEXT, pu_id TEXT, violation TEXT NOT NULL, "
        "amount_range TEXT, capture_enc BYTEA NOT NULL, corrections_enc BYTEA, "
        "status TEXT NOT NULL DEFAULT 'HELD' CHECK (status IN ('HELD', 'RELEASED', 'RETURNED')), "
        "lot_id TEXT, clearing_date DATE, carried_forward BOOLEAN NOT NULL DEFAULT FALSE, "
        "released_by TEXT, released_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "PRIMARY KEY (bank_id, instrument_id))")
    op.execute("CREATE INDEX IF NOT EXISTS idx_outward_held_released ON cts.outward_held (bank_id, released_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS cts.outward_held")
