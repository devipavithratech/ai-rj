/* Drag-and-drop hour-clock editor (ENG-061). Slots are edited as JSON in the browser; the API turns
   them into YAML (keeping the file's header comment), validates them with the same checks as the
   Content tab (content registry + FormatClock) and saves through the content history path:
     POST /api/admin/clocks/<name>/validate   PUT /api/admin/clocks/<name>
   Daypart mapping (clocks/schedule.yaml) stays in the Content tab. */
import { useEffect, useRef, useState } from "react";
import { useAct, useAdmin } from "../AdminContext.js";

const TRACK_FREE = new Set(["station_id", "jingle", "promo", "show"]);
const CATEGORIES = ["", "A", "B", "C"];

function whenText(w) {
  return w && Object.keys(w).length ? JSON.stringify(w) : "";
}

function SlotRow({ slot, i, n, kinds, dragIndex, setDragIndex, onMove, onChange, onRemove }) {
  const [over, setOver] = useState(false);
  const [when, setWhen] = useState(whenText(slot.when));
  const [bad, setBad] = useState(false);
  useEffect(() => { setWhen(whenText(slot.when)); setBad(false); }, [slot.when]);
  const { kind, category, when: _w, ...rest } = slot;
  const extra = Object.entries(rest);

  const commitWhen = () => {
    if (!when.trim()) { setBad(false); onChange({ ...slot, when: undefined }); return; }
    try {
      const v = JSON.parse(when);
      if (!v || typeof v !== "object" || Array.isArray(v)) throw new Error("object expected");
      setBad(false); onChange({ ...slot, when: v });
    } catch { setBad(true); }
  };

  return (
    <li className={"slot" + (over ? " drag-over" : "") + (dragIndex === i ? " dragging" : "")} draggable
      onDragStart={(e) => { setDragIndex(i); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(i)); }}
      onDragEnd={() => setDragIndex(null)}
      onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); const from = Number(e.dataTransfer.getData("text/plain")); if (!Number.isNaN(from)) onMove(from, i); }}>
      <span className="handle" aria-hidden="true" title="Drag to reorder">⠿</span>
      <small className="pos">{i + 1}</small>
      <select aria-label={`Slot ${i + 1} kind`} value={kind || ""} onChange={(e) => onChange({ ...slot, kind: e.target.value })}>
        {kinds.map((k) => <option key={k} value={k}>{k}</option>)}
      </select>
      {TRACK_FREE.has(kind) ? <span className="cat" /> : (
        <select className="cat" aria-label={`Slot ${i + 1} category`} value={category || ""}
          onChange={(e) => onChange({ ...slot, category: e.target.value || undefined })}>
          {CATEGORIES.map((c) => <option key={c} value={c}>{c ? "cat " + c : "any track"}</option>)}
        </select>
      )}
      <input className={"when" + (bad ? " invalid" : "")} aria-label={`Slot ${i + 1} conditions (JSON)`} placeholder='when, e.g. {"weather_available": true}'
        value={when} onChange={(e) => setWhen(e.target.value)} onBlur={commitWhen} aria-invalid={bad} />
      <span className="extra">{extra.map(([k, v]) => <span key={k} className="chip">{k}: {typeof v === "object" ? JSON.stringify(v) : String(v)}</span>)}</span>
      <span className="row" style={{ gap: 4 }}>
        <button type="button" aria-label={`Move slot ${i + 1} up`} disabled={i === 0} onClick={() => onMove(i, i - 1)}>↑</button>
        <button type="button" aria-label={`Move slot ${i + 1} down`} disabled={i === n - 1} onClick={() => onMove(i, i + 1)}>↓</button>
        <button type="button" className="danger" aria-label={`Remove slot ${i + 1}`} onClick={onRemove}>✕</button>
      </span>
    </li>
  );
}

