"""HTTP surface: /api/admin/commission/versions/{vid}/..."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.clock import get_now
from app.db import get_session
from app.integrations.iam import Actor, current_actor
from app.schemas import ApproveOut, RejectRequest, VersionCreate, VersionOut
from app.services import versions as service

router = APIRouter(prefix="/commission/versions", tags=["commission-rule-versions"])


@router.post("", response_model=VersionOut, status_code=status.HTTP_201_CREATED)
def create_version(
    payload: VersionCreate,
    session: Session = Depends(get_session),
    actor: Actor = Depends(current_actor),
    now: datetime = Depends(get_now),
) -> VersionOut:
    version = service.create_draft(session, actor, payload, now)
    return VersionOut.model_validate(version)


@router.get("/{version_id}", response_model=VersionOut)
def read_version(
    version_id: UUID,
    session: Session = Depends(get_session),
    actor: Actor = Depends(current_actor),
) -> VersionOut:
    version = service.get_version(session, actor, version_id)
    return VersionOut.model_validate(version)


@router.post("/{version_id}/submit", response_model=VersionOut)
def submit_version(
    version_id: UUID,
    session: Session = Depends(get_session),
    actor: Actor = Depends(current_actor),
    now: datetime = Depends(get_now),
) -> VersionOut:
    version, _audit_id = service.submit_version(session, actor, version_id, now)
    return VersionOut.model_validate(version)


@router.post("/{version_id}/approve", response_model=ApproveOut)
def approve_version(
    version_id: UUID,
    session: Session = Depends(get_session),
    actor: Actor = Depends(current_actor),
    now: datetime = Depends(get_now),
) -> ApproveOut:
    version, diff_summary, warnings, audit_id = service.approve_version(
        session, actor, version_id, now
    )
    return ApproveOut(
        version=VersionOut.model_validate(version),
        diff_summary=diff_summary,
        warnings=warnings,
        audit_log_id=audit_id,
    )


@router.post("/{version_id}/reject", response_model=VersionOut)
def reject_version(
    version_id: UUID,
    payload: RejectRequest,
    session: Session = Depends(get_session),
    actor: Actor = Depends(current_actor),
    now: datetime = Depends(get_now),
) -> VersionOut:
    version, _audit_id = service.reject_version(session, actor, version_id, payload.reason, now)
    return VersionOut.model_validate(version)


@router.post("/{version_id}/withdraw", response_model=VersionOut)
def withdraw_version(
    version_id: UUID,
    session: Session = Depends(get_session),
    actor: Actor = Depends(current_actor),
    now: datetime = Depends(get_now),
) -> VersionOut:
    version, _audit_id = service.withdraw_version(session, actor, version_id, now)
    return VersionOut.model_validate(version)


@router.post(
    "/{version_id}/copy-as-draft",
    response_model=VersionOut,
    status_code=status.HTTP_201_CREATED,
)
def copy_as_draft(
    version_id: UUID,
    session: Session = Depends(get_session),
    actor: Actor = Depends(current_actor),
    now: datetime = Depends(get_now),
) -> VersionOut:
    version = service.copy_as_draft(session, actor, version_id, now)
    return VersionOut.model_validate(version)
