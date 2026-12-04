"""Account holder names are encrypted at rest (bank owner, 2026-12-04).

Adds BYTEA columns and lets the old plain-text columns be NULL. Existing rows are encrypted by
scripts/encrypt_stored_names.py (the key lives in Vault, so a migration cannot do it). The plain
columns are dropped in a later release.

Revision ID: 20261204_041
Revises: 20261203_040
"""
from alembic import op

revision = "20261204_041"
down_revision = "20261203_040"
branch_labels = None
depends_on = None

_TABLES = (("inward_drawee_name", "drawee_name"), ("outward_payee_name", "payee_name"))


def upgrade() -> None:
    for table, column in _TABLES:
        op.execute(f"ALTER TABLE cts.{table} ADD COLUMN IF NOT EXISTS {column}_enc BYTEA")
        op.execute(f"ALTER TABLE cts.{table} ALTER COLUMN {column} DROP NOT NULL")


def downgrade() -> None:
    # NOT NULL is not restored: encrypted rows have no plain value to put back.
    for table, column in _TABLES:
        op.execute(f"ALTER TABLE cts.{table} DROP COLUMN IF EXISTS {column}_enc")
