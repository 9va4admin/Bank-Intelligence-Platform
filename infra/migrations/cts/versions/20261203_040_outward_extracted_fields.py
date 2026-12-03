"""Masked extracted fields on outward scan events, for the verification screen."""
from alembic import op

revision = "20261203_040"
down_revision = "20261116_039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE cts.outward_scan_events ADD COLUMN IF NOT EXISTS extracted_fields JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE cts.outward_scan_events DROP COLUMN IF EXISTS extracted_fields")
