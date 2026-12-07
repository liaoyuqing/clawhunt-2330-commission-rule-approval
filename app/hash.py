"""Deterministic content hash of a rule version.

The hash is computed over the rule lines only (sorted by rule_key, canonical
JSON), so it locks the approved rule content independently of timestamps.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable

from app.models import CommissionRuleLine


def compute_content_hash(lines: Iterable[CommissionRuleLine]) -> str:
    canonical = [
        {"rule_key": line.rule_key, "payload": line.payload}
        for line in sorted(lines, key=lambda item: item.rule_key)
    ]
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
