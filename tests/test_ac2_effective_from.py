"""AC2: effective_from on the submission day is rejected with 422."""

from datetime import timedelta

from support import AUTHOR, version_payload

VERSIONS_URL = "/api/admin/commission/versions"


def _draft(client, effective_from: str) -> str:
    created = client.post(VERSIONS_URL, json=version_payload(effective_from), headers=AUTHOR)
    assert created.status_code == 201, created.text
    return created.json()["id"]


def test_ac2_effective_from_today_returns_422(client, clock):
    today = clock.now.date()
    version_id = _draft(client, today.isoformat())

    submitted = client.post(f"{VERSIONS_URL}/{version_id}/submit", headers=AUTHOR)
    assert submitted.status_code == 422, submitted.text
    error = submitted.json()["error"]
    assert error["code"] == "validation_failed"
    assert any("effective_from" in item for item in error["details"]), error

    still_draft = client.get(f"{VERSIONS_URL}/{version_id}", headers=AUTHOR).json()
    assert still_draft["status"] == "draft"
    assert still_draft["submitted_at"] is None


def test_ac2_backdated_effective_from_returns_422(client, clock):
    yesterday = (clock.now.date() - timedelta(days=1)).isoformat()
    version_id = _draft(client, yesterday)

    submitted = client.post(f"{VERSIONS_URL}/{version_id}/submit", headers=AUTHOR)
    assert submitted.status_code == 422, submitted.text
    assert any("effective_from" in item for item in submitted.json()["error"]["details"])


def test_ac2_effective_from_tomorrow_is_accepted(client, clock):
    tomorrow = (clock.now.date() + timedelta(days=1)).isoformat()
    version_id = _draft(client, tomorrow)

    submitted = client.post(f"{VERSIONS_URL}/{version_id}/submit", headers=AUTHOR)
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "pending_approval"
