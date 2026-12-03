"""Prometheus text exposition (ENG-063), hand-written so the API needs no prometheus_client.
Station-loop numbers come from status.json (written by the orchestrator every tick); DB numbers
from the Store. Unknown values are omitted rather than faked."""
from __future__ import annotations

import json
import logging
import math
import time

import sqlalchemy as sa

log = logging.getLogger("api.metrics")


def count_by(store, table, column) -> dict:
    with store.lock, store.engine.connect() as c:
        q = sa.select(column, sa.func.count()).select_from(table).group_by(column)
        return {k: n for k, n in c.execute(q)}


def _esc(v) -> str:
    return str(v).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class _Out:
    def __init__(self):
        self.lines: list[str] = []

    def metric(self, name: str, kind: str, help_: str, samples) -> None:
        """samples: a number, None (omitted) or a list of (labels dict, value)."""
        self.lines += [f"# HELP {name} {help_}", f"# TYPE {name} {kind}"]
        if samples is None:
            return
        if not isinstance(samples, list):
            samples = [({}, samples)]
        for labels, v in samples:
            if v is None:
                continue
            v = float(v)
            if math.isnan(v) or math.isinf(v):
                val = "NaN" if math.isnan(v) else ("+Inf" if v > 0 else "-Inf")
            else:
                val = str(int(v)) if v.is_integer() else repr(round(v, 6))
            lab = ",".join(f'{k}="{_esc(x)}"' for k, x in sorted(labels.items()))
            self.lines.append(f"{name}{{{lab}}} {val}" if lab else f"{name} {val}")

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def _num(d: dict, key: str):
    v = d.get(key)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


SIDES = {"segment": "script", "script": "script"}       # everything else (request, listener_request, call): listener
WINDOWS = (("1h", 1), ("24h", 24))


def moderation_stats(store, now=None) -> dict:
    """{checks: {(side, window, result): n}, flags: {(side, window, category): n},
    rate: {(side, window): flagged/total}} over the last 1 h and 24 h of moderation_events."""
    from datetime import datetime, timedelta

    from models.db import moderation_events as m
    try:
        from guardrails.moderation import FLAG_THRESHOLD
    except ImportError:
        FLAG_THRESHOLD = 0.5
    now = now or datetime.now()
    with store.lock, store.engine.connect() as c:
        rows = c.execute(sa.select(m.c.target_type, m.c.flagged, m.c.categories_json, m.c.created_at)
                         .where(m.c.created_at >= now - timedelta(hours=24))).all()
    checks: dict = {}
    flags: dict = {}
    for ttype, flagged, cats, at in rows:
        side = SIDES.get(str(ttype), "listener")
        for w, hours in WINDOWS:
            if at < now - timedelta(hours=hours):
                continue
            k = (side, w, "flagged" if flagged else "passed")
            checks[k] = checks.get(k, 0) + 1
            if flagged:
                try:
                    cd = json.loads(cats) if isinstance(cats, str) else (cats or {})
                except ValueError:
                    cd = {}
                hit = [str(cat) for cat, s in cd.items() if isinstance(s, (int, float)) and s >= FLAG_THRESHOLD] \
                    if isinstance(cd, dict) else []
                for cat in hit or ["other"]:
                    flags[(side, w, cat)] = flags.get((side, w, cat), 0) + 1
    rate = {}
    for side in {k[0] for k in checks}:
        for w, _ in WINDOWS:
            f, p = checks.get((side, w, "flagged"), 0), checks.get((side, w, "passed"), 0)
            if f + p:
                rate[(side, w)] = f / (f + p)
    return {"checks": checks, "flags": flags, "rate": rate}


def _takeover(ctx) -> dict | None:
    """settings takeover_state, or None when the station has none (no mirror flow / DB unavailable)."""
    try:
        from programs.onair import OnAirRepo
        st = OnAirRepo.from_store(ctx.store).get_setting("takeover_state")
    except Exception:
        return None
    return st if isinstance(st, dict) else None


