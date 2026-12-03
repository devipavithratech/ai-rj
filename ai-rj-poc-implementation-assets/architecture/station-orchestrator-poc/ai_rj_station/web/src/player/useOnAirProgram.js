import { useEffect, useState } from "react";
import { publicApi } from "../lib/api.js";

const MIN_WAIT_MS = 5000;              // never refetch faster than this
const MAX_WAIT_MS = 15 * 60 * 1000;    // safety refresh (an admin may edit the schedule meanwhile)

/** Seconds since midnight from the API's station time ("2026-11-30T14:23:45"), or null. */
function secondsOfDay(iso) {
  const m = /T(\d{2}):(\d{2}):(\d{2})/.exec(iso || "");
  return m ? +m[1] * 3600 + +m[2] * 60 + +m[3] : null;
}
const hhmm = (s) => { const [h, m] = String(s).split(":").map(Number); return h * 3600 + m * 60; };

/** {elapsed_s, duration_s} of a program window ("11:00"-"12:00", overnight allowed) at station time `nowS`
    - used when the API predates elapsed_s / duration_s. */
function windowPosition(prog, nowS) {
  const start = hhmm(prog.start), end = hhmm(prog.end), day = 86400;
  const duration = ((end - start + day) % day) || day;
  return { elapsed_s: Math.min(duration, (nowS - start + day) % day), duration_s: duration };
}

/** { program, timeline }:
    - program: the scheduled program on air now ({id, name, host, start, end}), or null between programs.
    - timeline: what the player's bar shows - {elapsed_s, duration_s, fetchedAt, wrap}: the program's
      position (empty at its start time, full at its end time), or between programs the current clock
      hour in station time (wrap: true, it restarts every hour). null until the first fetch.
    Fetches /api/schedule?view=now (just the current program, not the whole week) once, then again
    only when the program changes (the API says when: next_change_s), at most every 15 minutes, and
    when the tab becomes visible again. */
export function useOnAirProgram(enabled) {
  const [state, setState] = useState({ program: null, timeline: null });
  useEffect(() => {
    if (!enabled) return undefined;
    let alive = true, timer = null;
    const schedule = (ms) => {
      clearTimeout(timer);
      timer = setTimeout(load, Math.min(MAX_WAIT_MS, Math.max(MIN_WAIT_MS, ms)));
    };
    function load() {
      publicApi("/api/schedule?view=now").then((s) => {
        if (!alive) return;
        const now = (s && s.now) || null;
        const fetchedAt = Date.now();
        const nowS = secondsOfDay(s && s.updated);
        let timeline = null;
        if (now && now.duration_s) {
          timeline = { elapsed_s: now.elapsed_s, duration_s: now.duration_s, fetchedAt, wrap: false };
        } else if (now && now.start && now.end && nowS != null) {
          timeline = { ...windowPosition(now, nowS), fetchedAt, wrap: false };
        } else if (nowS != null) {
          timeline = { elapsed_s: nowS % 3600, duration_s: 3600, fetchedAt, wrap: true };
        }
        setState({ program: now, timeline });
        schedule(s && s.next_change_s != null ? s.next_change_s * 1000 + 2000 : MAX_WAIT_MS);
      }, () => { if (alive) schedule(60000); });          // API down (e.g. restarting): retry in a minute
    }
    const onVisible = () => { if (document.visibilityState === "visible") load(); };
    load();
    document.addEventListener("visibilitychange", onVisible);
    return () => { alive = false; clearTimeout(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, [enabled]);
  return state;
}
