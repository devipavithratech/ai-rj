#!/usr/bin/env python3
"""Run orchestrator/probe.py and push its result to a Prometheus Pushgateway (ENG-065).

probe.py itself is unchanged: this wrapper runs it, keeps its exit code, and pushes
  probe_success                      1 = PROBE OK, 0 = fail (unreachable or silence)
  probe_recorded_seconds             seconds of audio actually received
  probe_silences                     number of >= 1 s silences found
  probe_duration_seconds             wall time of the probe run
  probe_last_run_timestamp_seconds   unix time of this run (alert when it goes stale)
and, measured on the same recording (ENG-063/064 plan metrics; omitted when nothing was recorded):
  silence_seconds_on_stream          longest silence (< -50 dBFS, >= 0.5 s) in the recording
  loudness_lufs_momentary            median EBU R128 momentary (400 ms) loudness of the recording
  loudness_lufs_integrated           EBU R128 integrated loudness of the recording
  loudness_lufs_shortterm_min/_max   lowest / highest 3 s short-term loudness (silence < -70 ignored)
  stream_bitrate_out                 received bitrate in kbit/s (file size / recorded seconds)
under job="listener_probe", instance=$PROBE_INSTANCE. A failed push is logged, never fatal.

  python probe_push.py URL [SECONDS] [--every 300] [--pushgateway http://pushgateway:9091]
Env: PROBE_SCRIPT (default /app/probe.py), PUSHGATEWAY_URL, PROBE_INSTANCE (default hostname).
Run it from a different host/network than the station for a true outside-in check.
"""
from __future__ import annotations

import argparse
import os
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path


def analyse(path: Path) -> dict:
    """Silence, loudness and bitrate of a recorded probe file (empty dict when unreadable)."""
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af",
                            "ebur128=framelog=info,silencedetect=n=-50dB:d=0.5", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return parse_analysis(r.stderr, path.stat().st_size if path.exists() else 0)


def parse_analysis(err: str, size_bytes: int = 0) -> dict:
    momentary = [float(x) for x in re.findall(r"\bM:\s*(-?[\d.]+)", err)]
    short = [float(x) for x in re.findall(r"\bS:\s*(-?[\d.]+)", err)]
    integ = re.findall(r"I:\s+(-?[\d.]+) LUFS", err)
    silences = [float(x) for x in re.findall(r"silence_duration: ([\d.]+)", err)]
    # a silence still open at the end of the recording has a start but no end
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    dur = re.findall(r"time=(\d+):(\d+):([\d.]+)", err)
    secs = len(momentary) / 10.0
    if dur:
        h, m, sec = dur[-1]
        secs = max(secs, int(h) * 3600 + int(m) * 60 + float(sec))
    if len(starts) > len(silences) and secs:
        silences.append(max(0.0, secs - starts[-1]))
    if not momentary:
        return {}
    out = {"silence_seconds_on_stream": round(max(silences, default=0.0), 2)}
    m = [v for v in momentary[4:] if v > -70]          # skip the first 400 ms window fill and digital silence
    if m:
        out["loudness_lufs_momentary"] = round(statistics.median(m), 1)
    s = [v for v in short[30:] if v > -70]             # short-term needs 3 s of audio
    if s:
        out["loudness_lufs_shortterm_min"], out["loudness_lufs_shortterm_max"] = round(min(s), 1), round(max(s), 1)
    if integ and float(integ[-1]) > -70:
        out["loudness_lufs_integrated"] = float(integ[-1])
    if size_bytes and secs > 0:
        out["stream_bitrate_out"] = round(size_bytes * 8 / secs / 1000, 1)
    return out


def run_probe(script: str, url: str, secs: int) -> dict:
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        keep = Path(tmp) / "probe.mka"    # Matroska audio takes MP3 and AAC as-is (-c copy)
        try:
            r = subprocess.run([sys.executable, script, url, str(secs), "--keep", str(keep)], capture_output=True,
                               text=True, timeout=secs + 90)
            out, code = r.stdout + r.stderr, r.returncode
        except subprocess.TimeoutExpired:
            out, code = "PROBE FAIL: timeout", 1
        extra = analyse(keep) if keep.exists() and keep.stat().st_size else {}
    rec = re.search(r"recorded ([\d.]+)s", out)
    sil = re.search(r"silences >=1s: (\d+)", out)
    return {
        "probe_success": 1 if code == 0 else 0,
        "probe_recorded_seconds": float(rec.group(1)) if rec else 0.0,
        "probe_silences": int(sil.group(1)) if sil else 0,
        "probe_duration_seconds": round(time.time() - t0, 3),
        "probe_last_run_timestamp_seconds": int(time.time()),
        **extra,
        "_code": code,
        "_output": out.strip() + ("\n" + " ".join(f"{k}={v}" for k, v in extra.items()) if extra else ""),
    }


def push(gateway: str, instance: str, metrics: dict) -> None:
    lines = []
    for name, value in metrics.items():
        if not name.startswith("_"):
            lines.append(f"# TYPE {name} gauge\n{name} {value}")
    body = ("\n".join(lines) + "\n").encode()
    url = f"{gateway.rstrip('/')}/metrics/job/listener_probe/instance/{instance}"
    req = urllib.request.Request(url, data=body, method="PUT",
                                 headers={"Content-Type": "text/plain; version=0.0.4"})
    try:
        urllib.request.urlopen(req, timeout=5).read()
    except Exception as e:  # noqa: BLE001 - alerting must not break the probe
        print(f"pushgateway push failed ({url}): {e}", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("seconds", nargs="?", type=int, default=30)
    ap.add_argument("--every", type=int, default=0, help="loop every N seconds (0 = run once)")
    ap.add_argument("--pushgateway", default=os.environ.get("PUSHGATEWAY_URL", ""))
    ap.add_argument("--script", default=os.environ.get("PROBE_SCRIPT", "/app/probe.py"))
    args = ap.parse_args()
    instance = os.environ.get("PROBE_INSTANCE") or socket.gethostname()
    while True:
        m = run_probe(args.script, args.url, args.seconds)
        print(m["_output"], flush=True)
        if args.pushgateway:
            push(args.pushgateway, instance, m)
        if not args.every:
            return m["_code"]
        time.sleep(max(1, args.every - int(m["probe_duration_seconds"])))


if __name__ == "__main__":
    sys.exit(main())
