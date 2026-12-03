import { useEffect, useRef } from "react";
import { API } from "../lib/api.js";

const HEARTBEAT_MS = 60000;
const SKIP_WINDOW_MS = 20000;      // stopping within 20 s of a new item counts as a skip / drop-off

/** Anonymous listening-session beacons (ENG-074) -> POST /api/listen/events via navigator.sendBeacon:
    start when playback starts, heartbeat every minute, skip (stopped soon after an item change), stop.
    The session id is random per play session and never stored in the browser; no name, IP or user data
    is sent. Off when the station disables it or the browser sends Do-Not-Track / Global Privacy Control. */
export function useListenBeacons(station, playing, current) {
  const sid = useRef(null);
  const itemAt = useRef(0);
  const enabled = !(station.analytics && station.analytics.listen_events === false) &&
    navigator.doNotTrack !== "1" && !navigator.globalPrivacyControl;

  const send = (event) => {
    if (!enabled || !sid.current) return;
    const body = JSON.stringify({ session_id: sid.current, event, client_type: clientType() });
    try {
      if (navigator.sendBeacon && navigator.sendBeacon(API + "/api/listen/events", new Blob([body], { type: "text/plain" }))) return;
    } catch { /* fall through */ }
    fetch(API + "/api/listen/events", { method: "POST", body, keepalive: true, headers: { "Content-Type": "text/plain" } }).catch(() => {});
  };
  const sendRef = useRef(send);
  sendRef.current = send;

  // New item on air: remember when, for the skip / drop-off rule.
  const key = current ? `${current.at || ""}|${current.title || ""}` : "";
  useEffect(() => { if (key) itemAt.current = Date.now(); }, [key]);

  useEffect(() => {
    if (!playing) return undefined;
    sid.current = newId();
    sendRef.current("start");
    const hb = setInterval(() => sendRef.current("heartbeat"), HEARTBEAT_MS);
    const end = () => {
      if (!sid.current) return;
      if (itemAt.current && Date.now() - itemAt.current < SKIP_WINDOW_MS) sendRef.current("skip");
      sendRef.current("stop");
      sid.current = null;
    };
    window.addEventListener("pagehide", end);
    return () => { clearInterval(hb); window.removeEventListener("pagehide", end); end(); };
  }, [playing]);
}

function newId() {
  const a = new Uint8Array(12);
  crypto.getRandomValues(a);
  return "w" + [...a].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function clientType() {
  if (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) return "pwa";
  return /Mobi|Android|iPhone|iPad/i.test(navigator.userAgent) ? "mobile_web" : "web";
}
