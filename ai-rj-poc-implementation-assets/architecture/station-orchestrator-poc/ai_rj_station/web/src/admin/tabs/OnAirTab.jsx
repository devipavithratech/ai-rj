/* On air console (select flow): the AI RJ talks first (program script), then the songs picked here play
   in order; an instrumental bed loops while nothing is picked; when the queue runs out after a song the
   AI RJ talks again. Admins can always control it; an RJ account only during a program assigned to them.
   Backed by /api/admin/onair/* (onair.control). */
import { useEffect, useMemo, useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";

const PHASE_LABEL = { intro: "Intro", first_song: "First song", link: "Link", songs: "Songs" };
const STATE_LABEL = {
  talking: "AI RJ is speaking", preparing_talk: "AI RJ talk is being prepared (bed playing)", song: "Song playing",
  waiting: "Waiting for a song (bed playing)", relaying: "Live stream on air (our queue paused)",
  handback: "RJ is back: handing back after this item",
  unknown: "Starting...",
};
const clock = (epoch) => (epoch ? new Date(epoch * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "");
const fmtDur = (s) => (s ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}` : "");

export default function OnAirTab({ active }) {
  const { api, flash, can } = useAdmin();
  const act = useAct();
  const [st, setSt] = useState(null);
  const [lib, setLib] = useState(null);
  const [folder, setFolder] = useState("");
  const [q, setQ] = useState("");

  const loadState = async () => setSt(await api("/api/admin/onair/state"));
  const loadLib = async () => setLib(await api("/api/admin/onair/songs"));
  useTabLoader(active, loadState, 3000);
  useTabLoader(active, loadLib);

  const control = st && st.can_control;
  const progFolder = (st && st.program && st.program.music_folder) || "";
  const progId = st && st.program ? st.program.id : null;
  useEffect(() => { setFolder(progFolder); }, [progId, progFolder]);   // a new program: show its folder
  const queued = new Set(((st && st.queue) || []).map((x) => x.track_id));

  const songs = useMemo(() => {
    const all = (lib && lib.songs) || [];
    const needle = q.trim().toLowerCase();
    return all.filter((s) => (!folder || s.folder === folder)
      && (!needle || s.title.toLowerCase().includes(needle) || (s.artist || "").toLowerCase().includes(needle)));
  }, [lib, folder, q]);
  const grouped = useMemo(() => {
    const g = new Map();
    for (const s of songs) { if (!g.has(s.folder)) g.set(s.folder, []); g.get(s.folder).push(s); }
    return [...g.entries()];
  }, [songs]);

  const add = (s, nextUp) => act(async () => {
    await api("/api/admin/onair/queue", { method: "POST", json: { track_id: s.id, next_up: nextUp } });
    await loadState();
  }, nextUp ? `"${s.title}" plays next` : `"${s.title}" added to the queue`);
  const remove = (item) => act(async () => {
    await api(`/api/admin/onair/queue/${item.id}`, { method: "DELETE" });
    await loadState();
  }, "Removed from the queue");
  const move = (item, direction) => act(async () => {
    await api(`/api/admin/onair/queue/${item.id}/move`, { method: "POST", json: { direction } });
    await loadState();
  });
  const talk = act(async () => {
    const r = await api("/api/admin/onair/talk", { method: "POST" });
    flash(r.note || "The AI RJ will talk next.");
    await loadState();
  });
  const skip = act(async () => {
    if (!confirm("Skip what is on air now?")) return false;
    await api("/api/admin/onair/skip", { method: "POST" });
    await loadState();
  }, "Skipped");
  const takeoverAct = (action, msg, ask) => act(async () => {
    if (ask && !confirm(ask)) return false;
    await api("/api/admin/onair/takeover", { method: "POST", json: { action } });
    await loadState();
  }, msg);
  const setSource = (source) => act(async () => {
    await api("/api/admin/onair/source", { method: "POST", json: { source } });
    await loadState();
  }, source === "live" ? "Listeners now see the live stream" : "Listeners now see our on-air item");
  const scan = act(async () => {
    const r = await api("/api/admin/onair/scan", { method: "POST" });
    await loadLib();
    flash(`Folder scanned: ${r.found} songs (${r.added} new, ${r.deactivated} gone).`);
  });

  const state = (st && st.state) || "unknown";
  const src = (st && st.listener_source) || "live";
  return (
    <>
      <div className="panel onair-console">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h2 style={{ margin: 0 }}>On air</h2>
          {st && st.flow !== "select" ? <span className="chip warn">MUSIC_SOURCE is {st.flow}, not select</span> : null}
        </div>
        {st ? (
          <div className="onair-status">
            <div className={"onair-badge " + (st.rj_talking ? "talking" : state)}>
              {st.rj_talking ? "● AI RJ speaking" : STATE_LABEL[state] || state}
            </div>
            {st.flow === "mirror" && st.takeover && st.takeover.active ? (
              <div className="takeover-banner" role="alert">
                <div>
                  <b>AI RJ has taken over{st.takeover.program ? ` ${st.takeover.program}` : ""}</b>
                  <small className="h-sub">
                    {st.takeover.reason_text || (st.takeover.manual === "onair" ? "switched to On air by hand" : "")}
                    {st.takeover.since ? ` · since ${clock(st.takeover.since)}` : ""}
                    {st.takeover.until ? ` · until ${clock(st.takeover.until)} (program end)` : ""}
                    {st.takeover.keep_ai ? " · kept until the end" : ""}
                  </small>
                </div>
                <div className="row">
                  <button className="primary" onClick={takeoverAct("handback", "Handed back to the RJ")} disabled={!control}>Hand back now</button>
                  {!st.takeover.keep_ai ? (
                    <button onClick={takeoverAct("keep", "The AI RJ stays until the program ends")} disabled={!control}>Keep AI until end</button>
                  ) : null}
                </div>
              </div>
            ) : null}
            {st.flow === "mirror" && st.takeover && !st.takeover.active ? (
              <div className="row takeover-idle">
                {st.takeover.suspect ? <span className="chip warn">RJ may be missing: checking ({st.takeover.reason || ""})</span> : null}
                {st.takeover.manual ? <span className="chip">Automatic takeover paused until this program ends (manual switch)</span> : null}
                <button className="danger" disabled={!control}
                  onClick={takeoverAct("emergency", "The AI RJ is taking over",
                    "Emergency: hand over to the AI RJ now? It stays on until you press Hand back now or the program ends.")}>
                  Emergency: hand over to AI</button>
              </div>
            ) : null}
            {st.flow === "mirror" ? (
              <div className="row source-switch" role="group" aria-label="What listeners see as now playing">
                <span className="muted">Listeners &amp; RJ see:</span>
                <button className={src === "live" ? "primary" : ""} aria-pressed={src === "live"}
                  onClick={setSource("live")} disabled={!control || src === "live"}>Live stream</button>
                <button className={src === "onair" ? "primary" : ""} aria-pressed={src === "onair"}
                  onClick={setSource("onair")} disabled={!control || src === "onair"}>On air</button>
                <small className="muted">{src === "live" ? "The live RJ's stream. Switch to On air when the RJ is not available."
                  : "Our station's own item (AI RJ and our songs)."}</small>
              </div>
            ) : null}
            <dl className="onair">
              <div className="onair-row"><dt>Program</dt>
                <dd><span className="onair-value">{st.program ? st.program.name : "No program scheduled"}</span></dd>
                <time>{st.program && st.program.host ? st.program.host : ""}</time></div>
              <div className="onair-row"><dt>Music</dt>
                <dd><span className="onair-value">{progFolder ? `Random from "${progFolder}"`
                  : st.flow === "mirror" ? "Default song pool" : "Only songs picked here"}</span>
                  {progFolder && st.talk_every ? <small className="h-sub">AI RJ talks every {st.talk_every} songs
                    ({st.songs_since_talk || 0} since the last talk)</small> : null}</dd>
                <time>{st.program && st.program.start ? `${st.program.start}-${st.program.end}` : ""}</time></div>
              {st.flow === "mirror" ? (
                <div className={"onair-row" + (src === "live" ? " shown" : "")}><dt>Live stream</dt>
                  <dd>
                    <span className="onair-value">{st.signal && st.signal.title ? st.signal.title : (st.live_rj_talking ? "RJ on air" : "-")}</span>
                    <span className={"chip " + (st.live_rj_talking ? "speaking" : "")}>{st.live_rj_talking ? "live RJ talking" : "live song"}</span>
                    <span className={"chip " + (st.signal_source === "live" ? "ok" : "warn")}>
                      {st.signal_source === "live" ? "following live" : "schedule fallback"}</span>
                    <small className="h-sub">Our AI RJ talks when the live RJ talks; our songs play when it plays a song
                      (sync: {st.sync || "boundary"}). Phase: {["intro", "first_song", "link", "songs"].map((p) => (
                        <b key={p} style={{ opacity: st.phase === p ? 1 : 0.4 }}> {PHASE_LABEL[p]}</b>))}</small>
                  </dd>
                  <time>{st.signal && st.signal.since_s != null ? `${Math.round(st.signal.since_s / 60)} min` : ""}</time>
                </div>
              ) : null}
              <div className={"onair-row" + (st.flow === "mirror" && src === "onair" ? " shown" : "")}><dt>On air</dt>
                <dd><span className="onair-value">{st.now ? st.now.title : "Bed"}
                  {st.now && st.now.artist ? <small className="h-sub">{st.now.artist}</small> : null}</span></dd>
                <time /></div>
            </dl>
            <div className="row">
              <button className="primary" onClick={talk} disabled={!control}>AI RJ talk now</button>
              <button onClick={skip} disabled={!control}>Skip</button>
              {st.orchestrator_stale ? <span className="chip bad">orchestrator not reporting</span> : null}
              {st.mute_rj ? <span className="chip warn">RJ muted</span> : null}
              {st.safe_mode ? <span className="chip warn">safe mode</span> : null}
            </div>
            {!control ? <p className="muted"><small>{st.why_not || "View only."}</small></p> : null}
          </div>
        ) : <p className="muted">Loading...</p>}
      </div>

      <div className="grid onair-grid" style={{ marginTop: 16 }}>
        <div className="panel">
          <h2>Queue</h2>
          <ol className="queue">
            {st && st.queue.length ? st.queue.map((item, i) => (
              <li key={item.id} className={item.status}>
                <span className="grow">
                  <b>{item.title}</b>{item.artist ? <small className="h-sub">{item.artist}</small> : null}
                  <small className="muted">{item.folder} · {fmtDur(item.duration_s)} · by {item.requested_by}</small>
                </span>
                {item.status === "playing" ? <span className="chip live-chip">playing</span> : (
                  <span className="row queue-actions">
                    <button aria-label="Move up" onClick={move(item, -1)} disabled={!control || i === 0 || st.queue[i - 1].status === "playing"}>↑</button>
                    <button aria-label="Move down" onClick={move(item, 1)} disabled={!control || i === st.queue.length - 1}>↓</button>
                    <button className="danger" onClick={remove(item)} disabled={!control}>Remove</button>
                  </span>
                )}
              </li>
            )) : <li className="empty muted">Nothing queued. Pick songs from the library; until then the bed plays.</li>}
          </ol>
        </div>

        <div className="panel">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2 style={{ margin: 0 }}>Songs</h2>
            {can("library.manage") ? <button onClick={scan}>Scan folder</button> : null}
          </div>
          <div className="row" style={{ margin: "10px 0" }}>
            <input type="search" placeholder="Search title or artist" value={q} onChange={(e) => setQ(e.target.value)}
              aria-label="Search songs" className="grow" />
            <select value={folder} onChange={(e) => setFolder(e.target.value)} aria-label="Mood folder">
              <option value="">All folders</option>
              {((lib && lib.folders) || []).map((f) => <option key={f.folder} value={f.folder}>{f.folder} ({f.songs})</option>)}
            </select>
          </div>
          {lib && !lib.songs.length ? (
            <p className="muted">No songs yet. Put them in the folder set as MUSIC_HOST_DIR in .env (sub-folders = moods),
              restart, then press Scan folder.</p>
          ) : null}
          <div className="song-browser">
            {grouped.map(([name, list]) => (
              <details key={name} open={grouped.length <= 3 || !!folder || !!q}>
                <summary><b>{name}</b> <small className="muted">{list.length} songs</small></summary>
                <ul className="songs">
                  {list.map((s) => (
                    <li key={s.id}>
                      <span className="grow"><b>{s.title}</b>
                        <small className="h-sub">{s.artist} · {fmtDur(s.duration_s)}</small></span>
                      {queued.has(s.id) ? <span className="chip">queued</span> : null}
                      <button onClick={add(s, true)} disabled={!control}>Play next</button>
                      <button onClick={add(s, false)} disabled={!control}>Add</button>
                    </li>
                  ))}
                </ul>
              </details>
            ))}
          </div>
        </div>
      </div>
    </>
  );
}
