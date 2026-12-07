"""AC3: the daily job activates the new version and supersedes the old one.

The previous active version must receive effective_to equal to the new
version effective_from, and both status changes must commit atomically.
"""

from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from app.models import CommissionRuleVersion
from app.services import activation
from app.services.activation import activate_due_versions
from support import APPROVER, AUTHOR, version_payload

VERSIONS_URL = "/api/admin/commission/versions"


def _approved_version(client, effective_from: str) -> str:
    created = client.post(VERSIONS_URL, json=version_payload(effective_from), headers=AUTHOR)
    assert created.status_code == 201, created.text
    version_id = created.json()["id"]

    submitted = client.post(f"{VERSIONS_URL}/{version_id}/submit", headers=AUTHOR)
    assert submitted.status_code == 200, submitted.text

    approved = client.post(f"{VERSIONS_URL}/{version_id}/approve", headers=APPROVER)
    assert approved.status_code == 200, approved.text
    assert approved.json()["version"]["status"] == "approved"
    return version_id


def _run_job(session_factory, when: datetime):
    with session_factory() as session:
        return activate_due_versions(session, now=when)


def test_ac3_due_version_is_activated_and_previous_is_superseded(client, clock, session_factory):
    first_id = _approved_version(client, "2026-12-10")

    # Nothing happens before the effective date.
    early = _run_job(session_factory, datetime(2026, 12, 9, 0, 5, tzinfo=timezone.utc))
    assert early.activated == []
    assert client.get(f"{VERSIONS_URL}/{first_id}", headers=AUTHOR).json()["status"] == "approved"

    activated = _run_job(session_factory, datetime(2026, 12, 10, 0, 5, tzinfo=timezone.utc))
    assert [row["version_id"] for row in activated.activated] == [first_id]
    first = client.get(f"{VERSIONS_URL}/{first_id}", headers=AUTHOR).json()
    assert first["status"] == "active"
    assert first["effective_to"] is None

    clock.set(datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc))
    second_id = _approved_version(client, "2026-12-15")

    applied = _run_job(session_factory, datetime(2026, 12, 15, 0, 5, tzinfo=timezone.utc))
    assert [row["version_id"] for row in applied.activated] == [second_id]
    assert [row["version_id"] for row in applied.superseded] == [first_id]
    assert applied.superseded[0]["effective_to"] == "2026-12-15"

    old = client.get(f"{VERSIONS_URL}/{first_id}", headers=AUTHOR).json()
    new = client.get(f"{VERSIONS_URL}/{second_id}", headers=AUTHOR).json()
    assert old["status"] == "superseded"
    assert new["status"] == "active"
    assert old["effective_to"] == new["effective_from"] == "2026-12-15"
    assert new["effective_to"] is None

    with session_factory() as session:
        active_count = session.scalar(
            select(func.count()).select_from(CommissionRuleVersion).where(
                CommissionRuleVersion.status == "active"
            )
        )
    assert active_count == 1

    # Running the job twice is harmless.
    again = _run_job(session_factory, datetime(2026, 12, 16, 0, 5, tzinfo=timezone.utc))
    assert again.activated == []
    assert again.superseded == []


def test_ac3_activation_is_atomic(client, clock, session_factory, monkeypatch):
    first_id = _approved_version(client, "2026-12-10")
    _run_job(session_factory, datetime(2026, 12, 10, 0, 5, tzinfo=timezone.utc))

    clock.set(datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc))
    second_id = _approved_version(client, "2026-12-15")

    original_record = activation.audit.record
    calls = {"count": 0}

    def failing_record(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("simulated failure after the supersede write")
        return original_record(*args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(activation.audit, "record", failing_record)
        with pytest.raises(RuntimeError):
            _run_job(session_factory, datetime(2026, 12, 15, 0, 5, tzinfo=timezone.utc))

    old = client.get(f"{VERSIONS_URL}/{first_id}", headers=AUTHOR).json()
    new = client.get(f"{VERSIONS_URL}/{second_id}", headers=AUTHOR).json()
    assert old["status"] == "active"
    assert old["effective_to"] is None
    assert new["status"] == "approved"
