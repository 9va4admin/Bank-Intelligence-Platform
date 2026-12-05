"""Temporary first passwords: the account must change it, and it expires if unused.

Revision ID: 20261206_password_signin
Revises: 20261205_user_activity
Create Date: 2026-12-06
"""
from alembic import op

revision = "20261206_password_signin"
down_revision = "20261205_user_activity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE platform.local_auth_accounts "
               "ADD COLUMN IF NOT EXISTS must_change_password BOOLEAN NOT NULL DEFAULT FALSE")
    op.execute("ALTER TABLE platform.local_auth_accounts ADD COLUMN IF NOT EXISTS password_expires_at TIMESTAMPTZ")


def downgrade() -> None:
    op.execute("ALTER TABLE platform.local_auth_accounts DROP COLUMN IF EXISTS password_expires_at")
    op.execute("ALTER TABLE platform.local_auth_accounts DROP COLUMN IF EXISTS must_change_password")
