"""Add rollout cohort salt and anonymous delivery telemetry."""
from alembic import op
import sqlalchemy as sa

revision = "0005_rollout_telemetry"
down_revision = "0004_staged_rollout"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column("rollout_states", sa.Column("cohort_salt", sa.String(length=64), nullable=False, server_default=""))
    op.create_table(
        "rollout_telemetry",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("channel_id", sa.String(length=64), sa.ForeignKey("channels.id"), nullable=False),
        sa.Column("artifact_id", sa.String(length=36), sa.ForeignKey("builds.id"), nullable=False),
        sa.Column("install_hash", sa.String(length=64), nullable=False),
        sa.Column("event", sa.String(length=16), nullable=False),
        sa.Column("failure_code", sa.String(length=48), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("event IN ('downloaded', 'installed', 'failed')", name="ck_rollout_telemetry_event"),
        sa.UniqueConstraint("install_hash", "channel_id", "artifact_id", "event", name="uq_rollout_telemetry_install_channel_artifact_event"),
    )
    op.create_index("ix_rollout_telemetry_channel_id", "rollout_telemetry", ["channel_id"])
    op.create_index("ix_rollout_telemetry_artifact_id", "rollout_telemetry", ["artifact_id"])
    op.create_index("ix_rollout_telemetry_install_hash", "rollout_telemetry", ["install_hash"])

def downgrade() -> None:
    op.drop_index("ix_rollout_telemetry_install_hash", table_name="rollout_telemetry")
    op.drop_index("ix_rollout_telemetry_artifact_id", table_name="rollout_telemetry")
    op.drop_index("ix_rollout_telemetry_channel_id", table_name="rollout_telemetry")
    op.drop_table("rollout_telemetry")
    op.drop_column("rollout_states", "cohort_salt")
