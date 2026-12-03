/* On-air panel helpers: clean up the raw now-playing history (newest first) for listeners. Raw items
   include noise the listener should not see: empty titles, station fillers and jingles, and feed titles
   like "Megam Karukkuthu.mp3 Megam Karukkuthu.mp3". Pure functions so they can be checked in Node. */

const AI_RJ_KINDS = new Set(["link", "break", "back_announce", "weather_time", "news", "trivia", "dedication",
  "station_id", "promo", "disclosure", "urgent", "show", "show_block", "program_talk", "program_intro",
  "program_link", "program_outro"]);
const HIDDEN_KINDS = new Set(["emergency", "jingle", "filler", "live", "bed"]);
const RJ_NAME = /^\s*rj\b/i;
const EXT = /\.(mp3|m4a|aac|wav|flac|ogg|opus)\b/gi;

/** "Megam Karukkuthu.mp3 Megam Karukkuthu.mp3" -> "Megam Karukkuthu"; trims stray separators. */
export function cleanTitle(raw) {
  let t = String(raw || "").replace(EXT, " ").replace(/[_]+/g, " ").replace(/\s+/g, " ").trim();
  const words = t.split(" ");
  if (words.length % 2 === 0) {
    const half = words.length / 2;
    if (words.slice(0, half).join(" ").toLowerCase() === words.slice(half).join(" ").toLowerCase()) {
      t = words.slice(0, half).join(" ");
    }
  }
  return t.replace(/^[\s:\-|·]+|[\s:\-|·]+$/g, "");
}

/** One history item -> {type: "song"|"rj", ...} or null when the listener should not see it. */
export function classify(h) {
  if (!h) return null;
  const kind = h.rj_kind || "";
  if (HIDDEN_KINDS.has(kind)) return null;
  const title = cleanTitle(h.title);
  const artist = cleanTitle(h.artist);
  if (AI_RJ_KINDS.has(kind) || (h.rj_talking && kind !== "safe" && kind !== "client" && kind !== "plain")) {
    // AI host: the artist field carries the RJ name ("RJ Nila"); a link is voiced over the song it names
    const next = kind === "link" && title ? { title, artist } : null;
    const name = kind === "link" ? "" : (RJ_NAME.test(artist) ? artist : artist || "");
    return { type: "rj", name, ai: true, at: h.at, next, src: "ai" };
  }
  if (!title) return null;
  if (RJ_NAME.test(title) && !artist) {
    return { type: "rj", name: title, ai: false, at: h.at, next: null, src: "feed" };   // the relayed station's RJ
  }
  if (/^station filler\b/i.test(title)) return null;
  return { type: "song", title, artist, at: h.at, src: kind === "safe" ? "safe" : "feed" };
}

/** What is on air now, from the newest visible history item: {song, speaking, rj, ai}.
    `song` is the current song ({title, artist, at}) or null when no song title is known (an RJ segment, or
    a relayed feed that names its RJ instead of the song). `speaking` only for the station's own AI RJ
    segments, the one case where we know an RJ is talking. */
export function current(history) {
  const latest = (history || []).map(classify).find(Boolean) || null;
  if (!latest) return { song: null, speaking: false };
  if (latest.type === "song") return { song: latest, speaking: false };
  return { song: null, speaking: !!latest.ai, rj: latest.ai ? latest.name || "AI RJ" : "", ai: !!latest.ai };
}
