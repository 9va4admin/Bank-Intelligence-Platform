"""Signature mandate table, for databases where it is missing although migration 20260810_017 is recorded as applied.

Revision ID: 20261205_045
Revises: 20261205_044
Create Date: 2026-12-05
"""
from alembic import op

revision = "20261205_045"
down_revision = "20261205_044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS cts.account_signatories ("
        "id UUID PRIMARY KEY DEFAULT uuid_generate_v4(), bank_id TEXT NOT NULL, account_hash TEXT NOT NULL, "
        "signatory_id TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'PRIMARY', name_masked TEXT NOT NULL DEFAULT '***', "
        "mandate_rule TEXT NOT NULL DEFAULT 'ANY_ONE' "
        "CHECK (mandate_rule IN ('ANY_ONE', 'ALL_REQUIRED') OR mandate_rule LIKE 'QUORUM_%'), "
        "quorum_n SMALLINT NOT NULL DEFAULT 1 CHECK (quorum_n >= 1), is_active BOOLEAN NOT NULL DEFAULT TRUE, "
        "synced_at TIMESTAMPTZ NOT NULL DEFAULT now(), created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "UNIQUE (bank_id, account_hash, signatory_id))")
    op.execute("CREATE INDEX IF NOT EXISTS idx_acct_sig_lookup ON cts.account_signatories (bank_id, account_hash) "
               "WHERE is_active = TRUE")
    op.execute("CREATE INDEX IF NOT EXISTS idx_acct_sig_bank_active ON cts.account_signatories (bank_id, is_active)")


def downgrade() -> None:
    pass   # the table belongs to 20260810_017, whose downgrade removes it
