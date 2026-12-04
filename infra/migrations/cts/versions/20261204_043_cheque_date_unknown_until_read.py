"""The date written on an inward cheque is unknown until it is read; it is no longer filled with the receipt day.

Revision ID: 20261204_043
Revises: 20261204_042
"""
from alembic import op

revision = "20261204_043"
down_revision = "20261204_042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE cts.cheque_instruments ALTER COLUMN cheque_date DROP NOT NULL")
    op.execute("ALTER TABLE cts.return_items ALTER COLUMN original_cheque_date DROP NOT NULL")


def downgrade() -> None:
    op.execute("UPDATE cts.cheque_instruments SET cheque_date = received_at::date WHERE cheque_date IS NULL")
    op.execute("ALTER TABLE cts.cheque_instruments ALTER COLUMN cheque_date SET NOT NULL")
    op.execute("UPDATE cts.return_items SET original_cheque_date = created_at::date WHERE original_cheque_date IS NULL")
    op.execute("ALTER TABLE cts.return_items ALTER COLUMN original_cheque_date SET NOT NULL")
