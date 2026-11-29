from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


class Policy(Base):
    __tablename__ = "policies"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    policy_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    is_example: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (CheckConstraint("length(policy_key) > 0", name="ck_policies_key"),)


class PolicyCandidate(Base):
    """Private immutable source snapshots; never queried as published policies."""

    __tablename__ = "policy_candidates"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    external_id: Mapped[str] = mapped_column(String(100), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    collected_on: Mapped[date] = mapped_column(Date, nullable=False)
    assessed_on: Mapped[date] = mapped_column(Date, nullable=False)
    review_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    review_reason: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "source_url", "external_id", "content_hash", name="uq_policy_candidates_snapshot"
        ),
        CheckConstraint("review_status = 'pending'", name="ck_policy_candidates_status"),
        CheckConstraint("length(content_hash) = 64", name="ck_policy_candidates_hash"),
        CheckConstraint("length(review_reason) > 0", name="ck_policy_candidates_reason"),
        CheckConstraint("assessed_on >= collected_on", name="ck_policy_candidates_dates"),
    )


class PolicyCollectionState(Base):
    """Private comparison cursor; publication and legacy snapshots remain immutable."""

    __tablename__ = "policy_collection_states"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    external_id: Mapped[str] = mapped_column(String(100), nullable=False)
    policy_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("policies.id", ondelete="RESTRICT")
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content_hash: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    last_collected_on: Mapped[date | None] = mapped_column(Date)
    candidate_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("policy_candidates.id", ondelete="RESTRICT")
    )

    __table_args__ = (
        UniqueConstraint("source_url", "external_id", name="uq_policy_collection_identity"),
        CheckConstraint("revision >= 0", name="ck_policy_collection_revision"),
        CheckConstraint(
            "content_hash IS NULL OR length(content_hash) = 64", name="ck_policy_collection_hash"
        ),
    )


class PolicyVersion(Base):
    __tablename__ = "policy_versions"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    policy_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("policies.id", ondelete="RESTRICT"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    summary: Mapped[str] = mapped_column(String(1000), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    change_summary: Mapped[str] = mapped_column(String(2000), nullable=False)
    lifecycle: Mapped[str] = mapped_column(String(16), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    reviewed_on: Mapped[date] = mapped_column(Date, nullable=False)
    reviewed_by: Mapped[str] = mapped_column(String(100), nullable=False)
    eligibility: Mapped[dict] = mapped_column(JSON, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    sources: Mapped[list["PolicySource"]] = relationship(order_by="PolicySource.source_key")
    actions: Mapped[list["PolicyAction"]] = relationship(order_by="PolicyAction.action_key")

    __table_args__ = (
        UniqueConstraint("policy_id", "version", name="uq_policy_versions_number"),
        CheckConstraint("version > 0", name="ck_policy_versions_number"),
        CheckConstraint("length(content_hash) = 64", name="ck_policy_versions_hash"),
        CheckConstraint(
            "effective_until IS NULL OR effective_until >= effective_from",
            name="ck_policy_versions_period",
        ),
        CheckConstraint("lifecycle IN ('active', 'ended')", name="ck_policy_versions_lifecycle"),
        CheckConstraint(
            "category IN ('transport_card', 'transport_fare', 'transport_support', 'transport_service')",
            name="ck_policy_versions_category",
        ),
        Index("ix_policy_versions_effective", "policy_id", "effective_from", "version"),
    )


class PolicySource(Base):
    __tablename__ = "policy_sources"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    version_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("policy_versions.id", ondelete="RESTRICT"), nullable=False
    )
    source_key: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(100))
    checked_on: Mapped[date] = mapped_column(Date, nullable=False)
    usage_note: Mapped[str] = mapped_column(String(1000), nullable=False)
    reuse_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        UniqueConstraint("version_id", "source_key", name="uq_policy_sources_key"),
        CheckConstraint(
            "kind IN ('public_api', 'official_page', 'example')", name="ck_policy_sources_kind"
        ),
        CheckConstraint("reuse_confirmed", name="ck_policy_sources_reuse"),
    )


class PolicyAction(Base):
    __tablename__ = "policy_actions"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    version_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("policy_versions.id", ondelete="RESTRICT"), nullable=False
    )
    action_key: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date)
    url: Mapped[str | None] = mapped_column(String(2048))

    __table_args__ = (
        UniqueConstraint("version_id", "action_key", name="uq_policy_actions_key"),
        Index("ix_policy_actions_due_date", "due_date"),
    )


class PolicyAnalysisRun(Base):
    """One immutable outcome per analysis attempt; a short-lived claim precedes AI IO."""

    __tablename__ = "policy_analysis_runs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    candidate_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("policy_candidates.id", ondelete="RESTRICT"), nullable=False
    )
    analysis_key: Mapped[str] = mapped_column(String(64), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    packet: Mapped[dict] = mapped_column(JSON, nullable=False)
    configuration: Mapped[dict] = mapped_column(JSON, nullable=False)
    base_version_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("policy_versions.id", ondelete="RESTRICT")
    )
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(64))
    retryable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    lease_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("analysis_key", "attempt", name="uq_policy_analysis_attempt"),
        CheckConstraint("length(analysis_key) = 64", name="ck_policy_analysis_key"),
        CheckConstraint("attempt BETWEEN 1 AND 3", name="ck_policy_analysis_attempt"),
        CheckConstraint(
            "status IN ('running','success','partial','failed')", name="ck_policy_analysis_status"
        ),
        Index("ix_policy_analysis_candidate", "candidate_id", "created_at"),
    )


class PolicyReview(Base):
    """Explicit operator approval and its immutable reviewed publication payload."""

    __tablename__ = "policy_reviews"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    analysis_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("policy_analysis_runs.id", ondelete="RESTRICT"), nullable=False
    )
    approval_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="approved")
    published_version_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("policy_versions.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("analysis_id", "approval_hash", name="uq_policy_review_payload"),
        CheckConstraint("length(approval_hash) = 64", name="ck_policy_review_hash"),
        CheckConstraint(
            "status IN ('approved','published','unchanged')", name="ck_policy_review_status"
        ),
    )
