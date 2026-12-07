"""Rule version approval state machine.

Transitions: draft -> pending_approval -> approved | rejected | withdrawn, then
approved -> active -> superseded through the daily activation job. Every
transition writes exactly one configuration-change audit row and the relevant
in-app notifications inside the same database transaction.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import audit, notify
from app.clock import as_utc
from app.diff import build_diff_summary
from app.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.hash import compute_content_hash
from app.integrations import iam
from app.models import (
    STATUS_ACTIVE,
    STATUS_APPROVED,
    STATUS_DRAFT,
    STATUS_PENDING_APPROVAL,
    STATUS_REJECTED,
    STATUS_SUPERSEDED,
    STATUS_WITHDRAWN,
    CommissionRuleLine,
    CommissionRuleVersion,
)
from app.rule_schema import validate_rule_line
from app.schemas import RuleLineIn, VersionCreate
from app.snapshot import snapshot_version

AUDIT_SUBMIT = "commission.rule_version.submit"
AUDIT_APPROVE = "commission.rule_version.approve"
AUDIT_REJECT = "commission.rule_version.reject"
AUDIT_WITHDRAW = "commission.rule_version.withdraw"
AUDIT_ACTIONS = (AUDIT_SUBMIT, AUDIT_APPROVE, AUDIT_REJECT, AUDIT_WITHDRAW)

# Single source of truth for the workflow graph. Every service function checks
# its move through can_transition(), so the table and the code cannot drift.
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    STATUS_DRAFT: frozenset({STATUS_PENDING_APPROVAL}),
    STATUS_PENDING_APPROVAL: frozenset({STATUS_APPROVED, STATUS_REJECTED, STATUS_WITHDRAWN}),
    STATUS_APPROVED: frozenset({STATUS_ACTIVE}),
    STATUS_ACTIVE: frozenset({STATUS_SUPERSEDED}),
    STATUS_REJECTED: frozenset(),
    STATUS_WITHDRAWN: frozenset(),
    STATUS_SUPERSEDED: frozenset(),
}


def can_transition(current: str, target: str) -> bool:
    """True when the workflow allows moving a version from current to target."""
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())


def _lock_org(session: Session, org_id: uuid.UUID) -> None:
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": str(org_id)})


def _next_version_no(session: Session, org_id: uuid.UUID) -> int:
    current = session.scalar(
        select(func.max(CommissionRuleVersion.version_no)).where(CommissionRuleVersion.org_id == org_id)
    )
    return (current or 0) + 1


def _load_for_update(session: Session, version_id: uuid.UUID, actor: iam.Actor) -> CommissionRuleVersion:
    version = session.scalars(
        select(CommissionRuleVersion)
        .where(
            CommissionRuleVersion.id == version_id,
            CommissionRuleVersion.deleted_at.is_(None),
        )
        .with_for_update()
    ).one_or_none()
    if version is None or version.org_id != actor.org_id:
        raise NotFound("commission rule version not found")
    return version


def _current_active(session: Session, org_id: uuid.UUID, site_id: uuid.UUID) -> CommissionRuleVersion | None:
    return session.scalars(
        select(CommissionRuleVersion)
        .where(
            CommissionRuleVersion.org_id == org_id,
            CommissionRuleVersion.site_id == site_id,
            CommissionRuleVersion.status == STATUS_ACTIVE,
            CommissionRuleVersion.deleted_at.is_(None),
        )
        .order_by(CommissionRuleVersion.effective_from.desc())
    ).first()


def _validate_line_keys(lines: list[RuleLineIn] | list[CommissionRuleLine]) -> None:
    keys = [line.rule_key for line in lines]
    duplicates = sorted({key for key in keys if keys.count(key) > 1})
    if duplicates:
        raise ValidationFailed(
            "rule_key must be unique within a version",
            details=[f"duplicate rule_key: {key}" for key in duplicates],
        )


def _validate_for_submit(version: CommissionRuleVersion, now: datetime) -> None:
    problems: list[str] = []
    if not version.lines:
        problems.append("at least one rule line is required")
    if not (version.change_note or "").strip():
        problems.append("change_note is required before submitting for approval")
    earliest = now.date() + timedelta(days=1)
    if version.effective_from < earliest:
        problems.append(
            "effective_from must be on or after "
            f"{earliest.isoformat()} (submission date {now.date().isoformat()} plus one day; backdated activation is not allowed)"
        )
    for line in version.lines:
        for message in validate_rule_line(line.payload):
            problems.append(f"rule line {line.rule_key}: {message}")
    if problems:
        raise ValidationFailed("rule version failed submission validation", details=problems)


def _notify(
    session: Session,
    version: CommissionRuleVersion,
    now: datetime,
    actor_id: uuid.UUID,
    recipient_id: uuid.UUID,
    kind: str,
    title: str,
    body: str,
    payload: dict | None = None,
) -> None:
    notify.notify(
        session,
        now=now,
        actor_id=actor_id,
        org_id=version.org_id,
        site_id=version.site_id,
        recipient_id=recipient_id,
        kind=kind,
        title=title,
        body=body,
        payload=payload,
    )


def _notify_scope(
    session: Session,
    version: CommissionRuleVersion,
    now: datetime,
    actor_id: uuid.UUID,
    kind: str,
    title: str,
    body: str,
    payload: dict | None = None,
) -> None:
    for member in iam.resolve_scope_members(version.org_id, version.site_id):
        _notify(session, version, now, actor_id, member, kind, title, body, payload)


def get_version(session: Session, actor: iam.Actor, version_id: uuid.UUID) -> CommissionRuleVersion:
    version = session.scalars(
        select(CommissionRuleVersion).where(
            CommissionRuleVersion.id == version_id,
            CommissionRuleVersion.deleted_at.is_(None),
        )
    ).one_or_none()
    if version is None or version.org_id != actor.org_id:
        raise NotFound("commission rule version not found")
    return version


def create_draft(
    session: Session,
    actor: iam.Actor,
    payload: VersionCreate,
    now: datetime,
) -> CommissionRuleVersion:
    now = as_utc(now)
    if payload.org_id != actor.org_id:
        raise Forbidden("the acting identity cannot create versions for another organisation")
    _validate_line_keys(payload.lines)
    _lock_org(session, payload.org_id)
    version = CommissionRuleVersion(
        id=uuid.uuid4(),
        org_id=payload.org_id,
        site_id=payload.site_id,
        created_at=now,
        created_by=actor.actor_id,
        updated_at=now,
        version_no=_next_version_no(session, payload.org_id),
        status=STATUS_DRAFT,
        effective_from=payload.effective_from,
        change_note=payload.change_note,
    )
    for index, line in enumerate(payload.lines, start=1):
        version.lines.append(
            CommissionRuleLine(
                id=uuid.uuid4(),
                org_id=payload.org_id,
                site_id=payload.site_id,
                created_at=now,
                created_by=actor.actor_id,
                updated_at=now,
                line_no=index,
                rule_key=line.rule_key,
                payload=line.payload,
            )
        )
    session.add(version)
    session.flush()
    session.commit()
    session.refresh(version)
    return version


def submit_version(
    session: Session,
    actor: iam.Actor,
    version_id: uuid.UUID,
    now: datetime,
) -> tuple[CommissionRuleVersion, uuid.UUID]:
    now = as_utc(now)
    version = _load_for_update(session, version_id, actor)
    if not can_transition(version.status, STATUS_PENDING_APPROVAL):
        raise Conflict(f"only draft versions can be submitted (current status: {version.status})")
    _validate_for_submit(version, now)
    before = snapshot_version(version)
    version.status = STATUS_PENDING_APPROVAL
    version.submitted_at = now
    version.submitted_by = actor.actor_id
    version.updated_at = now
    audit_id = audit.record(
        session,
        now=now,
        actor_id=actor.actor_id,
        org_id=version.org_id,
        site_id=version.site_id,
        action=AUDIT_SUBMIT,
        entity_id=version.id,
        before=before,
        after=snapshot_version(version),
        note="submitted for approval",
    )
    session.commit()
    session.refresh(version)
    return version, audit_id


def approve_version(
    session: Session,
    actor: iam.Actor,
    version_id: uuid.UUID,
    now: datetime,
) -> tuple[CommissionRuleVersion, dict, list[dict[str, str]], uuid.UUID]:
    now = as_utc(now)
    version = _load_for_update(session, version_id, actor)
    iam.require_permission(actor, iam.APPROVE_PERMISSION)
    if version.submitted_by is not None and version.submitted_by == actor.actor_id:
        raise Forbidden("the submitter cannot approve the rule version they submitted")
    if not can_transition(version.status, STATUS_APPROVED):
        raise Conflict(f"only pending_approval versions can be approved (current status: {version.status})")

    current_active = _current_active(session, version.org_id, version.site_id)
    warnings: list[dict[str, str]] = []
    if current_active is not None and version.effective_from <= current_active.effective_from:
        # The ticket does not forbid this ordering, so approval must not block it.
        # Surface it instead: the overlap is a business decision, not a schema error.
        warnings.append(
            {
                "code": "overlaps_active",
                "message": (
                    f"approved effective_from {version.effective_from.isoformat()} is not later than "
                    f"the currently active version v{current_active.version_no} "
                    f"({current_active.effective_from.isoformat()}); activation will need business confirmation"
                ),
            }
        )

    diff_summary = build_diff_summary(current_active, version)
    before = snapshot_version(version)
    version.content_hash = compute_content_hash(version.lines)
    version.status = STATUS_APPROVED
    version.approved_at = now
    version.approved_by = actor.actor_id
    version.updated_at = now
    audit_id = audit.record(
        session,
        now=now,
        actor_id=actor.actor_id,
        org_id=version.org_id,
        site_id=version.site_id,
        action=AUDIT_APPROVE,
        entity_id=version.id,
        before=before,
        after=snapshot_version(version),
        note=f"approved, content_hash {version.content_hash}",
    )
    if version.submitted_by is not None:
        _notify(
            session,
            version,
            now,
            actor.actor_id,
            version.submitted_by,
            notify.KIND_APPROVED,
            f"规则版本 v{version.version_no} 已审批通过",
            f"将于 {version.effective_from.isoformat()} 起生效，审批人 {actor.actor_id}。",
            {"version_no": version.version_no, "effective_from": version.effective_from.isoformat()},
        )
    _notify_scope(
        session,
        version,
        now,
        actor.actor_id,
        notify.KIND_UPCOMING_CHANGE,
        f"提成规则将于 {version.effective_from.isoformat()} 起调整",
        f"规则版本 v{version.version_no} 已审批通过，请提前核对适用范围内的提成比例。",
        {"version_no": version.version_no, "effective_from": version.effective_from.isoformat()},
    )
    session.commit()
    session.refresh(version)
    return version, diff_summary, warnings, audit_id


def reject_version(
    session: Session,
    actor: iam.Actor,
    version_id: uuid.UUID,
    reason: str,
    now: datetime,
) -> tuple[CommissionRuleVersion, uuid.UUID]:
    now = as_utc(now)
    version = _load_for_update(session, version_id, actor)
    iam.require_permission(actor, iam.APPROVE_PERMISSION)
    if not can_transition(version.status, STATUS_REJECTED):
        raise Conflict(f"only pending_approval versions can be rejected (current status: {version.status})")
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValidationFailed("a rejection reason is required", details=["reason must not be empty"])

    before = snapshot_version(version)
    version.status = STATUS_REJECTED
    version.rejected_at = now
    version.rejected_by = actor.actor_id
    version.rejection_reason = clean_reason
    version.updated_at = now
    audit_id = audit.record(
        session,
        now=now,
        actor_id=actor.actor_id,
        org_id=version.org_id,
        site_id=version.site_id,
        action=AUDIT_REJECT,
        entity_id=version.id,
        before=before,
        after=snapshot_version(version),
        note=f"rejected: {clean_reason}",
    )
    if version.submitted_by is not None:
        _notify(
            session,
            version,
            now,
            actor.actor_id,
            version.submitted_by,
            notify.KIND_REJECTED,
            f"规则版本 v{version.version_no} 已驳回",
            f"驳回原因：{clean_reason}。可复制为新草稿后重新提交。",
            {"version_no": version.version_no, "reason": clean_reason},
        )
    session.commit()
    session.refresh(version)
    return version, audit_id


def withdraw_version(
    session: Session,
    actor: iam.Actor,
    version_id: uuid.UUID,
    now: datetime,
) -> tuple[CommissionRuleVersion, uuid.UUID]:
    now = as_utc(now)
    version = _load_for_update(session, version_id, actor)
    if version.submitted_by != actor.actor_id:
        raise Forbidden("only the submitter can withdraw a pending version")
    if not can_transition(version.status, STATUS_WITHDRAWN):
        raise Conflict(f"only pending_approval versions can be withdrawn (current status: {version.status})")

    before = snapshot_version(version)
    version.status = STATUS_WITHDRAWN
    version.withdrawn_at = now
    version.withdrawn_by = actor.actor_id
    version.updated_at = now
    audit_id = audit.record(
        session,
        now=now,
        actor_id=actor.actor_id,
        org_id=version.org_id,
        site_id=version.site_id,
        action=AUDIT_WITHDRAW,
        entity_id=version.id,
        before=before,
        after=snapshot_version(version),
        note="withdrawn by submitter",
    )
    if version.submitted_by is not None:
        _notify(
            session,
            version,
            now,
            actor.actor_id,
            version.submitted_by,
            notify.KIND_WITHDRAWN,
            f"规则版本 v{version.version_no} 已撤回",
            "该版本已退回提交人，不再进入审批。",
            {"version_no": version.version_no},
        )
    session.commit()
    session.refresh(version)
    return version, audit_id


def copy_as_draft(
    session: Session,
    actor: iam.Actor,
    version_id: uuid.UUID,
    now: datetime,
) -> CommissionRuleVersion:
    now = as_utc(now)
    version = _load_for_update(session, version_id, actor)
    if version.status != STATUS_REJECTED:
        raise Conflict(
            f"only rejected versions can be copied into a new draft (current status: {version.status})"
        )
    _lock_org(session, version.org_id)
    clone = CommissionRuleVersion(
        id=uuid.uuid4(),
        org_id=version.org_id,
        site_id=version.site_id,
        created_at=now,
        created_by=actor.actor_id,
        updated_at=now,
        version_no=_next_version_no(session, version.org_id),
        status=STATUS_DRAFT,
        effective_from=version.effective_from,
        change_note=version.change_note,
    )
    for line in version.lines:
        clone.lines.append(
            CommissionRuleLine(
                id=uuid.uuid4(),
                org_id=version.org_id,
                site_id=version.site_id,
                created_at=now,
                created_by=actor.actor_id,
                updated_at=now,
                line_no=line.line_no,
                rule_key=line.rule_key,
                payload=line.payload,
            )
        )
    session.add(clone)
    session.flush()
    session.commit()
    session.refresh(clone)
    return clone
