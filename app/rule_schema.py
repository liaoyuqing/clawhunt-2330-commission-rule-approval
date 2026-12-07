"""JSON Schema validation for commission rule lines.

The schema is shipped inside the package and mirrored in docs/ for API
consumers. Validation failures are collected, not short-circuited, so a
request can report every offending line at once.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema

SCHEMA_PATH = Path(__file__).resolve().parent / "data" / "rule_line.schema.json"


@lru_cache(maxsize=1)
def rule_line_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def validate_rule_line(payload: dict[str, Any]) -> list[str]:
    """Return human readable validation errors for one rule line payload."""
    validator = jsonschema.Draft202012Validator(rule_line_schema())
    errors = sorted(validator.iter_errors(payload), key=lambda error: list(error.absolute_path))
    messages: list[str] = []
    for error in errors:
        location = "/".join(str(part) for part in error.absolute_path) or "<root>"
        messages.append(f"{location}: {error.message}")
    return messages
