/* On air now: the same view as the admin On-air card (GET /api/admin/onair/state), sent to listeners as
   `onair` with every now-playing update: the program on air with its time slot, its RJ, and - in mirror
   flow - the card's "Live stream" row (the live station's song, or its RJ talking); otherwise whether a
   song, the AI RJ or the instrumental music break is on air, and the item playing. When the orchestrator is
   not reporting (no `onair`, or stale), it falls back to the scheduled program + the now-playing history. */
import { clockTime } from "../lib/format.js";
import { cleanTitle, current } from "./timeline.js";

/** "15:00" -> "03:00 PM" */
function ampm(hhmm) {
  if (!hhmm) return "";
  const [h, m] = hhmm.split(":").map(Number);
  return `${String(h % 12 || 12).padStart(2, "0")}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
}

/** Listener wording for the admin card's state badge. */
const STATE = {
  song: { label: "Song playing", cls: "ok" },
  talking: { label: "RJ speaking · AI voice", cls: "speaking" },
  preparing_talk: { label: "Music break", cls: "" },
  waiting: { label: "Music break", cls: "" },
  relaying: { label: "Live", cls: "ok" },
  live_song: { label: "Live · song", cls: "ok" },
  live_rj: { label: "Live · RJ talking", cls: "speaking" },
};

/** The admin card's view -> {state, program, rj, speaking, item: {title, artist, at}}; null to fall back. */
export function consoleView(onair, items) {
  if (!onair || onair.stale || !onair.state || onair.state === "unknown") return null;
  const prog = onair.program || null;
  const host = (prog && prog.host) || "";
  const live = onair.live;
  if (live) {
    // mirror flow: show the admin card's "Live stream" row (what the live station is playing)
    const title = cleanTitle(live.title).replace(/\s*\(\d+\)$/, "");   // "Poo-Malai (1).mp3" -> "Poo-Malai"
    const item = live.rj_talking
      ? { title: title || `${host || "The RJ"} is talking`, artist: title ? "RJ talking" : "" }
      : { title: title || "Live song", artist: cleanTitle(live.artist) };
    return { state: live.rj_talking ? "live_rj" : "live_song", program: prog, rj: host,
      speaking: !!live.rj_talking, chip: "Speaking", item };
  }
  const speaking = onair.state === "talking";
  const now = onair.now;
  let item = null;
  if (speaking) {
    item = { title: `${(now && now.artist) || "Your AI RJ"} is talking`, artist: "AI voice" };
  } else if (onair.state === "song" && now && now.title) {
    item = { title: cleanTitle(now.title) || now.title, artist: cleanTitle(now.artist) };
  } else {
    item = { title: "Instrumental music", artist: "The next song is coming up" };
  }
  // when that item started: the newest history entry with the same title (the admin card has no time)
  const latest = (items || [])[0];
  if (now && latest && latest.title === now.title) item.at = latest.at;
  return { state: onair.state, program: prog, rj: host, speaking, chip: "Speaking · AI voice", item };
}

export default function History({ items, program, onair }) {
  const view = consoleView(onair, items);
  let prog, rj, speaking, chipText, item, state;
  if (view) {
    ({ program: prog, rj, speaking, item, state, chip: chipText } = view);
  } else {                                     // fallback: schedule + history (orchestrator not reporting)
    const now = current(items);
    prog = program;
    speaking = now.speaking;
    rj = now.speaking ? now.rj : (program && program.host) || "";
    chipText = now.ai ? "Speaking · AI voice" : "Speaking";
    item = now.song;
  }
  const badge = view ? STATE[state] : null;

  return (
    <dl className="onair" aria-live="polite" id="onair">
      {badge ? (
        <div className="onair-row onair-state">
          <dt>Status</dt>
          <dd><span className={"chip " + badge.cls}>{badge.label}</span></dd>
          <time />
        </div>
      ) : null}
      <div className="onair-row">
        <dt>Program</dt>
        <dd><span className="onair-value">{prog ? prog.name : ""}</span></dd>
        <time>{prog && prog.start ? `${ampm(prog.start)} - ${ampm(prog.end)}` : ""}</time>
      </div>
      <div className="onair-row">
        <dt>RJ</dt>
        <dd>
          <span className="onair-value">{rj}</span>
          {speaking ? <span className="chip speaking">{chipText}</span> : null}
        </dd>
        <time />
      </div>
      <div className="onair-row">
        <dt>Now playing</dt>
        <dd>
          <span className="onair-value">{item ? item.title : ""}
            {item && item.artist ? <small className="h-sub">{item.artist}</small> : null}</span>
        </dd>
        <time>{item && item.at ? clockTime(item.at) : ""}</time>
      </div>
    </dl>
  );
}
