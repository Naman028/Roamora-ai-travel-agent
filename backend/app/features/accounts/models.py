from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Integer, JSON, String, UniqueConstraint, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Profile(Base):
    __tablename__ = "profiles"
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("id", "owner_id"), CheckConstraint("revision >= 0"))
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        ForeignKeyConstraint(["conversation_id", "owner_id"], ["conversations.id", "conversations.owner_id"], ondelete="CASCADE"),
        UniqueConstraint("id", "owner_id"),
        UniqueConstraint("conversation_id", "operation_id", "role"),
        UniqueConstraint("conversation_id", "sequence"),
        CheckConstraint("sequence >= 0 AND sequence < 200"),
        CheckConstraint("role IN ('user', 'assistant')"),
        CheckConstraint("model_variant IN ('base', 'fine_tuned')"),
        CheckConstraint("(role = 'assistant' AND response IS NOT NULL) OR (role = 'user' AND response IS NULL)"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    conversation_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    operation_id: Mapped[UUID] = mapped_column(Uuid)
    sequence: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(String)
    model_variant: Mapped[str] = mapped_column(String(16))
    response: Mapped[dict[str, object] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Trip(Base):
    __tablename__ = "trips"
    __table_args__ = (UniqueConstraint("id", "owner_id"), CheckConstraint("version >= 1"))
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TripVersion(Base):
    __tablename__ = "trip_versions"
    __table_args__ = (
        ForeignKeyConstraint(["trip_id", "owner_id"], ["trips.id", "trips.owner_id"], ondelete="CASCADE"),
        UniqueConstraint("trip_id", "version"),
        CheckConstraint("version >= 1"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    trip_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    version: Mapped[int] = mapped_column(Integer)
    # Provenance remains after conversation deletion; the immutable snapshot is authoritative.
    source_message_id: Mapped[UUID] = mapped_column(Uuid)
    snapshot: Mapped[dict[str, object]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
