"""Version comparison service.

The approval response carries a diff summary against the version that is
currently active, so an approver sees exactly what changes if they approve.
"""

from __future__ import annotations

from typing import Any

from app.hash import compute_content_hash
from app.models import CommissionRuleVersion

DIFF_TEXT_TEMPLATE = (
    "{added} added / {removed} removed / {changed} changed / {unchanged} unchanged"
)


def _payload_index(version: CommissionRuleVersion | None) -> dict[str, dict[str, Any]]:
    if version is None:
        return {}
    return {line.rule_key: line.payload for line in version.lines}


def build_diff_summary(
    base: CommissionRuleVersion | None,
    candidate: CommissionRuleVersion,
) -> dict[str, Any]:
    base_lines = _payload_index(base)
    candidate_lines = _payload_index(candidate)

    added = [{"rule_key": key, "to": candidate_lines[key]} for key in sorted(candidate_lines) if key not in base_lines]
    removed = [{"rule_key": key, "from": base_lines[key]} for key in sorted(base_lines) if key not in candidate_lines]
    changed = [
        {"rule_key": key, "from": base_lines[key], "to": candidate_lines[key]}
        for key in sorted(candidate_lines)
        if key in base_lines and base_lines[key] != candidate_lines[key]
    ]
    unchanged = [
        key for key in sorted(candidate_lines)
        if key in base_lines and base_lines[key] == candidate_lines[key]
    ]

    summary = {
        "added": len(added),
        "removed": len(removed),
        "changed": len(changed),
        "unchanged": len(unchanged),
    }
    return {
        "base_version_id": str(base.id) if base is not None else None,
        "base_version_no": base.version_no if base is not None else None,
        "base_content_hash": base.content_hash if base is not None else None,
        "candidate_content_hash": compute_content_hash(candidate.lines),
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged_rule_keys": unchanged,
        "summary": summary,
        "text": DIFF_TEXT_TEMPLATE.format(**summary),
        "base_is_first_version": base is None,
    }
