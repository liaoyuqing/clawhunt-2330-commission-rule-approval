"""End-to-end demo over the PostgreSQL database configured by DATABASE_URL.

Run it with ``python -m scripts.demo``. The script truncates the four business
tables, then walks two rule versions through the whole workflow:

* a backdated version is refused at submit time (AC2),
* the submitter cannot approve their own version (AC1),
* a second user approves it and locks the content hash,
* the daily activation job supersedes v1 with v2 and closes effective_to (AC3),
* every action leaves exactly one audit record (AC4).
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# The demo uses the local header identity stub; the API is fail-closed otherwise.
os.environ.setdefault("IAM_MODE", "stub")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.db import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.services.activation import activate_due_versions  # noqa: E402

ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")
AUTHOR_ID = uuid.UUID("33333333-3333-4333-8333-333333333333")
APPROVER_ID = uuid.UUID("44444444-4444-4444-8444-444444444444")
REP_ID = uuid.UUID("55555555-5555-4555-8555-555555555555")

BASE = "/api/admin/commission/versions"
APPROVE = "commission.rule.approve"


def headers(actor_id: uuid.UUID, permissions: str = "") -> dict[str, str]:
    return {
        "X-Actor-Id": str(actor_id),
        "X-Org-Id": str(ORG_ID),
        "X-Site-Id": str(SITE_ID),
        "X-Permissions": permissions,
    }


def show(step: str, payload) -> None:
    print(f"\n=== {step} ===")
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def payload(effective_from: str, rate_bps: int, note: str) -> dict:
    return {
        "org_id": str(ORG_ID),
        "site_id": str(SITE_ID),
        "effective_from": effective_from,
        "change_note": note,
        "lines": [
            {
                "rule_key": "tier-1",
                "payload": {
                    "metric": "referral_fee",
                    "basis": "contract_amount",
                    "rate_bps": rate_bps,
                    "payee_role": "sales_rep",
                    "tier_start_cents": 0,
                },
            },
        ],
    }


def create(client: TestClient, body: dict) -> str:
    response = client.post(BASE, headers=headers(AUTHOR_ID), json=body)
    response.raise_for_status()
    return response.json()["id"]


def main() -> int:
    with engine.begin() as connection:
        connection.execute(
            text("TRUNCATE commission_rule_line, commission_rule_version, audit_log, notification")
        )

    from app.integrations import iam

    iam.register_scope_members(ORG_ID, SITE_ID, [REP_ID])

    client = TestClient(app)
    today = datetime.now(timezone.utc).date()
    first_from = today + timedelta(days=7)
    second_from = today + timedelta(days=30)

    backdated = create(client, payload(today.isoformat(), 300, "backdated attempt"))
    refused = client.post(f"{BASE}/{backdated}/submit", headers=headers(AUTHOR_ID))
    show("1. submit with effective_from = today (AC2)", {
        "http_status": refused.status_code,
        "body": refused.json(),
    })

    version_one = create(client, payload(first_from.isoformat(), 300, "Q1 referral fee refresh"))
    submitted = client.post(f"{BASE}/{version_one}/submit", headers=headers(AUTHOR_ID))
    submitted.raise_for_status()
    show("2. v1 submitted", {
        "version_no": submitted.json()["version_no"],
        "status": submitted.json()["status"],
        "submitted_at": submitted.json()["submitted_at"],
    })

    self_approval = client.post(
        f"{BASE}/{version_one}/approve", headers=headers(AUTHOR_ID, APPROVE)
    )
    show("3. submitter approves their own version (AC1)", {
        "http_status": self_approval.status_code,
        "body": self_approval.json(),
    })

    approved = client.post(f"{BASE}/{version_one}/approve", headers=headers(APPROVER_ID, APPROVE))
    approved.raise_for_status()
    show("4. v1 approved by a second user", {
        "status": approved.json()["version"]["status"],
        "content_hash": approved.json()["version"]["content_hash"],
        "diff_summary": approved.json()["diff_summary"]["text"],
    })

    first_run = datetime.combine(first_from, time(0, 5), tzinfo=timezone.utc)
    with SessionLocal() as session:
        report = activate_due_versions(session, now=first_run)
    show("5. activation job at 00:05 UTC", report.to_dict())

    version_two = create(client, payload(second_from.isoformat(), 400, "raise tier-1 to 4%"))
    client.post(f"{BASE}/{version_two}/submit", headers=headers(AUTHOR_ID)).raise_for_status()
    second_approval = client.post(
        f"{BASE}/{version_two}/approve", headers=headers(APPROVER_ID, APPROVE)
    )
    second_approval.raise_for_status()
    show("6. v2 approved against the active v1", second_approval.json()["diff_summary"]["changed"])

    second_run = datetime.combine(second_from, time(0, 5), tzinfo=timezone.utc)
    with SessionLocal() as session:
        report = activate_due_versions(session, now=second_run)
    show("7. v2 activated, v1 superseded (AC3)", report.to_dict())

    with SessionLocal() as session:
        rows = session.execute(
            text(
                "SELECT version_no, status, effective_from, effective_to "
                "FROM commission_rule_version ORDER BY version_no"
            )
        ).all()
    show("8. version rows", [
        {
            "version_no": row.version_no,
            "status": row.status,
            "effective_from": row.effective_from.isoformat(),
            "effective_to": row.effective_to.isoformat() if row.effective_to else None,
        }
        for row in rows
    ])

    with SessionLocal() as session:
        audit = session.execute(
            text("SELECT action, actor_id FROM audit_log ORDER BY created_at, action")
        ).all()
        kinds = session.execute(
            text("SELECT kind, count(*) AS total FROM notification GROUP BY kind ORDER BY kind")
        ).all()
    show("9. audit log (AC4)", [{"action": row.action, "actor_id": str(row.actor_id)} for row in audit])
    show("10. notifications", [{"kind": row.kind, "count": row.total} for row in kinds])

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
