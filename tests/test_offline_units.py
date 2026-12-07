"""Offline unit tests: pure logic only, no database and no network.

These run without DATABASE_URL / TEST_DATABASE_URL and without PostgreSQL:

    python -m pytest -q tests/test_offline_units.py

They cover the content hash, the version diff, rule-line JSON Schema
validation and the workflow transition table.
"""

from __future__ import annotations

import hashlib
import uuid
from types import SimpleNamespace

from app.diff import build_diff_summary
from app.hash import compute_content_hash
from app.models import (
    STATUS_ACTIVE,
    STATUS_APPROVED,
    STATUS_DRAFT,
    STATUS_PENDING_APPROVAL,
    STATUS_REJECTED,
    STATUS_SUPERSEDED,
    STATUS_WITHDRAWN,
)
from app.rule_schema import validate_rule_line
from app.services.versions import ALLOWED_TRANSITIONS, can_transition


def line(rule_key: str, rate_bps: int = 300, **extra) -> SimpleNamespace:
    payload = {
        "metric": "referral_fee",
        "basis": "contract_amount",
        "rate_bps": rate_bps,
        "payee_role": "sales_rep",
    }
    payload.update(extra)
    return SimpleNamespace(rule_key=rule_key, payload=payload)


def version(lines, version_no: int = 1, content_hash: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.UUID(f"00000000-0000-4000-8000-{version_no:012d}"),
        version_no=version_no,
        content_hash=content_hash,
        lines=list(lines),
    )


# --- content hash ---------------------------------------------------------


def test_hash_is_stable_for_the_same_lines():
    lines = [line("tier-1", 300), line("tier-2", 500)]
    assert compute_content_hash(lines) == compute_content_hash(lines)


def test_hash_is_order_independent_because_lines_are_sorted_by_rule_key():
    forward = [line("tier-1", 300), line("tier-2", 500)]
    backward = [line("tier-2", 500), line("tier-1", 300)]
    assert compute_content_hash(forward) == compute_content_hash(backward)


def test_hash_ignores_payload_key_order():
    first = SimpleNamespace(rule_key="tier-1", payload={"metric": "referral_fee", "rate_bps": 300})
    second = SimpleNamespace(rule_key="tier-1", payload={"rate_bps": 300, "metric": "referral_fee"})
    assert compute_content_hash([first]) == compute_content_hash([second])


def test_hash_changes_when_a_rate_changes():
    assert compute_content_hash([line("tier-1", 300)]) != compute_content_hash([line("tier-1", 301)])


def test_hash_of_no_lines_is_the_sha256_of_an_empty_json_array():
    assert compute_content_hash([]) == hashlib.sha256(b"[]").hexdigest()


# --- diff summary ---------------------------------------------------------


def _diff():
    base = version([line("tier-1", 300), line("tier-2", 500)], version_no=1, content_hash="a" * 64)
    candidate = version([line("tier-1", 400), line("tier-3", 100)], version_no=2)
    return base, candidate, build_diff_summary(base, candidate)


def test_diff_reports_added_rule_keys():
    _, _, diff = _diff()
    assert [row["rule_key"] for row in diff["added"]] == ["tier-3"]


def test_diff_reports_removed_rule_keys():
    _, _, diff = _diff()
    assert [row["rule_key"] for row in diff["removed"]] == ["tier-2"]


def test_diff_reports_changed_rule_keys_with_both_sides():
    _, _, diff = _diff()
    assert [row["rule_key"] for row in diff["changed"]] == ["tier-1"]
    assert diff["changed"][0]["from"]["rate_bps"] == 300
    assert diff["changed"][0]["to"]["rate_bps"] == 400


def test_diff_counts_and_text_summary():
    _, _, diff = _diff()
    assert diff["summary"] == {"added": 1, "removed": 1, "changed": 1, "unchanged": 0}
    assert diff["text"] == "1 added / 1 removed / 1 changed / 0 unchanged"


