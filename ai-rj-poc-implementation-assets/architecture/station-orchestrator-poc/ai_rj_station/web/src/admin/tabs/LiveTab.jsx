/* Live monitor + controls (ENG-059, ENG-085). Refreshes every 5 s while the tab is open.
   Safe mode / Mute RJ are flag files read by the orchestrator; Emergency jingle and Dump go straight to
   Liquidsoap's telnet through the API (GET /api/admin/playout shows their state). */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { Kpi } from "../components.jsx";
import { dur } from "../../lib/format.js";

export default function LiveTab({ active }) {
  const { api, setCounts, can } = useAdmin();
  const act = useAct();
  const [s, setS] = useState(null);
  const [urgent, setUrgent] = useState("");
  const [ls, setLs] = useState(null);          // Liquidsoap operator state (airj.status)

  const load = async () => {
    api("/api/admin/playout").then(setLs, () => setLs({ reachable: false }));
    const next = await api("/api/admin/status");
    const c = next.counts || {};
    setCounts({
      scripts: (c.segments || {}).pending_review || 0,
      requests: ((c.requests || {}).pending || 0) + ((c.requests || {}).escalated || 0),
      escalations: c.escalations_open || 0,
    });
    setS(next);
  };
  useTabLoader(active, load, 5000);

  const st = (s && s.status) || {};
  const c = (s && s.counts) || {};
  const pend = (c.segments || {}).pending_review || 0;
  const reqs = ((c.requests || {}).pending || 0) + ((c.requests || {}).escalated || 0);
  const np = s && s.now_playing;
  const buf = st.buffered_s || 0, target = st.target_buffer_s || 600;
  let offset = 0;
  const queue = (st.queued || []).map((q) => { const at = offset; offset += q.s || 0; return { ...q, at }; });

  const toggleSafe = act(async () => {
    if (!s.safe_mode && !confirm("Turn on safe mode? The RJ goes silent and only music plays.")) return false;
    await api("/api/admin/safe-mode", { method: "POST", json: { on: !s.safe_mode } });
    await load();
  }, "Safe mode updated");
  const toggleMute = act(async () => {
    if (!s.mute_rj && !confirm("Mute the RJ? Music, jingles and produced promos keep playing; no spoken links or breaks.")) return false;
    await api("/api/admin/mute-rj", { method: "POST", json: { on: !s.mute_rj } });
    await load();
  }, "Mute RJ updated");
  const emergencyOn = !!(ls && ls.emergency);
  const toggleEmergency = act(async () => {
    if (!emergencyOn && !confirm("Play the emergency jingle rotation now? Station IDs and safe music replace the programme until you stop it.")) return false;
    await api("/api/admin/emergency", { method: "POST", json: { on: !emergencyOn } });
    await load();
  }, emergencyOn ? "Back to normal programming" : "Emergency jingle rotation on air");
  const dumped = !!(ls && ls.live_dumped);
  const dump = act(async () => {
    if (!confirm("DUMP the delayed live audio? Everything in the broadcast delay is cut before it airs and the live input stays off air until you re-arm it.")) return false;
    await api("/api/admin/dump", { method: "POST" });
    await load();
  }, "Dumped: the delayed live audio will not air");
  const rearm = act(async () => {
    const wait = ls && ls.delay_s ? ` Wait at least ${Math.round(ls.delay_s)} s after the dump.` : "";
    if (!confirm("Re-arm the live input?" + wait)) return false;
    await api("/api/admin/rearm", { method: "POST" });
    await load();
  }, "Live input re-armed");
  const skip = act(() => api("/api/admin/skip", { method: "POST" }), "Skip sent");
  const reload = act(() => api("/api/admin/reload-content", { method: "POST" }), "Reload sent");
  const sendUrgent = act(async (e) => {
    e.preventDefault();
    const text = urgent.trim();
    if (!text || !confirm("Insert this announcement ahead of the queue?\n\n" + text)) return false;
    await api("/api/admin/urgent", { method: "POST", json: { text } });
    setUrgent("");
  }, "Announcement queued");

  return (
    <>
      <div className="kpis" id="kpis">
        {s ? <>
          <Kpi value={s.orchestrator_stale ? "STALE" : "OK"} className={s.orchestrator_stale ? "chip bad" : ""}
            label={"Orchestrator" + (s.status_age_s != null ? ` (${Math.round(s.status_age_s)}s ago)` : "")} />
          <Kpi value={st.liquidsoap_reachable === false ? "DOWN" : st.liquidsoap_reachable ? "OK" : "?"} label="Liquidsoap" />
          <Kpi value={s.safe_mode ? "ON" : "off"} label="Safe mode" />
          <Kpi value={s.mute_rj ? "MUTED" : "on air"} className={s.mute_rj ? "chip warn" : ""} label="RJ voice" />
          <Kpi value={!ls ? "?" : ls.reachable === false ? "?" : emergencyOn ? "ON" : "off"} className={emergencyOn ? "chip bad" : ""} label="Emergency jingle" />
          <Kpi value={s.listeners} label="Listeners" />
          <Kpi value={pend} label="Scripts to review" />
          <Kpi value={reqs} label="Requests waiting" />
          <Kpi value={c.escalations_open || 0} label="Open escalations" />
          <Kpi value={st.errors != null ? st.errors : "?"} label="Errors since start" />
        </> : null}
      </div>
      <div className="grid" style={{ marginTop: 16 }}>
        <div className="panel">
          <h2>Now playing</h2>
          <div id="live-np" className="np-title">{np ? np.title || "On-air break" : "—"}</div>
          <div id="live-np-sub" className="muted">
            {np ? [np.artist, np.rj_talking ? "RJ talking (" + np.rj_kind + ")" : ""].filter(Boolean).join(" · ") : ""}
          </div>
          <h3 style={{ marginTop: 16 }}>Buffer</h3>
          <div className={"meter" + (s && buf < 60 ? " low" : "")} id="buf-meter">
            <i style={{ width: Math.min(100, (buf / target) * 100) + "%" }} />
          </div>
          <small id="buf-text">{s ? `${Math.round(buf)} s queued of ${Math.round(target)} s target` : ""}</small>
          <h3 style={{ marginTop: 16 }}>Queue</h3>
          <table><tbody id="queue">
            {s && (queue.length ? queue.map((q, i) => (
              <tr key={i}><td><small>+{dur(q.at)}</small></td><td><span className="chip">{q.kind}</span></td><td>{q.title}</td><td><small>{dur(q.s)}</small></td></tr>
            )) : <tr><td className="empty">Queue empty</td></tr>)}
          </tbody></table>
        </div>
        {!can("live.control") ? <div className="panel stack"><h2>Controls</h2>
          <p className="muted">Your role can watch the station but not change what is on air. Ask a Super Admin
            or a Live Operator for live controls.</p></div> : <div className="panel stack">
          <h2>Controls</h2>
          <div className="row"><span className="grow">Safe mode (music only, RJ muted)</span>
            <button id="safe-btn" className="danger" disabled={!s} onClick={toggleSafe}>{s && s.safe_mode ? "Turn off" : "Turn on"}</button></div>
          <div className="row"><span className="grow">Mute RJ (music, jingles and promos continue)</span>
            <button id="mute-btn" className="danger" disabled={!s} aria-pressed={!!(s && s.mute_rj)} onClick={toggleMute}>{s && s.mute_rj ? "Unmute RJ" : "Mute RJ"}</button></div>
          <div className="row"><span className="grow">Emergency jingle (station IDs + safe music, now)</span>
            <button id="emergency-btn" className="danger" disabled={!ls || ls.reachable === false} aria-pressed={emergencyOn} onClick={toggleEmergency}>
              {emergencyOn ? "Stop emergency jingle" : "Emergency jingle"}</button></div>
          <div className="row"><span className="grow">Live input (broadcast delay{ls && ls.delay_s ? ` ${Math.round(ls.delay_s)} s` : ""}){dumped ? <> <span className="chip bad">DUMPED</span></> : null}</span>
            <button id="dump-btn" className="danger" disabled={!ls || ls.reachable === false} onClick={dump}>Dump</button>
            <button id="rearm-btn" disabled={!dumped} onClick={rearm}>Re-arm</button></div>
          {ls && ls.reachable === false ? <small className="chip warn">Liquidsoap telnet not reachable from the API: emergency jingle and dump are unavailable.</small> : null}
          <div className="row"><span className="grow">Skip the current item</span><button id="skip-btn" onClick={skip}>Skip</button></div>
          <div className="row"><span className="grow">Reload station content</span><button id="reload-btn" onClick={reload}>Reload</button></div>
          <form id="urgent-form" className="stack" onSubmit={sendUrgent}>
            <label htmlFor="urgent-text">Urgent announcement (read next, ahead of the queue)</label>
            <textarea id="urgent-text" rows={3} maxLength={600} required value={urgent} onChange={(e) => setUrgent(e.target.value)} />
            <button className="danger" type="submit">Insert announcement</button>
          </form>
          <small id="orch-state">
            {s && s.pending_commands && s.pending_commands.length ? `Waiting for the orchestrator to pick up: ${s.pending_commands.join(", ")}` : ""}
          </small>
        </div>}
      </div>
    </>
  );
}
