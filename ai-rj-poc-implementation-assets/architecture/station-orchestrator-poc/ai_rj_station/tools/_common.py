"""Shared helpers for the evaluation / test harnesses in tools/ (path bootstrap, stats, CSV)."""
from __future__ import annotations

import csv
import math
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
POC_DIR = TOOLS_DIR.parent
ORCHESTRATOR_DIR = POC_DIR / "orchestrator"
DEMO_MUSIC_DIR = POC_DIR / "data" / "music"


def use_orchestrator() -> None:
    """Make flat orchestrator imports (`import rj_poc as rj`, `from station import Station`) work."""
    for p in (ORCHESTRATOR_DIR, POC_DIR):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))


def percentile(values, p: float) -> float:
    if not values:
        return float("nan")
    xs = sorted(values)
    k = (len(xs) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def write_csv(path: Path, rows: list[dict], fields: list[str] | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = fields or (list(rows[0].keys()) if rows else [])
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return path


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def mean(xs) -> float:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else float("nan")
