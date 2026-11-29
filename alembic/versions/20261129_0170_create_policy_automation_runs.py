"""Private policy automation history and daily schedule idempotency keys."""

import sqlalchemy as sa

from alembic import op

revision = "20261129_0170"
down_revision = "20261129_0160"
branch_labels = None
depends_on = None


def upgrade():
    schema = "public" if op.get_bind().dialect.name == "postgresql" else None
    op.create_table(
        "policy_automation_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("slot", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slot"),
        sa.CheckConstraint("kind IN ('collection','reconcile')", name="ck_policy_automation_kind"),
        sa.CheckConstraint(
            "trigger IN ('manual','scheduled')", name="ck_policy_automation_trigger"
        ),
        sa.CheckConstraint(
            "status IN ('running','success','partial','failed','interrupted')",
            name="ck_policy_automation_status",
        ),
        schema=schema,
    )
    op.create_index(
        "ix_policy_automation_started", "policy_automation_runs", ["started_at"], schema=schema
    )
    if schema:
        op.execute("ALTER TABLE public.policy_automation_runs ENABLE ROW LEVEL SECURITY")
        op.execute("REVOKE ALL PRIVILEGES ON TABLE public.policy_automation_runs FROM PUBLIC")
        op.execute("""
            DO $block$
            DECLARE client_role text;
            BEGIN
                FOREACH client_role IN ARRAY ARRAY['anon','authenticated','service_role']
                LOOP
                    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=client_role) THEN
                        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE public.policy_automation_runs FROM %I', client_role);
                    END IF;
                END LOOP;
            END;
            $block$;
        """)


def downgrade():
    schema = "public" if op.get_bind().dialect.name == "postgresql" else None
    op.drop_index(
        "ix_policy_automation_started", table_name="policy_automation_runs", schema=schema
    )
    op.drop_table("policy_automation_runs", schema=schema)
