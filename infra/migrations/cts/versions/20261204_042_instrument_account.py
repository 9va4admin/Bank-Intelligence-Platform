"""cts.instrument_account: the full account number of an inward instrument, envelope-encrypted, so a
reviewer can confirm it (bank owner, 2026-12-04). Hash and last 4 elsewhere are unchanged.

Revision ID: 20261204_042
Revises: 20261204_041
"""
from alembic import op

revision = "20261204_042"
down_revision = "20261204_041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS cts.instrument_account (
            bank_id       TEXT        NOT NULL,
            instrument_id TEXT        NOT NULL,
            account_enc   BYTEA       NOT NULL,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (bank_id, instrument_id)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS cts.instrument_account")
