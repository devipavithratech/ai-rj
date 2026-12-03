import { useEffect, useState } from "react";
import { API, publicApi } from "../lib/api.js";

/** Now playing over SSE (/api/now-playing/stream). If the stream drops, poll every 10 s for a
    minute, then try SSE again. */
export function useNowPlaying(enabled) {
  const [current, setCurrent] = useState(null);
  const [history, setHistory] = useState([]);
  const [offline, setOffline] = useState(false);
  const [onair, setOnair] = useState(null);     // the admin On-air card's view (same program, RJ, state, item)

  useEffect(() => {
    if (!enabled) return undefined;
    let alive = true, es = null, pollTimer = null, retryTimer = null;

    const show = (np) => {
      if (!alive || !np) return;
      const cur = np.current;
      if (cur) setCurrent(cur);
      if ("onair" in np) setOnair(np.onair || null);
      if (np.history) setHistory(np.history.slice(0, 50));
      else if (cur) setHistory((prev) => [cur, ...prev.filter((h) => h.at !== cur.at || h.title !== cur.title)].slice(0, 50));
      setOffline(false);
    };
    const poll = () => publicApi("/api/now-playing").then(show, () => { if (alive) setOffline(true); });
    const startPolling = () => {
      if (pollTimer) return;
      poll();
      pollTimer = setInterval(poll, 10000);
      retryTimer = setTimeout(() => { clearInterval(pollTimer); pollTimer = null; connect(); }, 60000);
    };
    const connect = () => {
      if (!alive) return;
      if (!window.EventSource) { startPolling(); return; }
      es = new EventSource(API + "/api/now-playing/stream");
      es.addEventListener("now_playing", (e) => { try { show(JSON.parse(e.data)); } catch { /* ignore */ } });
      es.onerror = () => { es.close(); es = null; startPolling(); };
    };

    poll();
    connect();
    return () => {
      alive = false;
      if (es) es.close();
      clearInterval(pollTimer);
      clearTimeout(retryTimer);
    };
  }, [enabled]);

  return { current, history, offline, onair };
}
