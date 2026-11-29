"""Store private AI attempt history and explicit review approvals."""

import sqlalchemy as sa

from alembic import op

revision = "20261129_0150"
down_revision = "20261129_0140"
branch_labels = None
depends_on = None


def upgrade():
    schema = "public" if op.get_bind().dialect.name == "postgresql" else None
    op.create_table(
        "policy_analysis_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_key", sa.String(64), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("packet", sa.JSON(), nullable=False),
        sa.Column("configuration", sa.JSON(), nullable=False),
        sa.Column("base_version_id", sa.Uuid(), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("failure_code", sa.String(64), nullable=True),
        sa.Column("retryable", sa.Boolean(), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["candidate_id"], ["policy_candidates.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["base_version_id"], ["policy_versions.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("analysis_key", "attempt", name="uq_policy_analysis_attempt"),
        sa.CheckConstraint("length(analysis_key) = 64", name="ck_policy_analysis_key"),
        sa.CheckConstraint("attempt BETWEEN 1 AND 3", name="ck_policy_analysis_attempt"),
        sa.CheckConstraint(
            "status IN ('running','success','partial','failed')", name="ck_policy_analysis_status"
        ),
        schema=schema,
    )
    op.create_index(
        "ix_policy_analysis_candidate",
        "policy_analysis_runs",
        ["candidate_id", "created_at"],
        schema=schema,
    )
    op.create_table(
        "policy_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("analysis_id", sa.Uuid(), nullable=False),
        sa.Column("approval_hash", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("published_version_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["analysis_id"], ["policy_analysis_runs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["published_version_id"], ["policy_versions.id"], ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("analysis_id", "approval_hash", name="uq_policy_review_payload"),
        sa.CheckConstraint("length(approval_hash) = 64", name="ck_policy_review_hash"),
        sa.CheckConstraint(
            "status IN ('approved','published','unchanged')", name="ck_policy_review_status"
        ),
        schema=schema,
    )
    if schema:
        for table in ("policy_analysis_runs", "policy_reviews"):
            op.execute(f'ALTER TABLE public."{table}" ENABLE ROW LEVEL SECURITY')
            op.execute(f'REVOKE ALL PRIVILEGES ON TABLE public."{table}" FROM PUBLIC')
            op.execute(f"""
                DO $block$
                DECLARE client_role text;
                BEGIN
                    FOREACH client_role IN ARRAY ARRAY['anon','authenticated','service_role']
                    LOOP
                        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=client_role) THEN
                            EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE public.%I FROM %I', '{table}', client_role);
                        END IF;
                    END LOOP;
                END;
                $block$;
            """)


def downgrade():
    schema = "public" if op.get_bind().dialect.name == "postgresql" else None
    op.drop_table("policy_reviews", schema=schema)
    op.drop_index("ix_policy_analysis_candidate", table_name="policy_analysis_runs", schema=schema)
    op.drop_table("policy_analysis_runs", schema=schema)
