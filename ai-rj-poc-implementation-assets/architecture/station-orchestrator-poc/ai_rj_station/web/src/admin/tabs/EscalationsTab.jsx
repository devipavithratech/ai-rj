/* Escalations (ENG-075): self-harm / abuse / emergency messages, never aired automatically. */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { fmtTime } from "../../lib/format.js";

export default function EscalationsTab({ active }) {
  const { api, can } = useAdmin();
  const act = useAct();
  const [all, setAll] = useState(false);
  const [rows, setRows] = useState(null);

  const load = async (includeResolved = all) => {
    setRows(await api("/api/admin/escalations" + (includeResolved ? "?all=true" : "")));
  };
  useTabLoader(active, load);

  const resolve = (id) => act(async () => {
    const note = prompt("What was done? (e.g. shared helpline details, contacted listener)"); if (note === null) return false;
    await api(`/api/admin/escalations/${id}/resolve`, { method: "POST", json: { note } });
    await load();
  }, "Escalation resolved");

  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <label className="check" style={{ margin: 0 }}>
          <input type="checkbox" id="esc-all" checked={all}
            onChange={(e) => { setAll(e.target.checked); act(() => load(e.target.checked))(); }} /> Include resolved</label>
      </div>
      <div id="escalations">
        {rows && (rows.length ? rows.map((x) => (
          <div className="card" key={x.id}>
            <div className="row"><b className="grow">#{x.id} <span className="chip bad">{x.category}</span> from {x.source}{x.ref_id ? " #" + x.ref_id : ""}</b>
              <span className="chip">{x.status}</span><small>{fmtTime(x.created_at)}</small></div>
            <div className="script">{x.text}</div>
            {x.status === "open"
              ? (can("requests.moderate") ? <button className="ok" onClick={resolve(x.id)}>Mark resolved&hellip;</button> : <span className="chip warn">open</span>)
              : <small>Resolved by {x.resolved_by}: {x.note}</small>}
          </div>
        )) : <p className="empty">No escalations. Messages about self-harm, abuse or emergencies land here and are never aired automatically.</p>)}
      </div>
    </>
  );
}
