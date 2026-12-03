#!/usr/bin/env python3
"""Listener load test (ENG-106 Phase 5 exit, ENG-136): N concurrent HTTP listeners on a stream URL.

Pure asyncio (no aiohttp / k6 needed). Each simulated listener opens a TCP (or TLS) connection,
sends a GET like a player would, reads the response headers, then keeps reading audio for
`--duration` seconds. Listeners start evenly over `--ramp` seconds.

Per listener: connect time, time to first audio byte, bytes received, mean bytes/s, whether the
connection dropped early (EOF / error before the duration ended) and the HTTP status.
Summary: started / connected / failed / dropped, p50/p95 connect + TTFB, mean and min per-listener
bitrate (a 128 kbit/s mount should deliver ~16 000 B/s to everyone), aggregate egress.

  python tools/load_test.py http://localhost:8000/live.mp3 -n 200 --ramp 20 --duration 60
  python tools/load_test.py https://cdn.example/live.mp3 -n 5000 --ramp 300 --duration 600 --json out.json

Notes for 1k-5k listeners: run from several load machines (one client box tops out on NIC / CPU
long before Icecast does), raise the open-file limit (`ulimit -n 65535`), and test the CDN/edge
you will really use (ENG-091) - hammering the origin Icecast directly tests the wrong thing.
HLS endpoints need a playlist-polling client (k6 / vegeta); this tool covers Icecast-style streams.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import ssl
import sys
import time
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

from _common import mean, percentile


@dataclass
class ListenerResult:
    id: int
    status: int | None = None
    connect_s: float | None = None
    ttfb_s: float | None = None
    bytes: int = 0
    seconds: float = 0.0
    dropped: bool = False
    error: str | None = None

    @property
    def connected(self) -> bool:
        return self.status is not None and 200 <= self.status < 300

    @property
    def bytes_per_s(self) -> float:
        return self.bytes / self.seconds if self.seconds > 0 else 0.0


async def listen(i: int, url: str, duration: float, *, timeout: float = 10.0, chunk: int = 16384) -> ListenerResult:
    r = ListenerResult(i)
    u = urlsplit(url)
    port = u.port or (443 if u.scheme == "https" else 80)
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    t0 = time.perf_counter()
    writer = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(u.hostname, port, ssl=ssl.create_default_context() if u.scheme == "https" else None),
            timeout)
        r.connect_s = time.perf_counter() - t0
        writer.write((f"GET {path} HTTP/1.1\r\nHost: {u.netloc}\r\nUser-Agent: ai-rj-load-test/1.0\r\n"
                      f"Icy-MetaData: 0\r\nAccept: */*\r\nConnection: close\r\n\r\n").encode())
        await writer.drain()
        status_line = await asyncio.wait_for(reader.readline(), timeout)
        parts = status_line.decode(errors="replace").split()
        r.status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
        while True:                                          # headers
            line = await asyncio.wait_for(reader.readline(), timeout)
            if line in (b"\r\n", b"\n", b""):
                break
        if not r.connected:
            r.error = f"HTTP {r.status}"
            return r
        start = time.perf_counter()
        end = start + duration
        while (now := time.perf_counter()) < end:
            data = await asyncio.wait_for(reader.read(chunk), min(timeout, max(0.05, end - now + 1)))
            if not data:
                r.dropped = True
                r.error = "EOF before duration"
                break
            if r.ttfb_s is None:
                r.ttfb_s = time.perf_counter() - t0
            r.bytes += len(data)
        r.seconds = min(time.perf_counter(), end) - start
    except asyncio.TimeoutError:
        r.dropped = r.status is not None
        r.error = "timeout"
    except (OSError, ssl.SSLError, ValueError) as e:
        r.dropped = r.status is not None
        r.error = f"{type(e).__name__}: {e}"[:200]
    finally:
        if writer is not None:
            writer.close()
    return r


async def run(url: str, n: int, *, ramp_s: float = 10.0, duration_s: float = 30.0, timeout: float = 10.0,
              progress=None) -> list[ListenerResult]:
    async def delayed(i):
        await asyncio.sleep(ramp_s * i / max(1, n))
        res = await listen(i, url, duration_s, timeout=timeout)
        if progress:
            progress(res)
        return res
    return list(await asyncio.gather(*(delayed(i) for i in range(n))))


def summarize(results: list[ListenerResult], expected_bps: float | None = None) -> dict:
    ok = [r for r in results if r.connected]
    rates = [r.bytes_per_s for r in ok if r.seconds > 0]
    s = {
        "listeners": len(results), "connected": len(ok), "failed": len(results) - len(ok),
        "dropped": sum(r.dropped for r in results),
        "connect_p50_ms": round(percentile([r.connect_s * 1000 for r in ok if r.connect_s is not None], 50), 1),
        "connect_p95_ms": round(percentile([r.connect_s * 1000 for r in ok if r.connect_s is not None], 95), 1),
        "ttfb_p95_ms": round(percentile([r.ttfb_s * 1000 for r in ok if r.ttfb_s is not None], 95), 1),
        "mean_bytes_per_s": round(mean(rates), 1) if rates else 0.0,
        "min_bytes_per_s": round(min(rates), 1) if rates else 0.0,
        "aggregate_mbit_s": round(sum(rates) * 8 / 1e6, 3),
        "errors": sorted({r.error for r in results if r.error})[:10],
    }
    starved = [r for r in rates if expected_bps and r < 0.9 * expected_bps]
    s["starved"] = len(starved)
    s["pass"] = s["failed"] == 0 and s["dropped"] == 0 and not starved
    return s


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("-n", "--listeners", type=int, default=100)
    ap.add_argument("--ramp", type=float, default=10.0, help="seconds over which listeners start")
    ap.add_argument("--duration", type=float, default=30.0, help="seconds each listener stays connected")
    ap.add_argument("--timeout", type=float, default=10.0)
    ap.add_argument("--kbps", type=float, help="expected stream bitrate; listeners below 90%% count as starved")
    ap.add_argument("--json", metavar="PATH", help="write per-listener results + summary")
    a = ap.parse_args(argv)
    done = [0]

    def progress(_r):
        done[0] += 1
        if done[0] % max(1, a.listeners // 10) == 0:
            print(f"  {done[0]}/{a.listeners} listeners finished", file=sys.stderr)
    results = asyncio.run(run(a.url, a.listeners, ramp_s=a.ramp, duration_s=a.duration, timeout=a.timeout,
                              progress=progress))
    summary = summarize(results, a.kbps * 1000 / 8 if a.kbps else None)
    print(json.dumps(summary, indent=2))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"summary": summary, "listeners": [asdict(r) for r in results]}, fh, indent=1)
    return 0 if summary["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
