"""Private orchestration history; source snapshots and AI attempts use existing tables."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, CheckConstraint, DateTime, Index, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class PolicyAutomationRun(Base):
    __tablename__ = "policy_automation_runs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    slot: Mapped[str | None] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        CheckConstraint("kind IN ('collection','reconcile')", name="ck_policy_automation_kind"),
        CheckConstraint("trigger IN ('manual','scheduled')", name="ck_policy_automation_trigger"),
        CheckConstraint(
            "status IN ('running','success','partial','failed','interrupted')",
            name="ck_policy_automation_status",
        ),
        Index("ix_policy_automation_started", "started_at"),
    )
