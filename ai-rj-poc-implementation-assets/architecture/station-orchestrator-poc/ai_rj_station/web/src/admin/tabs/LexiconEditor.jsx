/* Pronunciation (AIRJ-132): how the voice says names and words - content/lexicon/<name>.yaml as a table.
   GET /api/admin/lexicon?name=ta (content.view), PUT the same (content.edit: backup, audit, reload).
   Applied before synthesis for voices that reference the lexicon (voices.yaml `lexicon: ta`); for Tamil
   voices the Tamil text normaliser runs after it (numbers, times, dates). */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";

const toRows = (entries) => Object.entries(entries || {}).map(([written, spoken]) => ({ written, spoken }));

export default function LexiconEditor({ active }) {
  const { api, can } = useAdmin();
  const canEdit = can("content.edit");
  const act = useAct();
  const [name, setName] = useState("ta");
  const [names, setNames] = useState([]);
  const [rows, setRows] = useState([]);
  const [dirty, setDirty] = useState(false);
  const [filter, setFilter] = useState("");

  const load = async (n = name) => {
    const d = await api("/api/admin/lexicon?name=" + encodeURIComponent(n));
    setNames(d.names || []);
    setRows(toRows(d.entries));
    setDirty(false);
  };
  useTabLoader(active, () => load());

  const pick = act(async (n) => { setName(n); await load(n); });
  const edit = (i, field, value) => {
    setRows(rows.map((r, j) => (j === i ? { ...r, [field]: value } : r)));
    setDirty(true);
  };
  const remove = (i) => { setRows(rows.filter((_, j) => j !== i)); setDirty(true); };
  const add = () => { setRows([{ written: "", spoken: "" }, ...rows]); setFilter(""); setDirty(true); };
  const save = act(async () => {
    const entries = {};
    for (const r of rows) {
      const w = r.written.trim(), s = r.spoken.trim();
      if (w && s) entries[w] = s;
    }
    const d = await api("/api/admin/lexicon?name=" + encodeURIComponent(name), { method: "PUT", json: { entries } });
    setRows(toRows(d.entries));
    setDirty(false);
  }, "Pronunciations saved - the station uses them from the next talk");

  const q = filter.trim().toLowerCase();
  const shown = rows.map((r, i) => ({ ...r, i }))
    .filter((r) => !q || r.written.toLowerCase().includes(q) || r.spoken.toLowerCase().includes(q));

  return (
    <div className="panel stack lexicon" id="lexicon">
      <div className="row">
        <h2 className="grow" style={{ margin: 0 }}>Pronunciation</h2>
        {names.length > 1 ? (
          <label>Lexicon{" "}
            <select value={name} onChange={(e) => pick(e.target.value)}>
              {names.map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
        ) : null}
      </div>
      <p className="muted" style={{ margin: 0 }}>
        How the AI voice says names and words: <b>written</b> (as in scripts and song tags) → <b>spoken</b> (for
        Tamil voices, write it in Tamil script). Whole words only; the longest match wins.
      </p>
      <div className="row">
        <input type="search" className="grow" placeholder="Filter" aria-label="Filter pronunciations"
          value={filter} onChange={(e) => setFilter(e.target.value)} />
        {canEdit ? <>
          <button type="button" onClick={add}>Add</button>
          <button type="button" className="primary" onClick={save} disabled={!dirty}>Save</button>
        </> : <span className="chip">read only</span>}
      </div>
      <div className="table-wrap">
        <table className="lexicon-table">
          <thead><tr><th>Written</th><th>Spoken</th>{canEdit ? <th aria-label="Actions" /> : null}</tr></thead>
          <tbody>
            {shown.map((r) => (
              <tr key={r.i}>
                <td><input value={r.written} readOnly={!canEdit} maxLength={80} aria-label="Written form"
                  onChange={(e) => edit(r.i, "written", e.target.value)} /></td>
                <td><input value={r.spoken} readOnly={!canEdit} maxLength={200} aria-label="Spoken form" lang="ta"
                  onChange={(e) => edit(r.i, "spoken", e.target.value)} /></td>
                {canEdit ? <td><button type="button" onClick={() => remove(r.i)}
                  aria-label={`Remove ${r.written || "row"}`}>Remove</button></td> : null}
              </tr>
            ))}
            {!shown.length ? <tr><td colSpan={3} className="muted">No entries.</td></tr> : null}
          </tbody>
        </table>
      </div>
    </div>
  );
}