def test_diff_marks_identical_lines_as_unchanged():
    lines = [line("tier-1", 300), line("tier-2", 500)]
    diff = build_diff_summary(version(lines, 1), version(lines, 2))
    assert diff["unchanged_rule_keys"] == ["tier-1", "tier-2"]
    assert diff["summary"] == {"added": 0, "removed": 0, "changed": 0, "unchanged": 2}


def test_first_version_has_no_base():
    candidate = version([line("tier-1")], version_no=1)
    diff = build_diff_summary(None, candidate)
    assert diff["base_version_id"] is None
    assert diff["base_is_first_version"] is True
    assert diff["summary"]["added"] == 1


# --- rule line schema -----------------------------------------------------


def test_valid_rule_line_passes():
    assert validate_rule_line(line("tier-1").payload) == []


def test_valid_rule_line_with_optional_tier_fields_passes():
    payload = line("tier-1", tier_start_cents=0, tier_end_cents=1000000).payload
    assert validate_rule_line(payload) == []


def test_missing_required_field_is_reported():
    payload = {"basis": "contract_amount", "rate_bps": 300, "payee_role": "sales_rep"}
    errors = validate_rule_line(payload)
    assert errors and any("metric" in item for item in errors)


def test_unknown_property_is_rejected():
    payload = line("tier-1", min_amount_cents=0).payload
    errors = validate_rule_line(payload)
    assert errors and any("Additional properties" in item for item in errors)


def test_rate_above_one_hundred_percent_is_rejected():
    errors = validate_rule_line(line("tier-1", 20000).payload)
    assert errors and any("rate_bps" in item for item in errors)


def test_rate_must_be_an_integer():
    errors = validate_rule_line(line("tier-1", "high").payload)
    assert errors and any("rate_bps" in item for item in errors)


# --- workflow transition table --------------------------------------------


def test_legal_transitions():
    legal = [
        (STATUS_DRAFT, STATUS_PENDING_APPROVAL),
        (STATUS_PENDING_APPROVAL, STATUS_APPROVED),
        (STATUS_PENDING_APPROVAL, STATUS_REJECTED),
        (STATUS_PENDING_APPROVAL, STATUS_WITHDRAWN),
        (STATUS_APPROVED, STATUS_ACTIVE),
        (STATUS_ACTIVE, STATUS_SUPERSEDED),
    ]
    for current, target in legal:
        assert can_transition(current, target), (current, target)


def test_illegal_transitions_are_rejected():
    illegal = [
        (STATUS_DRAFT, STATUS_APPROVED),
        (STATUS_DRAFT, STATUS_ACTIVE),
        (STATUS_PENDING_APPROVAL, STATUS_ACTIVE),
        (STATUS_APPROVED, STATUS_SUPERSEDED),
        (STATUS_REJECTED, STATUS_PENDING_APPROVAL),
        (STATUS_WITHDRAWN, STATUS_PENDING_APPROVAL),
        (STATUS_SUPERSEDED, STATUS_ACTIVE),
        (STATUS_ACTIVE, STATUS_APPROVED),
    ]
    for current, target in illegal:
        assert not can_transition(current, target), (current, target)


def test_terminal_statuses_have_no_outgoing_transitions():
    assert ALLOWED_TRANSITIONS[STATUS_REJECTED] == frozenset()
    assert ALLOWED_TRANSITIONS[STATUS_WITHDRAWN] == frozenset()
    assert ALLOWED_TRANSITIONS[STATUS_SUPERSEDED] == frozenset()


def test_unknown_status_has_no_transitions():
    assert not can_transition("archived", STATUS_ACTIVE)


def test_every_known_status_is_in_the_table():
    known = {
        STATUS_DRAFT,
        STATUS_PENDING_APPROVAL,
        STATUS_APPROVED,
        STATUS_REJECTED,
        STATUS_WITHDRAWN,
        STATUS_ACTIVE,
        STATUS_SUPERSEDED,
    }
    assert set(ALLOWED_TRANSITIONS) == known
    assert all(isinstance(targets, frozenset) for targets in ALLOWED_TRANSITIONS.values())
