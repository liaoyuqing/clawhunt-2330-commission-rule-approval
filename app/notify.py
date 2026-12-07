"""In-app notification writer.

S2-NOTIFY is a separate ticket. Notifications are stored in the local
notification table in the same transaction as the business change; a
downstream worker can later deliver them. Integration point: replace the
insert with a message-queue publish once the notification service exists.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import Notification

KIND_APPROVED = "commission_rule.approved"
KIND_REJECTED = "commission_rule.rejected"
KIND_WITHDRAWN = "commission_rule.withdrawn"
KIND_UPCOMING_CHANGE = "commission_rule.upcoming_change"
KIND_ACTIVATED = "commission_rule.activated"


def notify(
    session: Session,
    *,
    now: datetime,
    actor_id: uuid.UUID,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    recipient_id: uuid.UUID,
    kind: str,
    title: str,
    body: str,
    payload: dict[str, Any] | None = None,
) -> uuid.UUID:
    row = Notification(
        id=uuid.uuid4(),
        org_id=org_id,
        site_id=site_id,
        created_at=now,
        created_by=actor_id,
        updated_at=now,
        recipient_id=recipient_id,
        kind=kind,
        title=title,
        body=body,
        payload=payload,
    )
    session.add(row)
    session.flush()
    return row.id
