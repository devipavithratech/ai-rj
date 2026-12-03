/* Persona versions + A/B selection (ENG-061). Create a version from an existing one, edit it in the
   content editor below, then per program: use the base version, pin one version, or split new
   scripts between versions (A/B). Results per version come from the segments the station recorded. */
import { useEffect, useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { StackTable } from "../components.jsx";

function ProgramRow({ prog, persona, onSaved }) {
  const { api, flash, can } = useAdmin();
  const versions = persona ? persona.versions.map((v) => v.version) : [];
  const [mode, setMode] = useState(prog.mode);
  const [pinned, setPinned] = useState(prog.persona_version || (persona && persona.base_version) || "");
  const [weights, setWeights] = useState(() => Object.fromEntries(versions.map((v) =>
    [v, prog.persona_ab ? String(prog.persona_ab[v] || 0) : (versions.length > 1 ? "50" : "100")])));
  const [busy, setBusy] = useState(false);

  async function save() {
    let body;
    if (mode === "ab") {
      body = { ab: Object.fromEntries(Object.entries(weights).map(([v, w]) => [v, Number(w) || 0])) };
    } else {
      body = { version: mode === "pinned" ? pinned : (persona && persona.base_version) };
    }
    setBusy(true);
    try {
      await api(`/api/admin/programs/${encodeURIComponent(prog.id)}/persona`, { method: "PUT", json: body });
      flash(`${prog.name}: persona selection saved; new scripts use it after the station reloads content`);
      onSaved();
    } catch (e) {
      if (e.message !== "unauthorised") flash(e.message, true);
    } finally { setBusy(false); }
  }

  const label = prog.mode === "ab"
    ? "A/B " + Object.entries(prog.persona_ab || {}).map(([v, w]) => `${v}:${w}`).join(" / ")
    : prog.mode === "pinned" ? prog.persona_version : `${persona ? persona.base_version : "v1"} (base)`;

  return (
    <tr data-program={prog.id}>
      <td><b>{prog.name}</b><br /><small>{prog.persona}</small></td>
      <td><span className="chip" data-current>{label}</span></td>
      <td>
        <div className="row">
          <select aria-label={`Persona mode for ${prog.name}`} value={mode} onChange={(e) => setMode(e.target.value)} style={{ width: "auto" }}>
            <option value="base">Base version</option>
            <option value="pinned">One version</option>
            <option value="ab" disabled={versions.length < 2}>A/B split</option>
          </select>
          {mode === "pinned" ? (
            <select aria-label={`Version for ${prog.name}`} value={pinned} onChange={(e) => setPinned(e.target.value)} style={{ width: "auto" }}>
              {versions.map((v) => <option key={v} value={v}>{v}</option>)}
            </select>
          ) : null}
          {mode === "ab" ? versions.map((v) => (
            <label key={v} className="row" style={{ gap: 4 }}>{v}
              <input type="number" min="0" max="1000" step="1" style={{ width: 70 }} aria-label={`Weight for ${v}`}
                value={weights[v] || "0"} onChange={(e) => setWeights((w) => ({ ...w, [v]: e.target.value }))} />%
            </label>
          )) : null}
          {can("content.edit") ? <button className="primary" disabled={busy} onClick={save}>Apply</button> : null}
        </div>
      </td>
    </tr>
  );
}

export default function PersonaVersions({ active, onEdit, reloadKey }) {
  const { api, can } = useAdmin();
  const act = useAct();
  const [data, setData] = useState(null);
  const [stats, setStats] = useState(null);
  const [notes, setNotes] = useState({});

  const load = async () => {
    const [d, s] = await Promise.all([api("/api/admin/personas"), api("/api/admin/personas/ab-stats")]);
    setData(d); setStats(s);
  };
  useTabLoader(active, load);
  useEffect(() => { if (reloadKey) act(load)(); }, [reloadKey]);   // eslint-disable-line react-hooks/exhaustive-deps

  const create = (pid, from) => act(async () => {
    const r = await api(`/api/admin/personas/${encodeURIComponent(pid)}/versions`,
      { method: "POST", json: { from_version: from, notes: notes[pid] || null } });
    setNotes((n) => ({ ...n, [pid]: "" }));
    await load();
    onEdit(r.path);
    return r;
  }, "New version created - edit it below, then Save")();

  if (!data) return null;
  const byId = Object.fromEntries(data.personas.map((p) => [p.id, p]));
  return (
    <div className="panel" id="persona-versions">
      <h2>Persona versions &amp; A/B</h2>
      <p className="muted">Each new script uses the version chosen for its program. With an A/B split the station
        assigns every new segment a version by weight and records it on the segment, so results can be compared
        below. Changes apply to new scripts without a restart.</p>
      {data.personas.map((p) => (
        <div key={p.id} className="stack" data-persona={p.id} style={{ marginBottom: 12 }}>
          <h3 style={{ margin: "8px 0 4px" }}>{p.name} <small>({p.id})</small></h3>
          <div className="scroll-x"><StackTable>
            <thead><tr><th>Version</th><th>Name</th><th>Based on</th><th>Notes</th><th /></tr></thead>
            <tbody>
              {p.versions.map((v) => (
                <tr key={v.version} data-version={v.version}>
                  <td><b>{v.version}</b>{v.base ? <> <span className="chip">base</span></> : null}</td>
                  <td>{v.name}</td><td>{v.based_on || ""}</td><td><small>{v.notes || ""}</small></td>
                  <td className="row">
                    <button onClick={() => onEdit(v.file)}>{can("content.edit") ? "Edit" : "View"}</button>
                    {can("content.edit") ? <button onClick={() => create(p.id, v.version)}>New version from this</button> : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </StackTable></div>
          <input placeholder="Notes for the next new version (optional), e.g. calmer night tone" maxLength={300}
            aria-label={`Notes for a new ${p.id} version`} value={notes[p.id] || ""}
            onChange={(e) => setNotes((n) => ({ ...n, [p.id]: e.target.value }))} />
        </div>
      ))}
      <h3>Programs</h3>
      <div className="scroll-x"><StackTable id="persona-programs">
        <thead><tr><th>Program</th><th>Now</th><th>Change</th></tr></thead>
        <tbody>
          {data.programs.map((prog) => (
            <ProgramRow key={prog.id + JSON.stringify([prog.mode, prog.persona_version, prog.persona_ab, byId[prog.persona] && byId[prog.persona].versions.length])}
              prog={prog} persona={byId[prog.persona]} onSaved={act(load)} />
          ))}
        </tbody>
      </StackTable></div>
      <h3>A/B results <small>(last {stats ? stats.sampled : 0} segments)</small></h3>
      <div className="scroll-x"><table id="persona-ab-stats">
        <thead><tr><th>Program</th><th>Version</th><th>Segments</th><th>Aired</th><th>Rejected</th>
          <th>Flagged</th><th>Avg words</th><th>Avg length</th></tr></thead>
        <tbody>
          {stats && stats.rows.length ? stats.rows.map((r) => (
            <tr key={r.program + r.persona_version}><td>{r.program}</td><td><b>{r.persona_version}</b></td>
              <td>{r.segments}</td><td>{r.aired}</td><td>{r.rejected}</td><td>{r.moderation_flagged}</td>
              <td>{r.avg_words}</td><td>{r.avg_duration_s}s</td></tr>
          )) : <tr><td className="empty" colSpan={8}>No segments yet.</td></tr>}
        </tbody>
      </table></div>
      <button onClick={act(load)} style={{ marginTop: 8 }}>Refresh</button>
    </div>
  );
}
