"""Shared constants and helpers for the acceptance tests."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any

ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")
AUTHOR_ID = uuid.UUID("33333333-3333-4333-8333-333333333333")
APPROVER_ID = uuid.UUID("44444444-4444-4444-8444-444444444444")
REP_A_ID = uuid.UUID("55555555-5555-4555-8555-555555555555")
REP_B_ID = uuid.UUID("66666666-6666-4666-8666-666666666666")

APPROVE_PERMISSION = "commission.rule.approve"

# 09:00 UTC on a fixed business day; tests may move it forward.  
DEFAULT_NOW = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)


class FrozenClock:
    """Callable dependency override returned by the clock fixture."""

    def __init__(self, initial: datetime) -> None:
        self.now = initial

    def __call__(self) -> datetime:
        return self.now

    def set(self, value: datetime) -> None:
        self.now = value


def headers(
    actor_id: uuid.UUID = AUTHOR_ID,
    permissions: tuple[str, ...] = (),
    org_id: uuid.UUID = ORG_ID,
    site_id: uuid.UUID = SITE_ID,
) -> dict[str, str]:
    return {
        "X-Actor-Id": str(actor_id),
        "X-Org-Id": str(org_id),
        "X-Site-Id": str(site_id),
        "X-Permissions": ",".join(permissions),
    }


AUTHOR = headers()
APPROVER = headers(APPROVER_ID, (APPROVE_PERMISSION,))
SUBMITTER_WITH_APPROVE = headers(AUTHOR_ID, (APPROVE_PERMISSION,))


def rule_line(rule_key: str = "tier-1", rate_bps: int = 300) -> dict[str, Any]:
    return {
        "rule_key": rule_key,
        "payload": {
            "metric": "referral_fee",
            "basis": "contract_amount",
            "rate_bps": rate_bps,
            "payee_role": "sales_rep",
        },
    }


def version_payload(
    effective_from: str | date,
    lines: list[dict[str, Any]] | None = None,
    change_note: str | None = "quarterly commission schedule",
) -> dict[str, Any]:
    if isinstance(effective_from, date):
        effective_from = effective_from.isoformat()
    payload: dict[str, Any] = {
        "org_id": str(ORG_ID),
        "site_id": str(SITE_ID),
        "effective_from": effective_from,
        "change_note": change_note,
        "lines": lines if lines is not None else [rule_line()],
    }
    return payload
