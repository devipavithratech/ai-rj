/* Audit log + privacy purge (ENG-113). */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { fmtTime } from "../../lib/format.js";

export default function AuditTab({ active }) {
  const { api, flash, can } = useAdmin();
  const act = useAct();
  const [rows, setRows] = useState([]);
  const [days, setDays] = useState("");

  const load = async () => setRows(await api("/api/admin/audit?limit=200"));
  useTabLoader(active, load);

  const purge = act(async (e) => {
    e.preventDefault();
    if (!confirm(`Delete listener data older than ${days || "the retention period"} days? This cannot be undone.`)) return;
    const r = await api("/api/admin/privacy/purge", { method: "POST", json: days === "" ? {} : { older_than_days: +days } });
    const lp = r.last_purge || {};
    flash(`Purged ${r.rows_deleted} rows (${lp.requests || 0} requests, ${lp.consents || 0} consent records) and ` +
      `${(lp.files || 0) + r.orphan_files_deleted} audio files`);
    await load();
  });

  return (
    <>
      {can("privacy.purge") ? <div className="panel stack">
        <h2>Privacy</h2>
        <p className="muted">Listener requests, voice notes, consent records (and recorded call consent audio) and resolved escalations are deleted automatically after the retention
          period. Run the purge now with a custom age:</p>
        <form id="purge-form" className="row" onSubmit={purge}>
          <label htmlFor="purge-days" style={{ margin: 0 }}>Older than (days)</label>
          <input id="purge-days" type="number" min="0" step="1" style={{ width: 100 }} placeholder="30" value={days} onChange={(e) => setDays(e.target.value)} />
          <button className="danger" type="submit">Purge now</button></form>
      </div> : null}
      <div className="panel"><h2>Audit log</h2><div className="scroll-x"><table>
        <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Details</th></tr></thead>
        <tbody id="audit">
          {rows.map((r, i) => (
            <tr key={r.id || i}><td><small>{fmtTime(r.at)}</small></td><td>{r.actor}</td><td><code>{r.action}</code></td><td><small>{JSON.stringify(r.details)}</small></td></tr>
          ))}
        </tbody>
      </table></div></div>
    </>
  );
}
