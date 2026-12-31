"""Add Windows EXE artifact identity and release channels."""
from alembic import op
import sqlalchemy as sa

revision = "0006_windows_exe_artifacts"
down_revision = "0005_rollout_telemetry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "builds",
        sa.Column("artifact_kind", sa.String(length=32), nullable=False, server_default="android-apk"),
    )
    op.add_column(
        "builds",
        sa.Column("publisher_thumbprint", sa.String(length=40), nullable=True),
    )
    op.create_check_constraint(
        "ck_builds_artifact_kind",
        "builds",
        "artifact_kind IN ('android-apk', 'windows-exe')",
    )
    op.execute(
        "INSERT INTO channels (id, track, variant, current_build_id) "
        "VALUES ('stable-windows-x64', 'stable', 'windows-x64', NULL) "
        "ON CONFLICT (id) DO NOTHING"
    )
    op.execute(
        "INSERT INTO channels (id, track, variant, current_build_id) "
        "VALUES ('beta-windows-x64', 'beta', 'windows-x64', NULL) "
        "ON CONFLICT (id) DO NOTHING"
    )


def downgrade() -> None:
    op.drop_constraint("ck_builds_artifact_kind", "builds", type_="check")
    op.drop_column("builds", "publisher_thumbprint")
    op.drop_column("builds", "artifact_kind")
    op.execute("DELETE FROM channels WHERE id IN ('stable-windows-x64', 'beta-windows-x64')")
