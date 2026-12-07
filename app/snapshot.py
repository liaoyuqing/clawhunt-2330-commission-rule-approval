"""Canonical JSON snapshot of a rule version, used by audit rows and diffs."""

from __future__ import annotations

from typing import Any

from app.models import CommissionRuleVersion


def snapshot_version(version: CommissionRuleVersion) -> dict[str, Any]:
    return {
        "id": str(version.id),
        "version_no": version.version_no,
        "status": version.status,
        "effective_from": version.effective_from.isoformat(),
        "effective_to": version.effective_to.isoformat() if version.effective_to else None,
        "content_hash": version.content_hash,
        "change_note": version.change_note,
        "lines": [
            {"rule_key": line.rule_key, "payload": line.payload}
            for line in sorted(version.lines, key=lambda item: item.rule_key)
        ],
    }