def render(ctx) -> str:
    o = _Out()
    st, age = ctx.status()
    st = st or {}
    o.metric("airj_buffered_seconds", "gauge", "Seconds of finished audio queued in Liquidsoap.",
             _num(st, "buffered_s"))
    o.metric("airj_target_buffer_seconds", "gauge", "Configured target buffer.", _num(st, "target_buffer_s"))
    o.metric("airj_status_age_seconds", "gauge", "Age of status.json (orchestrator heartbeat).", age)
    o.metric("airj_liquidsoap_reachable", "gauge", "1 if the orchestrator reached Liquidsoap on its last tick.",
             None if "liquidsoap_reachable" not in st else int(bool(st["liquidsoap_reachable"])))
    o.metric("airj_now_playing_total", "counter", "Items reported on air by Liquidsoap, by rj_kind.",
             [({"rj_kind": k}, v) for k, v in sorted(ctx.hub.counts.items())] or None)
    to = _takeover(ctx)
    o.metric("airj_takeover_active", "gauge", "1 while the AI RJ has taken over from the human RJ (AIRJ-127).",
             None if to is None else int(to.get("state") in ("AI_TAKEOVER", "HANDBACK")))
    o.metric("airj_takeover_seconds", "gauge", "Seconds since the current AI takeover started.",
             None if not to or to.get("state") not in ("AI_TAKEOVER", "HANDBACK") or not to.get("started_at")
             else max(0.0, time.time() - float(to["started_at"])))
    o.metric("airj_safe_mode", "gauge", "1 when SAFE_MODE (music only) is on.", int(ctx.safe_mode()))
    o.metric("airj_mute_rj", "gauge", "1 when MUTE_RJ (no spoken RJ items) is on.", int(ctx.mute_rj()))
    o.metric("airj_errors_total", "counter", "Render/tick errors since orchestrator start.", _num(st, "errors"))
    o.metric("airj_aired_total", "counter", "Items aired since orchestrator start.", _num(st, "aired_total"))
    o.metric("airj_vanished_total", "counter", "Queued items that disappeared without airing.",
             _num(st, "vanished_total"))
    o.metric("airj_queue_lost_total", "counter", "Queued items dropped because Liquidsoap restarted (refilled).",
             _num(st, "lost_total"))
    o.metric("airj_template_fallbacks_total", "counter", "Scripts that fell back to the template writer.",
             _num(st, "template_fallbacks"))
    by_kind = st.get("rendered_by_kind") if isinstance(st.get("rendered_by_kind"), dict) else {}
    o.metric("airj_segments_rendered_total", "counter", "Segments rendered, by kind.",
             [({"kind": k}, v) for k, v in sorted(by_kind.items()) if isinstance(v, (int, float))])
    # Plan metric names (ENG-063/064), from orchestrator/call_stats.py via status.json: 15-min window.
    calls = st.get("call_stats") if isinstance(st.get("call_stats"), dict) else {}
    for kind in ("llm", "tts"):
        c = calls.get(kind) if isinstance(calls.get(kind), dict) else {}
        o.metric(f"{kind}_latency_p95", "gauge", f"{kind.upper()} call latency p95 over the last 15 min (seconds).",
                 _num(c, "p95_s"))
        o.metric(f"{kind}_error_rate", "gauge", f"Share of failed {kind.upper()} attempts over the last 15 min (0..1).",
                 _num(c, "error_rate"))
        o.metric(f"airj_{kind}_calls_total", "counter", f"{kind.upper()} calls since orchestrator start.",
                 _num(c, "calls_total"))
        o.metric(f"airj_{kind}_errors_total", "counter", f"Failed {kind.upper()} attempts since orchestrator start.",
                 _num(c, "errors_total"))
    try:
        from models.db import escalations, listener_requests, segments
        store = ctx.store
        o.metric("airj_requests", "gauge", "Listener requests by status.",
                 [({"status": k}, v) for k, v in sorted(count_by(store, listener_requests,
                                                                  listener_requests.c.status).items())])
        o.metric("airj_escalations_open", "gauge", "Open sensitive-message escalations.",
                 count_by(store, escalations, escalations.c.status).get("open", 0))
        o.metric("airj_listeners", "gauge", "Current listeners (latest Icecast sample, all mounts).",
                 store.listener_stats(hours=0.25, mount="all")["current"])
        o.metric("airj_segments", "gauge", "Segments by status.",
                 [({"status": k}, v) for k, v in sorted(count_by(store, segments, segments.c.status).items())])
        o.metric("airj_usage_cost_usd_24h", "gauge", "LLM/TTS spend over the last 24 h (USD).",
                 store.usage_summary(24)["total_cost_usd"])
        mod = moderation_stats(store)
        o.metric("airj_moderation_checks", "gauge", "Moderation verdicts in the window, by side (listener|script) and "
                 "result (flagged|passed).", [({"side": sd, "window": w, "result": r}, n)
                                              for (sd, w, r), n in sorted(mod["checks"].items())] or None)
        o.metric("airj_moderation_flags", "gauge", "Flagged moderation verdicts in the window, by side and category.",
                 [({"side": sd, "window": w, "category": c}, n)
                  for (sd, w, c), n in sorted(mod["flags"].items())] or None)
        o.metric("moderation_reject_rate", "gauge", "Share of moderation verdicts that were flagged (rejected) in the "
                 "window, by side; a sudden spike means a prompt/persona regression (ENG-051/064).",
                 [({"side": sd, "window": w}, v) for (sd, w), v in sorted(mod["rate"].items())] or None)
    except Exception as e:                       # a DB outage must not take the scrape down
        log.warning("metrics: store unavailable: %s", e)
        o.metric("airj_store_up", "gauge", "1 if the API could read the database.", 0)
    else:
        o.metric("airj_store_up", "gauge", "1 if the API could read the database.", 1)
    probe, page = ctx.read_json("probe.json")
    o.metric("airj_probe_last_ok", "gauge", "1 if the last synthetic stream probe passed.",
             None if not probe or "ok" not in probe else int(bool(probe["ok"])))
    o.metric("airj_probe_age_seconds", "gauge", "Age of probe.json.", page)
    return o.text()
