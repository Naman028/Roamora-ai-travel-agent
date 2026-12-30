from __future__ import annotations

from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Integer, JSON, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.features.accounts.models import Base, now


class Plan(Base):
    __tablename__ = "plans"
    __table_args__ = (UniqueConstraint("id", "owner_id"), CheckConstraint("days BETWEEN 1 AND 14"), CheckConstraint("version BETWEEN 1 AND 500"))
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    destination: Mapped[str] = mapped_column(String(160))
    start_date: Mapped[date] = mapped_column(Date)
    days: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PlanVersion(Base):
    """Append only. The size limit of ``snapshot`` and the guard against changes exist only in the migration."""

    __tablename__ = "plan_versions"
    __table_args__ = (
        ForeignKeyConstraint(["plan_id", "owner_id"], ["plans.id", "plans.owner_id"], ondelete="CASCADE"),
        UniqueConstraint("plan_id", "operation_id"),
        CheckConstraint("version BETWEEN 1 AND 500"),
        CheckConstraint("parent_version >= 1 AND parent_version < version"),
    )
    plan_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    # What undo goes back to; None when there is nothing before it.
    parent_version: Mapped[int | None] = mapped_column(Integer)
    operation: Mapped[str] = mapped_column(String(32))
    operation_id: Mapped[UUID] = mapped_column(Uuid)
    digest: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict[str, object]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
