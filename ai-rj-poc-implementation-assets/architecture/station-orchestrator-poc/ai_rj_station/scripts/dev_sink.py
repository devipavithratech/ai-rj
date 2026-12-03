#!/usr/bin/env python3
"""Local stand-in for the station's outbound integrations, for staged tests (ENG-063/064).
Stdlib only. It accepts and records:

  POST /api/<project>/envelope/   Sentry SDK envelopes (gzip or plain); answers like Sentry ingest
  POST /api/<project>/store/      legacy Sentry events
  POST /v2/enqueue                PagerDuty Events API v2 (answers 202 like PagerDuty)
  POST <anything else>            webhooks (Alertmanager webhook_configs, escalation hooks ...)
  GET  /records[?path=prefix]     everything received so far, as JSON (newest last)
  GET  /healthz                   ok

Every request is also appended to $SINK_LOG (default ./dev_sink.jsonl) and summarised on stdout.

  python scripts/dev_sink.py [--port 9095]
  # in the compose network (service name "sink"):
  docker run -d --name airj-sink --network ai-rj_default --network-alias sink \\
      -v "$PWD/scripts:/s:ro" python:3.12-slim python /s/dev_sink.py
  SENTRY_DSN=http://public@sink:9095/1                   (api, orchestrator)
  ALERT_ONCALL_WEBHOOK_URL=http://sink:9095/alert/oncall  ALERT_TEAM_WEBHOOK_URL=http://sink:9095/alert/team
  ALERT_PAGERDUTY_URL=http://sink:9095/v2/enqueue        ALERT_PAGERDUTY_ROUTING_KEY=<any 32 chars>
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import threading
import time
import uuid
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

RECORDS: list[dict] = []
LOCK = threading.Lock()


def decode_body(raw: bytes, encoding: str) -> bytes:
    enc = (encoding or "").lower()
    try:
        if enc == "gzip":
            return gzip.decompress(raw)
        if enc == "deflate":
            return zlib.decompress(raw)
        if enc == "br":
            return raw          # brotli is not in the stdlib; record as-is
    except (OSError, zlib.error):
        pass
    return raw


def parse_envelope(body: bytes) -> dict:
    """Sentry envelope: a JSON header line, then (item header line, payload line) pairs."""
    lines = body.split(b"\n")
    out = {"header": {}, "items": []}
    try:
        out["header"] = json.loads(lines[0] or b"{}")
    except ValueError:
        return {"raw": body[:2000].decode("utf-8", "replace")}
    i = 1
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        try:
            ih = json.loads(lines[i])
        except ValueError:
            break
        payload = lines[i + 1] if i + 1 < len(lines) else b""
        i += 2
        item = {"type": ih.get("type")}
        if ih.get("type") in ("event", "transaction"):
            try:
                ev = json.loads(payload)
                exc = ((ev.get("exception") or {}).get("values") or [{}])[-1]
                item.update(event_id=ev.get("event_id"), level=ev.get("level"), logger=ev.get("logger"),
                            tags=ev.get("tags"), environment=ev.get("environment"),
                            exception_type=exc.get("type"), exception_value=exc.get("value"),
                            message=(ev.get("logentry") or {}).get("formatted") or ev.get("message"))
            except ValueError:
                pass
        out["items"].append(item)
    return out


def summarise(rec: dict) -> str:
    b = rec.get("body")
    if rec["kind"] == "sentry":
        ev = [i for i in (b or {}).get("items", []) if i.get("type") == "event"]
        if ev:
            e = ev[0]
            return f"sentry event service={(e.get('tags') or {}).get('service')} {e.get('exception_type')}: {e.get('exception_value') or e.get('message')}"
        return f"sentry envelope items={[i.get('type') for i in (b or {}).get('items', [])]}"
    if rec["kind"] == "pagerduty" and isinstance(b, dict):
        return f"pagerduty {b.get('event_action')} {b.get('payload', {}).get('severity')} {b.get('payload', {}).get('summary')}"
    if isinstance(b, dict) and "alerts" in b:
        return f"webhook {b.get('receiver')} {b.get('status')} " + ", ".join(
            f"{a['labels'].get('alertname')}({a['labels'].get('severity')},{a.get('status')})" for a in b["alerts"])
    return f"{rec['method']} {rec['path']} {len(json.dumps(b)) if b is not None else 0} bytes"


class Handler(BaseHTTPRequestHandler):
    server_version = "airj-dev-sink/1"

    def log_message(self, fmt, *args):      # quiet default access log; we print our own summary
        pass

    def _send(self, code: int, obj) -> None:
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/healthz":
            return self._send(200, {"ok": True})
        if u.path == "/records":
            prefix = (parse_qs(u.query).get("path") or [""])[0]
            with LOCK:
                return self._send(200, [r for r in RECORDS if r["path"].startswith(prefix)])
        self._send(404, {"detail": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        body_bytes = decode_body(raw, self.headers.get("Content-Encoding", ""))
        path = urlparse(self.path).path
        if "/envelope" in path:
            kind, body = "sentry", parse_envelope(body_bytes)
        else:
            kind = "pagerduty" if path.startswith("/v2/enqueue") else ("sentry" if path.endswith("/store/") else "webhook")
            try:
                body = json.loads(body_bytes or b"null")
            except ValueError:
                body = body_bytes[:4000].decode("utf-8", "replace")
        rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "method": "POST", "path": path,
               "kind": kind, "client": self.client_address[0],
               "headers": {k: v for k, v in self.headers.items()
                           if k.lower() in ("user-agent", "content-type", "x-sentry-auth", "content-encoding")},
               "body": body}
        with LOCK:
            RECORDS.append(rec)
        print(f"{rec['t']} {rec['client']} {path} :: {summarise(rec)}", flush=True)
        try:
            with open(os.environ.get("SINK_LOG", "dev_sink.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            pass
        if kind == "pagerduty":
            return self._send(202, {"status": "success", "message": "Event processed",
                                    "dedup_key": (body or {}).get("dedup_key") if isinstance(body, dict) else None})
        if kind == "sentry":
            return self._send(200, {"id": uuid.uuid4().hex})
        self._send(200, {"ok": True})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("SINK_PORT", "9095")))
    ap.add_argument("--host", default="0.0.0.0")
    a = ap.parse_args()
    print(f"dev sink listening on {a.host}:{a.port}", flush=True)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