export default function ClockEditor({ clocks, onSaved }) {
  const { api, flash, can } = useAdmin();
  const canEdit = can("content.edit");
  const act = useAct();
  const names = Object.keys((clocks && clocks.files) || {}).filter((n) => n !== "schedule");
  const kinds = (clocks && clocks.schema && clocks.schema.slot_kinds) || ["plain", "link", "break", "station_id", "jingle"];
  const [name, setName] = useState("");
  const [title, setTitle] = useState("");
  const [slots, setSlots] = useState([]);
  const [dirty, setDirty] = useState(false);
  const [result, setResult] = useState(null);
  const [dragIndex, setDragIndex] = useState(null);
  const [addKind, setAddKind] = useState("plain");
  const [newName, setNewName] = useState("");
  const keySeq = useRef(0);

  const open = (n, files = clocks.files) => {
    const data = (files || {})[n] || {};
    keySeq.current += 1;
    setName(n); setTitle(data.name || n);
    setSlots((data.slots || data.hour || []).map((s) => (typeof s === "string" ? { kind: s } : { ...s })));
    setDirty(false); setResult(null);
  };
  useEffect(() => {
    if (clocks && !name && names.length) open(clocks.active && names.includes(clocks.active) ? clocks.active : names[0]);
  }, [clocks]);   // eslint-disable-line react-hooks/exhaustive-deps

  const edit = (next) => { setSlots(next); setDirty(true); setResult(null); };
  const move = (from, to) => {
    if (from === to || to < 0 || to >= slots.length) return;
    const next = slots.slice();
    const [s] = next.splice(from, 1);
    next.splice(to, 0, s);
    edit(next);
  };
  const body = () => ({ name: title, slots: slots.map((s) => Object.fromEntries(Object.entries(s).filter(([, v]) => v !== undefined && v !== ""))) });

  const validate = act(async () => {
    setResult(await api(`/api/admin/clocks/${encodeURIComponent(name)}/validate`, { method: "POST", json: body() }));
  });
  const save = async () => {
    try {
      const r = await api(`/api/admin/clocks/${encodeURIComponent(name)}`, { method: "PUT", json: body() });
      setDirty(false); setResult({ ok: true, warnings: r.warnings, yaml: r.yaml });
      flash(`Saved ${r.saved}${r.backup ? " (backup " + r.backup + ")" : ""}; the station reloads clocks shortly`);
      onSaved();
    } catch (e) {
      if (e.body && e.body.detail && e.body.detail.errors) setResult(e.body.detail);
      else if (e.message !== "unauthorised") flash(e.message, true);
    }
  };
  const create = (e) => {
    e.preventDefault();
    const n = newName.trim().toLowerCase().replace(/[^a-z0-9_-]+/g, "_");
    if (!n) return;
    if (names.includes(n)) { open(n); setNewName(""); return; }
    keySeq.current += 1;
    setName(n); setTitle(newName.trim()); setSlots([{ kind: "station_id" }, { kind: "link", category: "A" }, { kind: "plain", category: "A" }]);
    setDirty(true); setResult(null); setNewName("");
  };

  return (
    <div className="panel stack" id="clock-editor">
      <h2>Clock editor</h2>
      <div className="row">
        <label htmlFor="ce-clock" style={{ margin: 0 }}>Clock</label>
        <select id="ce-clock" style={{ width: "auto" }} value={name} onChange={(e) => {
          if (dirty && !confirm("Discard unsaved changes to this clock?")) return;
          open(e.target.value);
        }}>
          {!names.includes(name) && name ? <option value={name}>{name} (new)</option> : null}
          {names.map((n) => <option key={n} value={n}>{n}{clocks && n === clocks.active ? " (on air now)" : ""}</option>)}
        </select>
        <label htmlFor="ce-title" style={{ margin: 0 }}>Name</label>
        <input id="ce-title" style={{ width: 200 }} value={title} maxLength={120} onChange={(e) => { setTitle(e.target.value); setDirty(true); }} />
        {canEdit ? <form className="row" onSubmit={create} style={{ marginLeft: "auto" }}>
          <input id="ce-new" aria-label="New clock id" placeholder="new_clock_id" style={{ width: 150 }} value={newName} onChange={(e) => setNewName(e.target.value)} />
          <button type="submit">New clock</button>
        </form> : <span className="chip" style={{ marginLeft: "auto" }}>read only</span>}
      </div>
      <p className="muted" style={{ margin: 0 }}>Drag slots (or use ↑ ↓) to reorder. A slot plays once per cycle; <code>when</code> conditions
        (weather_available, has_dedication, minute_between, every_n_hours, dayparts) make it optional. At least one slot must be unconditional.</p>
      <ol className="slots" id="ce-slots" key={keySeq.current}>
        {slots.map((s, i) => (
          <SlotRow key={i} slot={s} i={i} n={slots.length} kinds={kinds} dragIndex={dragIndex} setDragIndex={setDragIndex}
            onMove={move} onChange={(v) => edit(slots.map((x, j) => (j === i ? v : x)))}
            onRemove={() => edit(slots.filter((_, j) => j !== i))} />
        ))}
        {!slots.length ? <li className="empty">No slots: add one below.</li> : null}
      </ol>
      <div className="row">
        <select id="ce-add-kind" aria-label="Kind of slot to add" style={{ width: "auto" }} value={addKind} onChange={(e) => setAddKind(e.target.value)}>
          {kinds.map((k) => <option key={k} value={k}>{k}</option>)}
        </select>
        <button id="ce-add" type="button" onClick={() => edit([...slots, { kind: addKind }])}>Add slot</button>
        <span className="grow" />
        {dirty ? <span className="chip warn">unsaved</span> : null}
        <button id="ce-revert" type="button" disabled={!dirty || !names.includes(name)} onClick={() => open(name)}>Revert</button>
        <button id="ce-validate" type="button" disabled={!name} onClick={validate}>Validate</button>
        {canEdit ? <button id="ce-save" type="button" className="primary" disabled={!name || !slots.length} onClick={save}>Save clock</button> : null}
      </div>
      <div id="ce-result">
        {result ? <>
          {result.ok === false
            ? <div className="notice bad"><b>Not valid:</b><ul>{(result.errors || []).map((x, i) => <li key={i}>{x}</li>)}</ul></div>
            : <div className="notice ok">Valid.</div>}
          {result.yaml ? <details><summary>YAML</summary><pre>{result.yaml}</pre></details> : null}
        </> : null}
      </div>
    </div>
  );
}
