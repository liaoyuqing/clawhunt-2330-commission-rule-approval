"""The IAM stub is fail-closed: without IAM_MODE=stub every call is a 503."""

from sqlalchemy import text

from support import AUTHOR, version_payload

VERSIONS_URL = "/api/admin/commission/versions"


def test_real_mode_rejects_the_request_and_writes_nothing(client, session_factory, monkeypatch):
    monkeypatch.setenv("IAM_MODE", "real")

    response = client.post(
        VERSIONS_URL, json=version_payload("2026-12-20"), headers=AUTHOR
    )

    assert response.status_code == 503, response.text
    error = response.json()["error"]
    assert error["code"] == "iam_not_configured"
    assert "IAM_MODE=stub" in error["message"]

    with session_factory() as session:
        versions = session.execute(text("SELECT count(*) FROM commission_rule_version")).scalar_one()
        audit_rows = session.execute(text("SELECT count(*) FROM audit_log")).scalar_one()
    assert versions == 0
    assert audit_rows == 0


def test_real_mode_also_blocks_reads(client, monkeypatch):
    monkeypatch.setenv("IAM_MODE", "real")
    response = client.get(f"{VERSIONS_URL}/00000000-0000-4000-8000-000000000000", headers=AUTHOR)
    assert response.status_code == 503, response.text


def test_healthz_stays_available_in_real_mode(client, monkeypatch):
    monkeypatch.setenv("IAM_MODE", "real")
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_an_unknown_mode_value_is_treated_as_real(client, monkeypatch):
    monkeypatch.setenv("IAM_MODE", "stubbed")
    response = client.post(VERSIONS_URL, json=version_payload("2026-12-20"), headers=AUTHOR)
    assert response.status_code == 503, response.text
