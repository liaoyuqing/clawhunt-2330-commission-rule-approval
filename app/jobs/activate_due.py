"""CLI entry point for the daily 00:05 UTC activation job.

Usage:
    python -m app.jobs.activate_due                 # run with the current UTC clock
    python -m app.jobs.activate_due --now 2026-12-15T00:05:00Z

The --now switch exists so operators and tests can exercise a future date
without waiting for it; production runs use the real UTC clock.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime

from app.clock import parse_instant, utcnow
from app.db import SessionLocal
from app.services.activation import activate_due_versions


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Activate commission rule versions that are due")
    parser.add_argument("--now", default=None, help="ISO 8601 instant to use as the job clock")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    now = parse_instant(args.now) if args.now else utcnow()
    with SessionLocal() as session:
        report = activate_due_versions(session, now=now)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
