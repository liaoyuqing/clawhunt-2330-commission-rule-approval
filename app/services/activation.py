"""Daily activation job (00:05 UTC): approved versions become active.

All status changes of one run happen in a single transaction: the previously
active version is superseded and stamped with effective_to = the new version
effective_from, then the new version is activated. If any step fails the run
leaves no partial state.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, notify
from app.clock import as_utc
from app.integrations import iam
from app.models import (
    STATUS_ACTIVE,
    STATUS_APPROVED,
    STATUS_SUPERSEDED,
    CommissionRuleVersion,
)
from app.services.versions import can_transition
from app.snapshot import snapshot_version

SYSTEM_ACTOR_ID = uuid.UUID("00000000-0000-4000-8000-00000000ffff")
AUDIT_ACTIVATE = "commission.rule_version.activate"
AUDIT_SUPERSEDE = "commission.rule_version.supersede"


@dataclass
class ActivationReport:
    ran_at: datetime
    activated: list[dict[str, Any]] = field(default_factory=list)
    superseded: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ran_at": self.ran_at.isoformat(),
            "activated": self.activated,
            "superseded": self.superseded,
            "skipped": self.skipped,
        }


def _notify_scope(
    session: Session,
    version: CommissionRuleVersion,
    now: datetime,
    title: str,
    body: str,
) -> None:
    payload = {
        "version_no": version.version_no,
        "effective_from": version.effective_from.isoformat(),
    }
    for member in iam.resolve_scope_members(version.org_id, version.site_id):
        notify.notify(
            session,
            now=now,
            actor_id=SYSTEM_ACTOR_ID,
            org_id=version.org_id,
            site_id=version.site_id,
            recipient_id=member,
            kind=notify.KIND_ACTIVATED,
            title=title,
            body=body,
            payload=payload,
        )


def activate_due_versions(session: Session, now: datetime | None = None) -> ActivationReport:
    now = as_utc(now)
    today = now.date()
    report = ActivationReport(ran_at=now)

    due = list(
        session.scalars(
            select(CommissionRuleVersion)
            .where(
                CommissionRuleVersion.deleted_at.is_(None),
                CommissionRuleVersion.status == STATUS_APPROVED,
                CommissionRuleVersion.effective_from <= today,
            )
            .order_by(CommissionRuleVersion.effective_from, CommissionRuleVersion.version_no)
            .with_for_update()
        )
    )

    for candidate in due:
        active_versions = list(
            session.scalars(
                select(CommissionRuleVersion)
                .where(
                    CommissionRuleVersion.deleted_at.is_(None),
                    CommissionRuleVersion.org_id == candidate.org_id,
                    CommissionRuleVersion.site_id == candidate.site_id,
                    CommissionRuleVersion.status == STATUS_ACTIVE,
                )
                .with_for_update()
            )
        )
        blocking = [row for row in active_versions if row.effective_from >= candidate.effective_from]
        if blocking:
            report.skipped.append(
                {
                    "version_id": str(candidate.id),
                    "version_no": candidate.version_no,
                    "reason": "an active version already starts on or after this effective date",
                }
            )
            continue

        if not can_transition(candidate.status, STATUS_ACTIVE):
            raise RuntimeError(f"activation is not allowed from status {candidate.status}")

        for previous in active_versions:
            if not can_transition(previous.status, STATUS_SUPERSEDED):
                raise RuntimeError(f"supersede is not allowed from status {previous.status}")
            before = snapshot_version(previous)
            previous.status = STATUS_SUPERSEDED
            previous.effective_to = candidate.effective_from
            previous.superseded_at = now
            previous.updated_at = now
            audit.record(
                session,
                now=now,
                actor_id=SYSTEM_ACTOR_ID,
                org_id=previous.org_id,
                site_id=previous.site_id,
                action=AUDIT_SUPERSEDE,
                entity_id=previous.id,
                before=before,
                after=snapshot_version(previous),
                note=f"superseded by version {candidate.version_no}",
            )
            report.superseded.append(
                {
                    "version_id": str(previous.id),
                    "version_no": previous.version_no,
                    "effective_to": candidate.effective_from.isoformat(),
                }
            )

        before = snapshot_version(candidate)
        candidate.status = STATUS_ACTIVE
        candidate.activated_at = now
        candidate.updated_at = now
        audit.record(
            session,
            now=now,
            actor_id=SYSTEM_ACTOR_ID,
            org_id=candidate.org_id,
            site_id=candidate.site_id,
            action=AUDIT_ACTIVATE,
            entity_id=candidate.id,
            before=before,
            after=snapshot_version(candidate),
            note=f"activated by the daily 00:05 UTC job at {now.isoformat()}",
        )
        _notify_scope(
            session,
            candidate,
            now,
            f"提成规则已于 {candidate.effective_from.isoformat()} 起生效",
            f"规则版本 v{candidate.version_no} 已生效，请按新规则计算提成。",
        )
        report.activated.append(
            {
                "version_id": str(candidate.id),
                "version_no": candidate.version_no,
                "effective_from": candidate.effective_from.isoformat(),
            }
        )

    session.commit()
    return report
