"""Add pending encrypted TOTP enrollment secret."""

from alembic import op
import sqlalchemy as sa

revision = "0003_totp_mfa"
down_revision = "0002_admin_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("admin_users", sa.Column("totp_pending_secret_encrypted", sa.String(512), nullable=True))


def downgrade() -> None:
    op.drop_column("admin_users", "totp_pending_secret_encrypted")
