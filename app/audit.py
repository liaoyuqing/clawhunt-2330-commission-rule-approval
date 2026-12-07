"""Audit log writer for configuration changes.

S2-AUDIT is a separate ticket. Until its API is available these rows are
persisted in the local audit_log table, inside the same transaction as the
state change, so a rolled-back transition never leaves an audit row behind.
Integration point: swap ``record`` for the S2-AUDIT client call and keep the
call sites unchanged.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditLog

CATEGORY_CONFIG_CHANGE = "config_change"
ENTITY_COMMISSION_RULE_VERSION = "commission_rule_version"


def record(
    session: Session,
    *,
    now: datetime,
    actor_id: uuid.UUID,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    action: str,
    entity_id: uuid.UUID,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    note: str | None = None,
) -> uuid.UUID:
    row = AuditLog(
        id=uuid.uuid4(),
        org_id=org_id,
        site_id=site_id,
        created_at=now,
        created_by=actor_id,
        updated_at=now,
        action=action,
        category=CATEGORY_CONFIG_CHANGE,
        entity_type=ENTITY_COMMISSION_RULE_VERSION,
        entity_id=entity_id,
        actor_id=actor_id,
        before_data=before,
        after_data=after,
        note=note,
    )
    session.add(row)
    session.flush()
    return row.id
