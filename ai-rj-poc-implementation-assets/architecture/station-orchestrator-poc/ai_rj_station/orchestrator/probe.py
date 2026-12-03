#!/usr/bin/env python3
"""External listener probe: connect to the public stream like a listener, record N seconds,
and fail (exit 1) if there is silence or the stream is unreachable. Run it from a different
machine than the station and alert on the exit code (cron / uptime monitor).

  python probe.py http://localhost:8000/live.mp3 60 [--keep out.mp3]
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    url = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000/live.mp3"
    secs = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    keep = sys.argv[sys.argv.index("--keep") + 1] if "--keep" in sys.argv else None
    out = Path(keep) if keep else Path(tempfile.mkdtemp()) / "probe.mp3"
    r = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-t", str(secs), "-i", url,
                        "-c", "copy", str(out)], capture_output=True, text=True, timeout=secs + 30)
    if r.returncode != 0 or not out.exists():
        print("PROBE FAIL: cannot read stream:", r.stderr.strip()[-300:])
        sys.exit(1)
    s = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(out), "-af", "silencedetect=n=-50dB:d=1.0",
                        "-f", "null", "-"], capture_output=True, text=True)
    silences = re.findall(r"silence_duration: ([\d.]+)", s.stderr)
    dur = re.findall(r"time=(\d+):(\d+):([\d.]+)", s.stderr)
    got = 0.0
    if dur:
        h, m, sec = dur[-1]
        got = int(h) * 3600 + int(m) * 60 + float(sec)
    print(f"recorded {got:.1f}s of {secs}s | silences >=1s: {len(silences)} {silences}")
    if silences or got < secs * 0.9:
        print("PROBE FAIL")
        sys.exit(1)
    print("PROBE OK")


if __name__ == "__main__":
    main()
