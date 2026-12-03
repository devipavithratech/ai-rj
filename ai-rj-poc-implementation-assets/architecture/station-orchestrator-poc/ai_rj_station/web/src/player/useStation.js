import { useEffect, useState } from "react";
import { publicApi } from "../lib/api.js";
import { initSentry } from "../lib/sentry.js";

export const DEFAULT_STATION = { name: "AI-RJ Radio", streams: { mp3: "/live.mp3", hls: "/hls/live.m3u8" } };

/** GET /api/station once. On failure keep the defaults: the stream may still work without the API. */
export function useStation() {
  const [station, setStation] = useState(DEFAULT_STATION);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let alive = true;
    publicApi("/api/station")
      .then((s) => { initSentry(s, "player"); if (alive) setStation({ ...DEFAULT_STATION, ...s }); })
      .catch(() => {})
      .finally(() => { if (alive) setReady(true); });
    return () => { alive = false; };
  }, []);

  useEffect(() => { document.title = station.name; }, [station.name]);

  return { station, ready };
}
