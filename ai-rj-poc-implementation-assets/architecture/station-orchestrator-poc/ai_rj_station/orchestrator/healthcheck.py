#!/usr/bin/env python3
"""Liveness/readiness check for the orchestrator container. Exits 0 (healthy) if status.json
exists and was updated recently; exits 1 otherwise. Used as a Kubernetes exec probe (see
k8s/05-orchestrator.yaml) since the orchestrator has no HTTP server of its own — status.json
is the same file the admin console and probe.py already read.

Usage: python3 healthcheck.py [--max-age SECONDS] [--path /data/status.json] [--require-liquidsoap]

Liveness vs readiness: liveness only asks "is the orchestrator loop still turning?" (fresh
status.json). Restarting the orchestrator cannot fix a Liquidsoap outage, so liveness must NOT
fail on that. Readiness adds --require-liquidsoap, which also fails while the orchestrator
reports it cannot reach Liquidsoap (the pod is alive but not doing useful work).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path


def check(path: Path, max_age_s: float, now: dt.datetime | None = None,
          require_liquidsoap: bool = False) -> tuple[bool, str]:
    if not path.exists():
        return False, f"{path} does not exist yet (orchestrator may still be starting)"
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        return False, f"{path} is not readable/valid JSON: {e}"
    updated = data.get("updated")
    if not updated:
        return False, "status.json has no 'updated' field"
    try:
        ts = dt.datetime.fromisoformat(updated)
    except ValueError as e:
        return False, f"bad 'updated' timestamp {updated!r}: {e}"
    now = now or dt.datetime.now()
    age = (now - ts).total_seconds()
    if age > max_age_s:
        return False, f"status.json is {age:.0f}s old (max {max_age_s:.0f}s) — orchestrator loop may be stuck"
    if require_liquidsoap and data.get("liquidsoap_reachable") is False:
        return False, "orchestrator is alive but cannot reach Liquidsoap"
    return True, f"status.json updated {age:.0f}s ago"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default="/data/status.json")
    ap.add_argument("--max-age", type=float, default=120.0,
                    help="Station.tick() writes status.json every poll (default a few seconds); "
                         "120s of staleness means the loop is genuinely stuck, not just idle.")
    ap.add_argument("--require-liquidsoap", action="store_true",
                    help="also fail while the orchestrator reports Liquidsoap as unreachable (use for readiness only)")
    args = ap.parse_args()
    ok, msg = check(Path(args.path), args.max_age, require_liquidsoap=args.require_liquidsoap)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
