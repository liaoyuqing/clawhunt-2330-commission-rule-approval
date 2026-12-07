"""State machine, permissions, diff summary, schema validation, notifications."""

from datetime import datetime, timezone

from sqlalchemy import text

from app.services.activation import activate_due_versions
from support import (
    APPROVER,
    AUTHOR,
    AUTHOR_ID,
    ORG_ID,
    REP_A_ID,
    REP_B_ID,
    SITE_ID,
    rule_line,
    version_payload,
)

VERSIONS_URL = "/api/admin/commission/versions"


def _create(client, effective_from="2026-12-20", lines=None, change_note="quarterly commission schedule"):
    created = client.post(
        VERSIONS_URL,
        json=version_payload(effective_from, lines=lines, change_note=change_note),
        headers=AUTHOR,
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _pending(client, effective_from="2026-12-20", lines=None) -> str:
    version_id = _create(client, effective_from=effective_from, lines=lines)
    submitted = client.post(f"{VERSIONS_URL}/{version_id}/submit", headers=AUTHOR)
    assert submitted.status_code == 200, submitted.text
    return version_id


def test_approve_requires_the_approve_permission(client):
    version_id = _pending(client)
    denied = client.post(f"{VERSIONS_URL}/{version_id}/approve", headers=AUTHOR)
    assert denied.status_code == 403, denied.text
    assert "commission.rule.approve" in denied.json()["error"]["message"]


def test_reject_requires_a_reason(client):
    version_id = _pending(client)
    empty = client.post(f"{VERSIONS_URL}/{version_id}/reject", json={"reason": "   "}, headers=APPROVER)
    assert empty.status_code == 422, empty.text
    assert "reason" in empty.json()["error"]["message"]

    status_now = client.get(f"{VERSIONS_URL}/{version_id}", headers=AUTHOR).json()["status"]
    assert status_now == "pending_approval"


def test_withdraw_only_by_the_submitter(client):
    version_id = _pending(client)
    denied = client.post(f"{VERSIONS_URL}/{version_id}/withdraw", headers=APPROVER)
    assert denied.status_code == 403, denied.text
    assert "submitter" in denied.json()["error"]["message"]

    allowed = client.post(f"{VERSIONS_URL}/{version_id}/withdraw", headers=AUTHOR)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] == "withdrawn"


def test_invalid_transitions_return_409(client):
    version_id = _create(client)

    draft_approval = client.post(f"{VERSIONS_URL}/{version_id}/approve", headers=APPROVER)
    assert draft_approval.status_code == 409, draft_approval.text
    assert draft_approval.json()["error"]["code"] == "invalid_state_transition"

    assert client.post(f"{VERSIONS_URL}/{version_id}/submit", headers=AUTHOR).status_code == 200
    duplicate_submit = client.post(f"{VERSIONS_URL}/{version_id}/submit", headers=AUTHOR)
    assert duplicate_submit.status_code == 409, duplicate_submit.text

    assert client.post(f"{VERSIONS_URL}/{version_id}/withdraw", headers=AUTHOR).status_code == 200
    after_withdraw = client.post(f"{VERSIONS_URL}/{version_id}/approve", headers=APPROVER)
    assert after_withdraw.status_code == 409, after_withdraw.text


def test_rejected_version_can_be_copied_into_a_new_draft(client):
    version_id = _pending(client)
    assert client.post(
        f"{VERSIONS_URL}/{version_id}/reject",
        json={"reason": "please split the tier"},
        headers=APPROVER,
    ).status_code == 200

    copied = client.post(f"{VERSIONS_URL}/{version_id}/copy-as-draft", headers=AUTHOR)
    assert copied.status_code == 201, copied.text
    clone = copied.json()
    assert clone["status"] == "draft"
    assert clone["version_no"] == 2
    assert [line["rule_key"] for line in clone["lines"]] == [line["rule_key"] for line in client.get(
        f"{VERSIONS_URL}/{version_id}", headers=AUTHOR
    ).json()["lines"]]

    draft_id = clone["id"]
    from_draft = client.post(f"{VERSIONS_URL}/{draft_id}/copy-as-draft", headers=AUTHOR)
    assert from_draft.status_code == 409, from_draft.text
    assert "only rejected versions" in from_draft.json()["error"]["message"]


