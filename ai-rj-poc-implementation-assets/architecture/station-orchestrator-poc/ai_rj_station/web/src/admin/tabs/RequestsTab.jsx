/* Listener requests moderation (ENG-062). */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { AudioButton } from "../components.jsx";
import { fmtTime } from "../../lib/format.js";

function RequestCard({ r, reload }) {
  const { api, flash, can } = useAdmin();
  const act = useAct();
  const [editing, setEditing] = useState(null);
  const m = r.moderation || {};
  const cats = Object.entries(m.categories || {}).filter(([, v]) => v >= 0.3).map(([k, v]) => `${k} ${(v * 100).toFixed(0)}%`).join(", ");
  const open = ["pending", "escalated"].includes(r.status);

  const approve = act(async () => {
    await api(`/api/admin/requests/${r.id}/approve`, { method: "POST" });
    flash(`Request #${r.id} approved`);
    await reload();
  });
  const reject = act(async () => {
    await api(`/api/admin/requests/${r.id}/reject`, { method: "POST", json: { note: null } });
    flash(`Request #${r.id} rejected`);
    await reload();
  });
  const save = act(async () => {
    await api(`/api/admin/requests/${r.id}`, { method: "PATCH", json: { message: editing } });
    setEditing(null);
    await reload();
  }, "Request updated");

  return (
    <div className="card">
      <div className="row"><b className="grow">#{r.id} {r.name} <small>via {r.channel}</small></b>
        <span className="chip">{r.status}</span>
        {m.flagged ? <span className="chip warn">flagged{cats ? ": " + cats : ""}</span> : null}
        {(r.escalations || []).map((x, i) => <span key={i} className="chip bad">escalated: {x.category}</span>)}
        <small>{fmtTime(r.created_at)}</small></div>
      {r.song_query ? <div>Song: <b>{r.song_query}</b></div> : null}
      {editing === null
        ? <div className="script">{r.message || <span className="muted">(no text yet - type the transcript)</span>}</div>
        : <textarea rows={3} autoFocus value={editing} onChange={(e) => setEditing(e.target.value)} />}
      {r.has_audio ? <AudioButton url={`/api/admin/requests/${r.id}/audio`}>&#9654; Voice note</AudioButton> : null}
      <div className="row" style={{ marginTop: 8 }}>
        {open && can("requests.moderate") ? <>
          <button className="ok" onClick={approve}>Approve</button>
          {editing === null
            ? <button onClick={() => setEditing(r.message || "")}>Edit</button>
            : <button className="primary" onClick={save}>Save</button>}
          <button className="danger" onClick={reject}>Reject</button>
        </> : null}
      </div>
    </div>
  );
}

export default function RequestsTab({ active }) {
  const { api } = useAdmin();
  const act = useAct();
  const [filter, setFilter] = useState("pending,escalated");
  const [rows, setRows] = useState(null);

  const load = async (st = filter) => {
    setRows(await api("/api/admin/requests?limit=200" + (st ? "&status=" + encodeURIComponent(st) : "")));
  };
  useTabLoader(active, load);

  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <label htmlFor="req-filter" style={{ margin: 0 }}>Show</label>
        <select id="req-filter" style={{ width: "auto" }} value={filter}
          onChange={(e) => { setFilter(e.target.value); act(() => load(e.target.value))(); }}>
          <option value="pending,escalated">Waiting</option>
          <option value="approved,scheduled">Approved / scheduled</option>
          <option value="aired">Aired</option>
          <option value="rejected,failed,expired">Rejected</option>
          <option value="">All</option>
        </select>
        <button id="req-refresh" onClick={act(() => load())}>Refresh</button>
      </div>
      <div id="requests">
        {rows && (rows.length ? rows.map((r) => <RequestCard key={r.id} r={r} reload={() => load()} />) : <p className="empty">No requests.</p>)}
      </div>
    </>
  );
}
