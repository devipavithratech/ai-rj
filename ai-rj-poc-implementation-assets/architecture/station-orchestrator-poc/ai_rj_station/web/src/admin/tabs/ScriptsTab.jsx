/* Script review (ENG-054/060): approve, edit, regenerate or reject RJ scripts before they air. */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { AudioButton } from "../components.jsx";
import { fmtTime } from "../../lib/format.js";
import ProgramScripts from "./ProgramScripts.jsx";

function SegmentCard({ s, reload }) {
  const { api, flash, can } = useAdmin();
  const act = useAct();
  const [editing, setEditing] = useState(null);   // draft text while editing
  const info = s.info || {};
  const editable = ["draft", "pending_review", "approved"].includes(s.status);

  const approve = act(async () => {
    await api(`/api/admin/segments/${s.id}/approve`, { method: "POST" });
    flash(`Segment #${s.id} approved`);
    await reload();
  });
  const reject = act(async () => {
    const note = prompt("Reason for rejecting (optional):"); if (note === null) return;
    await api(`/api/admin/segments/${s.id}/reject`, { method: "POST", json: { note } });
    flash(`Segment #${s.id} rejected`);
    await reload();
  });
  const regen = act(async () => {
    const feedback = prompt("What should the writer change?"); if (!feedback) return;
    await api(`/api/admin/segments/${s.id}/regenerate`, { method: "POST", json: { feedback } });
    flash(`Segment #${s.id} sent back for a rewrite`);
    await reload();
  });
  const save = act(async () => {
    await api(`/api/admin/segments/${s.id}/edit`, { method: "POST", json: { script: editing } });
    setEditing(null);
    await reload();
  }, "Script saved; it will be re-recorded before airing");

  return (
    <div className="card">
      <div className="row"><b className="grow">#{s.id} {s.kind}{s.program ? " · " + s.program : ""}</b>
        <span className="chip">{s.status}</span>
        {info.needs_render ? <span className="chip warn">edited</span> : null}
        {s.moderation && s.moderation.flagged ? <span className="chip bad">moderation flag</span> : null}
        <small>{fmtTime(s.air_at || s.created_at)}</small></div>
      {editing === null
        ? <div className="script">{s.script}</div>
        : <textarea rows={4} autoFocus value={editing} onChange={(e) => setEditing(e.target.value)} />}
      {info.feedback ? <small>Feedback: {info.feedback}</small> : null}
      {s.has_audio ? <AudioButton url={`/api/admin/segments/${s.id}/audio`}>&#9654; Listen</AudioButton> : null}
      {can("scripts.review") ? <div className="row" style={{ marginTop: 8 }}>
        {s.status === "pending_review" || s.status === "draft" ? <button className="ok" onClick={approve}>Approve</button> : null}
        {editable ? (editing === null
          ? <button onClick={() => setEditing(s.script || "")}>Edit</button>
          : <button className="primary" onClick={save}>Save edit</button>) : null}
        {s.status === "pending_review" ? <button onClick={regen}>Regenerate&hellip;</button> : null}
        {!["aired", "rejected", "failed", "expired"].includes(s.status) ? <button className="danger" onClick={reject}>Reject</button> : null}
      </div> : null}
    </div>
  );
}

export default function ScriptsTab({ active }) {
  const { api, can } = useAdmin();
  const act = useAct();
  const [filter, setFilter] = useState("pending_review");
  const [segs, setSegs] = useState(null);

  const load = async (st = filter) => {
    setSegs(await api("/api/admin/segments?limit=100" + (st ? "&status=" + encodeURIComponent(st) : "")));
  };
  useTabLoader(active, load);

  const segments = (
    <>
      <h2>Generated segments</h2>
      <div className="row" style={{ marginBottom: 12 }}>
        <label htmlFor="seg-filter" style={{ margin: 0 }}>Show</label>
        <select id="seg-filter" style={{ width: "auto" }} value={filter}
          onChange={(e) => { setFilter(e.target.value); act(() => load(e.target.value))(); }}>
          <option value="pending_review">Waiting for review</option>
          <option value="draft">Drafts</option>
          <option value="approved,rendered,queued">Approved / queued</option>
          <option value="aired">Aired</option>
          <option value="rejected,failed,expired">Rejected / failed</option>
          <option value="">All</option>
        </select>
        <button id="seg-refresh" onClick={act(() => load())}>Refresh</button>
      </div>
      <div id="segments">
        {segs && (segs.length ? segs.map((s) => <SegmentCard key={s.id} s={s} reload={() => load()} />) : <p className="empty">Nothing here.</p>)}
      </div>
    </>
  );
  // Script editors get two tabs (generate & edit, with the generated segments under it | program scripts list)
  return can("script.edit") ? <ProgramScripts active={active}>{segments}</ProgramScripts> : segments;
}
