"""ORM models for the commission rule version approval flow.

Every business table carries the shared column set required by the platform:
id (UUID), org_id, site_id, created_at, created_by, updated_at, deleted_at.
All timestamps are timezone-aware and stored in UTC. Monetary amounts are
integer cents inside the rule line payload.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.clock import utcnow
from app.db import Base

STATUS_DRAFT = "draft"
STATUS_PENDING_APPROVAL = "pending_approval"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_WITHDRAWN = "withdrawn"
STATUS_ACTIVE = "active"
STATUS_SUPERSEDED = "superseded"

VERSION_STATUSES = (
    STATUS_DRAFT,
    STATUS_PENDING_APPROVAL,
    STATUS_APPROVED,
    STATUS_REJECTED,
    STATUS_WITHDRAWN,
    STATUS_ACTIVE,
    STATUS_SUPERSEDED,
)

_STATUS_SQL = ", ".join(f"'{status}'" for status in VERSION_STATUSES)


class TimestampMixin:
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)


class CommissionRuleVersion(TimestampMixin, Base):
    __tablename__ = "commission_rule_version"
    __table_args__ = (
        UniqueConstraint("org_id", "version_no", name="uq_commission_rule_version_org_version_no"),
        CheckConstraint("status IN (" + _STATUS_SQL + ")", name="ck_commission_rule_version_status"),
        Index("ix_commission_rule_version_org_site_status", "org_id", "site_id", "status"),
        Index("ix_commission_rule_version_effective_from", "effective_from"),
    )

    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=STATUS_DRAFT)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True, default=None)
    change_note: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)

    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, default=None)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, default=None)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, default=None)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    withdrawn_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, default=None)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)

    lines: Mapped[list["CommissionRuleLine"]] = relationship(
        back_populates="version",
        cascade="all, delete-orphan",
        order_by="CommissionRuleLine.line_no",
        lazy="selectin",
    )


class CommissionRuleLine(TimestampMixin, Base):
    __tablename__ = "commission_rule_line"
    __table_args__ = (
        UniqueConstraint("version_id", "rule_key", name="uq_commission_rule_line_version_rule_key"),
        Index("ix_commission_rule_line_version_id", "version_id"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("commission_rule_version.id", ondelete="CASCADE"), nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_key: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)

    version: Mapped[CommissionRuleVersion] = relationship(back_populates="lines")


class AuditLog(TimestampMixin, Base):
    """Local implementation of the S2-AUDIT configuration-change record."""

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_action", "action"),
        Index("ix_audit_log_entity", "entity_type", "entity_id"),
    )

    action: Mapped[str] = mapped_column(String(80), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    before_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True, default=None)
    after_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True, default=None)
    note: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)


class Notification(TimestampMixin, Base):
    """In-app notification outbox (S2-NOTIFY stub, written in the same transaction)."""

    __tablename__ = "notification"
    __table_args__ = (Index("ix_notification_recipient", "recipient_id"),)

    recipient_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True, default=None)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
