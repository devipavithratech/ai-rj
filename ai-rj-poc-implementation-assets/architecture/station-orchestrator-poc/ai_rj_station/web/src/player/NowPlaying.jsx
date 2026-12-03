import { useEffect, useState } from "react";
import { API } from "../lib/api.js";
import { consoleView } from "./History.jsx";

/** Absolute URL for a path the API returned (album art), honouring ?api= / VITE_API_URL. */
const abs = (path) => new URL(API + path, window.location.href).href;

/** Seconds into the program (or clock hour) now, advanced locally from the last schedule fetch. */
function useElapsed(timeline) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!timeline) return undefined;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [timeline]);
  if (!timeline) return 0;
  const e = timeline.elapsed_s + Math.max(0, now - timeline.fetchedAt) / 1000;
  return timeline.wrap ? e % timeline.duration_s : Math.min(timeline.duration_s, e);
}

export default function NowPlaying({ station, current, onair, player, timeline }) {
  const { playing, toggle, message, setMessage, audioProps } = player;
  // The bar shows the program's time: empty at its start time (11:00), full at its end time (12:00);
  // between programs, the current clock hour. Live radio cannot seek, so it is display only.
  const elapsed = useElapsed(timeline);
  const duration = (timeline && timeline.duration_s) || 3600;
  // Same item as the admin On-air card when the orchestrator reports it; else the Liquidsoap now-playing.
  const view = consoleView(onair, null);
  const shown = view && onair.live ? { ...view.item, rj_talking: view.speaking, art: null }
    : view && onair.now && view.state !== "waiting" && view.state !== "preparing_talk"
    ? { ...onair.now, title: view.state === "song" ? view.item.title : onair.now.title,
      artist: view.state === "song" ? view.item.artist : onair.now.artist }
    : view ? { title: "Instrumental music", artist: station.name, rj_talking: false, art: null }
      : current;
  const isTalk = view ? view.speaking : !!(current && current.rj_talking);
  const title = shown ? shown.title || (isTalk ? "On-air break" : station.name) : null;
  const artist = shown ? shown.artist || (isTalk ? "Your AI host" : "") : null;
  const letter = title == null ? "♫" : title.trim().charAt(0).toUpperCase() || "♫";
  // Album art (ENG-092): /api/art/<track id> for library songs, a generated placeholder otherwise.
  const artUrl = shown && shown.art ? abs(shown.art) : null;
  const [artFailed, setArtFailed] = useState(null);
  const showArt = artUrl && artFailed !== artUrl;

  useEffect(() => {
    if (title == null || !("mediaSession" in navigator) || !window.MediaMetadata) return;
    const artwork = [];
    if (showArt) artwork.push({ src: artUrl, sizes: "300x300" }, { src: artUrl, sizes: "512x512" });
    artwork.push({ src: new URL("/icon.svg", window.location.href).href, sizes: "any", type: "image/svg+xml" });
    navigator.mediaSession.metadata = new window.MediaMetadata({
      title, artist: artist || "", album: station.name, artwork,
    });
  }, [title, artist, station.name, artUrl, showArt]);

  async function share() {
    const data = { title: station.name, text: "Listen to " + station.name + " live", url: location.origin + location.pathname };
    if (navigator.share) {
      try { await navigator.share(data); return; } catch (e) { if (e && e.name === "AbortError") return; }   // cancelled
    }
    try {
      await navigator.clipboard.writeText(data.url);
      setMessage("Link copied.");
    } catch {                                   // no clipboard access (http, old WebView): show the link
      setMessage("Copy this link: " + data.url);
    }
  }

  return (
    <section className="panel" aria-labelledby="np-h">
      <h2 id="np-h" className="hp">Now playing</h2>
      <div className="np">
        <div className="art" id="art" aria-hidden="true">
          {showArt ? <img src={artUrl} alt="" width="96" height="96" decoding="async" onError={() => setArtFailed(artUrl)} /> : letter}
        </div>
        <div className="grow">
          <div className="np-title" id="np-title">{title == null ? "Loading…" : title}</div>
          <div className="np-artist" id="np-artist">{artist || " "}</div>
          <div className={"talking" + (isTalk ? " on" : "")} id="talking" role="status">
            <span className="bars"><i /><i /><i /></span> RJ is talking (AI voice)
          </div>
        </div>
      </div>
      <div className="row controls">
        <button className="play primary" id="play" aria-label={playing ? "Pause" : "Play"} onClick={toggle}>
          {playing ? "❚❚" : "▶"}
        </button>
        <label className="grow" style={{ margin: 0 }}><span className="hp">Program time</span>
          <input type="range" id="prog-time" className="time-bar" min="0" max={duration} step="1"
            value={Math.round(elapsed)} readOnly tabIndex={-1} aria-label="Program time"
            aria-valuetext={`${Math.floor(elapsed / 60)} of ${Math.round(duration / 60)} minutes`} />
        </label>
        <button id="share" aria-label="Share this station" onClick={share}>Share</button>
      </div>
      <p id="player-msg" className="muted" role="status" style={{ margin: "8px 0 0" }}>{message}</p>
      <audio id="audio" {...audioProps} />
    </section>
  );
}
