"""Approval must not block an effective_from that precedes the active version.

The ticket does not require that ordering, so the API approves the version and
returns a non-blocking ``overlaps_active`` warning instead of a 422.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from app.models import AuditLog
from app.services.activation import activate_due_versions
from support import APPROVER, AUTHOR, version_payload

VERSIONS_URL = "/api/admin/commission/versions"


def _submit_and_approve(client, effective_from: str) -> dict:
    created = client.post(VERSIONS_URL, json=version_payload(effective_from), headers=AUTHOR)
    assert created.status_code == 201, created.text
    version_id = created.json()["id"]

    submitted = client.post(f"{VERSIONS_URL}/{version_id}/submit", headers=AUTHOR)
    assert submitted.status_code == 200, submitted.text

    approved = client.post(f"{VERSIONS_URL}/{version_id}/approve", headers=APPROVER)
    assert approved.status_code == 200, approved.text
    return approved.json()


def test_approve_succeeds_and_warns_when_effective_from_precedes_the_active_version(
    client, clock, session_factory
):
    _submit_and_approve(client, "2026-12-20")
    with session_factory() as session:
        activated = activate_due_versions(session, now=datetime(2026, 12, 20, 0, 5, tzinfo=timezone.utc))
    assert len(activated.activated) == 1

    # A version authored later but effective before the version that is active now.
    clock.set(datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc))
    body = _submit_and_approve(client, "2026-12-11")

    assert body["version"]["status"] == "approved"
    assert body["version"]["effective_from"] == "2026-12-11"
    assert body["version"]["content_hash"] is not None
    assert len(body["version"]["content_hash"]) == 64
    assert [warning["code"] for warning in body["warnings"]] == ["overlaps_active"]
    assert "2026-12-20" in body["warnings"][0]["message"]
    assert "not later than" in body["warnings"][0]["message"]

    with session_factory() as session:
        actions = session.scalars(
            select(AuditLog.action).where(AuditLog.entity_id == uuid.UUID(body["version"]["id"]))
        ).all()
    assert "commission.rule_version.approve" in actions


def test_approve_has_no_warning_when_effective_from_is_later(client):
    body = _submit_and_approve(client, "2026-12-20")

    assert body["version"]["status"] == "approved"
    assert body["warnings"] == []
