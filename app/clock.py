"""Injectable UTC clock.

Production behaviour is always timezone-aware UTC. Tests and local demos can pin
the clock either with the TRK_NOW environment variable (ISO 8601 instant) or by
overriding the ``get_now`` FastAPI dependency, so time-based behaviour never has
to wait for a real wall clock.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

NOW_ENV = "TRK_NOW"


def parse_instant(raw: str) -> datetime:
    parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def as_utc(value: datetime | None) -> datetime:
    if value is None:
        return utcnow()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def utcnow() -> datetime:
    pinned = os.environ.get(NOW_ENV)
    if pinned:
        return parse_instant(pinned)
    return datetime.now(timezone.utc)


def get_now() -> datetime:
    """FastAPI dependency; override it in tests to freeze time."""
    return utcnow()
