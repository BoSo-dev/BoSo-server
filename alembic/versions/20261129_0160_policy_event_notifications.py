"""Extend private notifications without changing the legacy notification API."""

import sqlalchemy as sa

from alembic import op

revision = "20261129_0160"
down_revision = "20261129_0150"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("notifications") as batch:
        batch.alter_column("todo_id", existing_type=sa.Uuid(), nullable=True)
        batch.add_column(sa.Column("policy_version_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "fk_notification_policy_version",
            "policy_versions",
            ["policy_version_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch.drop_constraint("ck_notifications_kind", type_="check")
        batch.create_check_constraint(
            "ck_notifications_kind", "kind IN ('new_todo','due_soon','policy_changed')"
        )
        batch.create_check_constraint(
            "ck_notifications_reference",
            "(kind IN ('new_todo','due_soon') AND todo_id IS NOT NULL) OR "
            "(kind = 'policy_changed' AND policy_version_id IS NOT NULL)",
        )


def downgrade():
    if op.get_bind().scalar(
        sa.text("SELECT count(*) FROM notifications WHERE kind='policy_changed'")
    ):
        raise RuntimeError("POLICY_EVENTS_EXIST: preserve/export policy events before downgrade")
    with op.batch_alter_table("notifications") as batch:
        batch.drop_constraint("ck_notifications_reference", type_="check")
        batch.drop_constraint("ck_notifications_kind", type_="check")
        batch.create_check_constraint("ck_notifications_kind", "kind IN ('new_todo','due_soon')")
        batch.drop_constraint("fk_notification_policy_version", type_="foreignkey")
        batch.drop_column("policy_version_id")
        batch.alter_column("todo_id", existing_type=sa.Uuid(), nullable=False)
