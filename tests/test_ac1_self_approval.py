"""AC1: the submitter cannot approve the version they submitted (403)."""

from sqlalchemy import text

from support import APPROVER, AUTHOR, SUBMITTER_WITH_APPROVE, version_payload


VERSIONS_URL = "/api/admin/commission/versions"


def test_ac1_submitter_approving_own_version_returns_403(client, clock, session_factory):
    created = client.post(VERSIONS_URL, json=version_payload("2026-12-10"), headers=AUTHOR)
    assert created.status_code == 201, created.text
    version_id = created.json()["id"]

    submitted = client.post(f"{VERSIONS_URL}/{version_id}/submit", headers=AUTHOR)
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "pending_approval"

    # The submitter holds commission.rule.approve but is blocked as the author.
    denied = client.post(f"{VERSIONS_URL}/{version_id}/approve", headers=SUBMITTER_WITH_APPROVE)
    assert denied.status_code == 403, denied.text
    assert "submitter" in denied.json()["error"]["message"]

    unchanged = client.get(f"{VERSIONS_URL}/{version_id}", headers=AUTHOR)
    assert unchanged.status_code == 200
    assert unchanged.json()["status"] == "pending_approval"
    assert unchanged.json()["content_hash"] is None

    with session_factory() as session:
        approve_audit_rows = session.execute(
            text("SELECT count(*) FROM audit_log WHERE action = :action"),
            {"action": "commission.rule_version.approve"},
        ).scalar_one()
    assert approve_audit_rows == 0

    # Control: a different approver with the permission succeeds.
    allowed = client.post(f"{VERSIONS_URL}/{version_id}/approve", headers=APPROVER)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["version"]["status"] == "approved"
