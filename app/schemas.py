"""Request and response models for the version approval API."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RuleLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_key: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any]


class VersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: UUID
    site_id: UUID
    effective_from: date
    change_note: str | None = Field(default=None, max_length=2000)
    lines: list[RuleLineIn] = Field(default_factory=list)


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="", max_length=2000)


class RuleLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    line_no: int
    rule_key: str
    payload: dict[str, Any]


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    site_id: UUID
    version_no: int
    status: str
    effective_from: date
    effective_to: date | None
    change_note: str | None
    content_hash: str | None
    submitted_at: datetime | None
    submitted_by: UUID | None
    approved_at: datetime | None
    approved_by: UUID | None
    rejected_at: datetime | None
    rejected_by: UUID | None
    rejection_reason: str | None
    withdrawn_at: datetime | None
    withdrawn_by: UUID | None
    activated_at: datetime | None
    superseded_at: datetime | None
    created_at: datetime
    created_by: UUID
    updated_at: datetime
    lines: list[RuleLineOut]


class ApproveOut(BaseModel):
    version: VersionOut
    diff_summary: dict[str, Any]
    # Non-blocking advisories (for example effective_from earlier than the
    # currently active version); approval itself still succeeds.
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    audit_log_id: UUID
