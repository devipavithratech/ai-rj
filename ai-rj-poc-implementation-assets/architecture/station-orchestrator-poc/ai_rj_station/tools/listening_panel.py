#!/usr/bin/env python3
"""Weekly human listening panel (ENG-137) - score aggregation + markdown report.

Input: one or more CSVs in the format of tools/templates/listening_panel_template.csv
(one row per listener x segment). Scales: naturalness 1-5 (higher better), repetitiveness 1-5
(lower better), annoyance 1-5 (lower better), pronunciation 1-5 (higher better, optional).

Output: a markdown report with, per week, overall scores vs targets, breakdowns per segment type,
voice and language, the week-over-week trend, and the worst-rated segments with comments.
Targets default to the ENG-015 success metrics (naturalness >= 4.0) and can be overridden.

  python tools/listening_panel.py panel/*.csv --out reports/listening_panel.md
  python tools/listening_panel.py --template > panel/2026-W41.csv
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

from _common import TOOLS_DIR, mean, read_csv

METRICS = ("naturalness", "repetitiveness", "annoyance", "pronunciation")
HIGHER_IS_BETTER = {"naturalness": True, "repetitiveness": False, "annoyance": False, "pronunciation": True}
DEFAULT_TARGETS = {"naturalness": 4.0, "repetitiveness": 2.5, "annoyance": 2.0, "pronunciation": 4.0}
TEMPLATE = TOOLS_DIR / "templates" / "listening_panel_template.csv"


def load_rows(paths) -> tuple[list[dict], list[str]]:
    rows, problems = [], []
    for p in paths:
        for i, r in enumerate(read_csv(Path(p)), start=2):
            if "example row" in (r.get("comments") or ""):
                continue
            clean = {k: (v or "").strip() for k, v in r.items() if k}
            for m in METRICS:
                v = clean.get(m, "")
                if v == "":
                    clean[m] = None
                    continue
                try:
                    x = float(v)
                except ValueError:
                    x = None
                if x is None or not 1 <= x <= 5:
                    problems.append(f"{p}:{i}: {m}={v!r} is not 1-5")
                    clean[m] = None
                else:
                    clean[m] = x
            if not clean.get("week"):
                problems.append(f"{p}:{i}: missing week")
                continue
            rows.append(clean)
    return rows, problems


def aggregate(rows: list[dict], key: str | None = None) -> dict:
    """{group: {metric: mean, 'n': ratings, 'listeners': distinct listeners}} (group '' when key is None)."""
    groups = defaultdict(list)
    for r in rows:
        groups[r.get(key, "") if key else ""].append(r)
    out = {}
    for g, rs in groups.items():
        out[g] = {m: round(mean(r[m] for r in rs if r[m] is not None), 2)
                  if any(r[m] is not None for r in rs) else None for m in METRICS}
        out[g]["n"] = len(rs)
        out[g]["listeners"] = len({r.get("listener_id") for r in rs})
    return out


def meets(metric: str, value, targets: dict) -> bool | None:
    if value is None or metric not in targets:
        return None
    return value >= targets[metric] if HIGHER_IS_BETTER[metric] else value <= targets[metric]


def _table(agg: dict, label: str, targets: dict) -> list[str]:
    lines = [f"| {label} | n | listeners | " + " | ".join(METRICS) + " |",
             "|---|---|---|" + "---|" * len(METRICS)]
    for g in sorted(agg):
        a = agg[g]
        cells = []
        for m in METRICS:
            ok = meets(m, a[m], targets)
            cells.append("–" if a[m] is None else f"{a[m]:.2f}{'' if ok is None else (' ✓' if ok else ' ✗')}")
        lines.append(f"| {g or 'all'} | {a['n']} | {a['listeners']} | " + " | ".join(cells) + " |")
    return lines


def report(rows: list[dict], targets: dict | None = None, *, min_listeners: int = 10, worst: int = 5) -> str:
    targets = {**DEFAULT_TARGETS, **(targets or {})}
    weeks = sorted({r["week"] for r in rows})
    out = ["# Listening panel report (ENG-137)", "",
           "Targets: " + ", ".join(f"{m} {'≥' if HIGHER_IS_BETTER[m] else '≤'} {v}" for m, v in targets.items()),
           f"Panel size target: ≥ {min_listeners} listeners per week.", ""]
    if not rows:
        return "\n".join(out + ["_No ratings yet._", ""])
    trend = aggregate(rows, "week")
    out += ["## Trend", ""] + _table(trend, "week", targets) + [""]
    for w in reversed(weeks):
        wr = [r for r in rows if r["week"] == w]
        overall = aggregate(wr)[""]
        status = meets("naturalness", overall["naturalness"], targets)
        out += [f"## Week {w}", "",
                f"- Listeners: {overall['listeners']}" + ("" if overall["listeners"] >= min_listeners
                                                          else f" (**below panel target of {min_listeners}**)"),
                f"- Ratings: {overall['n']}",
                f"- Naturalness: {overall['naturalness']} → target {'MET' if status else 'NOT MET'}", ""]
        for key, label in (("segment_type", "Segment type"), ("voice", "Voice"), ("language", "Language")):
            if any(r.get(key) for r in wr):
                out += [f"### By {label.lower()}", ""] + _table(aggregate(wr, key), label, targets) + [""]
        seg = aggregate(wr, "segment_id")
        low = sorted((g for g in seg if seg[g]["naturalness"] is not None), key=lambda g: seg[g]["naturalness"])[:worst]
        if low:
            out += ["### Lowest-rated segments", "", "| segment | naturalness | comments |", "|---|---|---|"]
            for g in low:
                comments = "; ".join(sorted({r["comments"] for r in wr if r.get("segment_id") == g and r.get("comments")}))
                out.append(f"| {g} | {seg[g]['naturalness']:.2f} | {comments[:200].replace('|', '/')} |")
            out.append("")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", nargs="*")
    ap.add_argument("--out", type=Path, help="markdown report path (default: stdout)")
    ap.add_argument("--target-naturalness", type=float, default=DEFAULT_TARGETS["naturalness"])
    ap.add_argument("--min-listeners", type=int, default=10)
    ap.add_argument("--template", action="store_true", help="print the CSV template and exit")
    a = ap.parse_args(argv)
    if a.template:
        sys.stdout.write(TEMPLATE.read_text(encoding="utf-8"))
        return 0
    if not a.csv:
        ap.error("give at least one ratings CSV (or --template)")
    rows, problems = load_rows(a.csv)
    for p in problems:
        print(f"warning: {p}", file=sys.stderr)
    md = report(rows, {"naturalness": a.target_naturalness}, min_listeners=a.min_listeners)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(md, encoding="utf-8")
        print(f"report -> {a.out}")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
