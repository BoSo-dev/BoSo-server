"""Track source comparisons without changing published or held policy data."""

import sqlalchemy as sa

from alembic import op

revision = "20261129_0140"
down_revision = "20261129_0130"
branch_labels = None
depends_on = None


def upgrade():
    schema = "public" if op.get_bind().dialect.name == "postgresql" else None
    op.create_table(
        "policy_collection_states",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_url", sa.String(2048), nullable=False),
        sa.Column("external_id", sa.String(100), nullable=False),
        sa.Column("policy_id", sa.Uuid(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("last_collected_on", sa.Date(), nullable=True),
        sa.Column("candidate_id", sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["policy_id"], ["policies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["candidate_id"], ["policy_candidates.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("source_url", "external_id", name="uq_policy_collection_identity"),
        sa.CheckConstraint("revision >= 0", name="ck_policy_collection_revision"),
        sa.CheckConstraint(
            "content_hash IS NULL OR length(content_hash) = 64", name="ck_policy_collection_hash"
        ),
        schema=schema,
    )
    if schema:
        op.execute("ALTER TABLE public.policy_collection_states ENABLE ROW LEVEL SECURITY")
        op.execute("REVOKE ALL PRIVILEGES ON TABLE public.policy_collection_states FROM PUBLIC")
        op.execute("""
            DO $block$
            DECLARE client_role text;
            BEGIN
                FOREACH client_role IN ARRAY ARRAY['anon','authenticated','service_role']
                LOOP
                    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=client_role) THEN
                        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE public.policy_collection_states FROM %I',client_role);
                    END IF;
                END LOOP;
            END;
            $block$;
        """)


def downgrade():
    schema = "public" if op.get_bind().dialect.name == "postgresql" else None
    op.drop_table("policy_collection_states", schema=schema)
