"""Add per-channel staged rollout state."""
from alembic import op
import sqlalchemy as sa

revision = "0004_staged_rollout"
down_revision = "0003_totp_mfa"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "rollout_states",
        sa.Column("channel_id", sa.String(length=64), sa.ForeignKey("channels.id"), primary_key=True),
        sa.Column("build_id", sa.String(length=36), sa.ForeignKey("builds.id"), nullable=False),
        sa.Column("stage", sa.String(length=16), nullable=False, server_default="internal"),
        sa.Column("percent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.CheckConstraint("stage IN ('internal', '5', '25', '50', '100')", name="ck_rollout_stage"),
        sa.CheckConstraint("status IN ('active', 'paused', 'completed', 'rolled_back')", name="ck_rollout_status"),
        sa.CheckConstraint("percent IN (0, 5, 25, 50, 100)", name="ck_rollout_percent"),
    )

def downgrade() -> None:
    op.drop_table("rollout_states")