def test_approve_returns_diff_against_the_active_version(client, clock, session_factory):
    first_id = _pending(client, effective_from="2026-12-10", lines=[rule_line("tier-1", 300), rule_line("tier-2", 500)])
    assert client.post(f"{VERSIONS_URL}/{first_id}/approve", headers=APPROVER).status_code == 200
    with session_factory() as session:
        activate_due_versions(session, now=datetime(2026, 12, 10, 0, 5, tzinfo=timezone.utc))

    clock.set(datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc))
    second_id = _pending(
        client,
        effective_from="2026-12-20",
        lines=[rule_line("tier-1", 400), rule_line("tier-2", 500), rule_line("tier-3", 100)],
    )
    approved = client.post(f"{VERSIONS_URL}/{second_id}/approve", headers=APPROVER)
    assert approved.status_code == 200, approved.text

    diff = approved.json()["diff_summary"]
    assert diff["base_version_id"] == first_id
    assert diff["base_version_no"] == 1
    assert diff["summary"] == {"added": 1, "removed": 0, "changed": 1, "unchanged": 1}
    assert diff["text"] == "1 added / 0 removed / 1 changed / 1 unchanged"
    assert diff["changed"][0]["rule_key"] == "tier-1"
    assert diff["changed"][0]["from"]["rate_bps"] == 300
    assert diff["changed"][0]["to"]["rate_bps"] == 400
    assert diff["base_is_first_version"] is False


def test_first_approval_reports_an_empty_base(client):
    version_id = _pending(client)
    approved = client.post(f"{VERSIONS_URL}/{version_id}/approve", headers=APPROVER)
    assert approved.status_code == 200, approved.text
    diff = approved.json()["diff_summary"]
    assert diff["base_version_id"] is None
    assert diff["base_is_first_version"] is True
    assert diff["summary"] == {"added": 1, "removed": 0, "changed": 0, "unchanged": 0}


def test_approval_and_activation_emit_in_app_notifications(client, clock, session_factory):
    from app.integrations import iam

    iam.register_scope_members(ORG_ID, SITE_ID, [REP_A_ID, REP_B_ID])

    version_id = _pending(client, effective_from="2026-12-10")
    assert client.post(f"{VERSIONS_URL}/{version_id}/approve", headers=APPROVER).status_code == 200

    with session_factory() as session:
        kinds = dict(session.execute(text("SELECT kind, count(*) FROM notification GROUP BY kind")).all())
    assert kinds == {"commission_rule.approved": 1, "commission_rule.upcoming_change": 2}

    with session_factory() as session:
        activate_due_versions(session, now=datetime(2026, 12, 10, 0, 5, tzinfo=timezone.utc))

    with session_factory() as session:
        rows = session.execute(
            text("SELECT recipient_id, title FROM notification WHERE kind = :kind"),
            {"kind": "commission_rule.activated"},
        ).all()
    assert {str(row.recipient_id) for row in rows} == {str(REP_A_ID), str(REP_B_ID)}
    assert all("已于 2026-12-10 起生效" in row.title for row in rows)


def test_submit_rejects_rule_lines_that_fail_the_json_schema(client):
    bad_rate = [{"rule_key": "tier-1", "payload": {
        "metric": "referral_fee",
        "basis": "contract_amount",
        "rate_bps": 20000,
        "payee_role": "sales_rep",
    }}]
    version_id = _create(client, lines=bad_rate)
    submitted = client.post(f"{VERSIONS_URL}/{version_id}/submit", headers=AUTHOR)
    assert submitted.status_code == 422, submitted.text
    assert any("rate_bps" in item for item in submitted.json()["error"]["details"])

    missing_field = [{"rule_key": "tier-2", "payload": {"basis": "contract_amount", "rate_bps": 100}}]
    second_id = _create(client, lines=missing_field)
    rejected_payload = client.post(f"{VERSIONS_URL}/{second_id}/submit", headers=AUTHOR)
    assert rejected_payload.status_code == 422, rejected_payload.text
    assert any("metric" in item for item in rejected_payload.json()["error"]["details"])


def test_submit_requires_rules_and_a_change_note(client):
    empty = _create(client, lines=[])
    assert "at least one rule line" in client.post(
        f"{VERSIONS_URL}/{empty}/submit", headers=AUTHOR
    ).json()["error"]["details"][0]

    no_note = _create(client, change_note=None)
    response = client.post(f"{VERSIONS_URL}/{no_note}/submit", headers=AUTHOR)
    assert response.status_code == 422, response.text
    assert any("change_note" in item for item in response.json()["error"]["details"])


def test_create_rejects_duplicate_rule_keys(client):
    duplicate = client.post(
        VERSIONS_URL,
        json=version_payload("2026-12-20", lines=[rule_line("tier-1"), rule_line("tier-1", 500)]),
        headers=AUTHOR,
    )
    assert duplicate.status_code == 422, duplicate.text
    assert "duplicate rule_key" in duplicate.json()["error"]["details"][0]


def test_missing_identity_headers_return_401(client):
    response = client.post(VERSIONS_URL, json=version_payload("2026-12-20"))
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "unauthorized"
