"""AC4: each of the four approval actions writes exactly one audit row."""

from sqlalchemy import text

from support import APPROVER, AUTHOR, version_payload

VERSIONS_URL = "/api/admin/commission/versions"

SUBMIT = "commission.rule_version.submit"
APPROVE = "commission.rule_version.approve"
REJECT = "commission.rule_version.reject"
WITHDRAW = "commission.rule_version.withdraw"


def _count(session_factory, action: str) -> int:
    with session_factory() as session:
        return session.execute(
            text("SELECT count(*) FROM audit_log WHERE action = :action"),
            {"action": action},
        ).scalar_one()


def _pending_version(client, effective_from: str = "2026-12-20") -> str:
    created = client.post(VERSIONS_URL, json=version_payload(effective_from), headers=AUTHOR)
    assert created.status_code == 201, created.text
    version_id = created.json()["id"]
    submitted = client.post(f"{VERSIONS_URL}/{version_id}/submit", headers=AUTHOR)
    assert submitted.status_code == 200, submitted.text
    return version_id


def test_ac4_submit_writes_one_audit_record(client, session_factory):
    _pending_version(client)
    assert _count(session_factory, SUBMIT) == 1


def test_ac4_approve_writes_one_audit_record(client, session_factory):
    version_id = _pending_version(client)
    assert client.post(f"{VERSIONS_URL}/{version_id}/approve", headers=APPROVER).status_code == 200
    assert _count(session_factory, APPROVE) == 1


def test_ac4_reject_writes_one_audit_record(client, session_factory):
    version_id = _pending_version(client)
    rejected = client.post(
        f"{VERSIONS_URL}/{version_id}/reject",
        json={"reason": "rate exceeds the approved band"},
        headers=APPROVER,
    )
    assert rejected.status_code == 200, rejected.text
    assert _count(session_factory, REJECT) == 1


def test_ac4_withdraw_writes_one_audit_record(client, session_factory):
    version_id = _pending_version(client)
    withdrawn = client.post(f"{VERSIONS_URL}/{version_id}/withdraw", headers=AUTHOR)
    assert withdrawn.status_code == 200, withdrawn.text
    assert _count(session_factory, WITHDRAW) == 1


def test_ac4_every_action_is_recorded_with_full_context(client, session_factory):
    approve_id = _pending_version(client)
    assert client.post(f"{VERSIONS_URL}/{approve_id}/approve", headers=APPROVER).status_code == 200

    reject_id = _pending_version(client)
    assert client.post(
        f"{VERSIONS_URL}/{reject_id}/reject",
        json={"reason": "missing tier definition"},
        headers=APPROVER,
    ).status_code == 200

    withdraw_id = _pending_version(client)
    assert client.post(f"{VERSIONS_URL}/{withdraw_id}/withdraw", headers=AUTHOR).status_code == 200

    with session_factory() as session:
        rows = session.execute(
            text(
                "SELECT action, category, entity_type, entity_id, actor_id, before_data, after_data "
                "FROM audit_log ORDER BY action"
            )
        ).all()

    assert [row.action for row in rows] == sorted([SUBMIT, SUBMIT, SUBMIT, APPROVE, REJECT, WITHDRAW])
    counts = {action: [row.action for row in rows].count(action) for action in (SUBMIT, APPROVE, REJECT, WITHDRAW)}
    assert counts == {SUBMIT: 3, APPROVE: 1, REJECT: 1, WITHDRAW: 1}

    for row in rows:
        assert row.category == "config_change"
        assert row.entity_type == "commission_rule_version"
        assert row.before_data is not None and row.after_data is not None
        if row.action == SUBMIT:
            assert row.before_data["status"] == "draft"
            assert row.after_data["status"] == "pending_approval"
        if row.action == APPROVE:
            assert row.before_data["status"] == "pending_approval"
            assert row.after_data["status"] == "approved"
            assert len(row.after_data["content_hash"]) == 64
        if row.action == REJECT:
            assert row.after_data["status"] == "rejected"
        if row.action == WITHDRAW:
            assert row.after_data["status"] == "withdrawn"
