"""Preserve private unreviewed policy source snapshots."""

import sqlalchemy as sa

from alembic import op

revision = "20261129_0130"
down_revision = "20261127_0120"
branch_labels = None
depends_on = None


def upgrade():
    schema = "public" if op.get_bind().dialect.name == "postgresql" else None
    op.create_table(
        "policy_candidates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_url", sa.String(2048), nullable=False),
        sa.Column("external_id", sa.String(100), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("collected_on", sa.Date(), nullable=False),
        sa.Column("assessed_on", sa.Date(), nullable=False),
        sa.Column("review_status", sa.String(16), nullable=False),
        sa.Column("review_reason", sa.Text(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_url", "external_id", "content_hash", name="uq_policy_candidates_snapshot"
        ),
        sa.CheckConstraint("review_status = 'pending'", name="ck_policy_candidates_status"),
        sa.CheckConstraint("length(content_hash) = 64", name="ck_policy_candidates_hash"),
        sa.CheckConstraint("length(review_reason) > 0", name="ck_policy_candidates_reason"),
        sa.CheckConstraint("assessed_on >= collected_on", name="ck_policy_candidates_dates"),
        schema=schema,
    )
    if schema:
        op.execute("ALTER TABLE public.policy_candidates ENABLE ROW LEVEL SECURITY")
        op.execute("REVOKE ALL PRIVILEGES ON TABLE public.policy_candidates FROM PUBLIC")
        op.execute("""
            DO $block$
            DECLARE client_role text;
            BEGIN
                FOREACH client_role IN ARRAY ARRAY['anon','authenticated','service_role']
                LOOP
                    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=client_role) THEN
                        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE public.policy_candidates FROM %I',client_role);
                    END IF;
                END LOOP;
            END;
            $block$;
        """)


def downgrade():
    schema = "public" if op.get_bind().dialect.name == "postgresql" else None
    op.drop_table("policy_candidates", schema=schema)
