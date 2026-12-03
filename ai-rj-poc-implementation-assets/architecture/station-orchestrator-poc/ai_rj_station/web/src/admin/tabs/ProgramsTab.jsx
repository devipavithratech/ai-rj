/* Station schedule (Programs tab): the weekly program grid by day, with add / edit / delete.
   Backed by /api/admin/programs (content/programs.yaml; every save is validated, backed up, audited and
   hot-reloaded by the orchestrator). Overlapping programs are allowed and listed as warnings; on air the
   program listed first wins. The fallback program that covers unscheduled hours is not shown here. */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { publicApi } from "../../lib/api.js";
import ScriptEditor from "./ScriptEditor.jsx";

const DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
const LABEL = { sun: "Sunday", mon: "Monday", tue: "Tuesday", wed: "Wednesday", thu: "Thursday", fri: "Friday", sat: "Saturday" };
const PRESETS = [
  ["Every day", ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]],
  ["Mon–Fri", ["mon", "tue", "wed", "thu", "fri"]],
  ["Mon–Sat", ["mon", "tue", "wed", "thu", "fri", "sat"]],
  ["Weekend", ["sat", "sun"]],
];
const NEW_WINDOW = { days: ["mon", "tue", "wed", "thu", "fri"], start: "06:00", end: "07:00" };
const EMPTY = { id: null, name: "", host: "", description: "", enabled: true, voice: "", rj_user_id: "", music_folder: "",
  talk_every_n_songs: "", script_emotion: "", schedule: [NEW_WINDOW] };
const todayKey = () => DAYS[new Date().getDay()];

/** "18:00" -> "06:00 PM" (the station page's format). */
function ampm(hhmm) {
  const [h, m] = hhmm.split(":").map(Number);
  return `${String(h % 12 || 12).padStart(2, "0")}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
}

/** Cards for one day: every window of every program that runs that day, by start time. */
function dayItems(programs, day) {
  const out = [];
  for (const p of programs) {
    p.schedule.forEach((w, i) => { if (w.days.includes(day)) out.push({ p, w, key: `${p.id}-${i}` }); });
  }
  return out.sort((a, b) => a.w.start.localeCompare(b.w.start) || a.w.end.localeCompare(b.w.end));
}

export default function ProgramsTab({ active }) {
  const { api, flash, can } = useAdmin();
  const act = useAct();
  const [data, setData] = useState(null);
  const [live, setLive] = useState(null);
  const [day, setDay] = useState(todayKey);
  const [form, setForm] = useState(null);           // null = closed; {id: null} = new; {id} = edit
  const [busy, setBusy] = useState(false);
  const [scriptFor, setScriptFor] = useState(null);   // program whose AI RJ script is open
  const editable = can("content.edit");

  const load = async () => {
    setData(await api("/api/admin/programs"));
    publicApi("/api/schedule?view=now").then((s) => setLive(s.now ? { ...s.now, today: s.today } : null), () => setLive(null));
  };
  useTabLoader(active, load, 60000);

  const openNew = () => setForm({ ...EMPTY, schedule: [{ ...NEW_WINDOW, days: [day] }] });
  const openEdit = (p) => setForm({ id: p.id, name: p.name, host: p.host, description: p.description,
    enabled: p.enabled, voice: p.voice || "", rj_user_id: p.rj_user_id || "", music_folder: p.music_folder || "",
    talk_every_n_songs: p.talk_every_n_songs || "", script_emotion: p.script_emotion || "",
    schedule: p.schedule.map((w) => ({ ...w, days: [...w.days] })) });

  const setWin = (i, patch) => setForm((f) => ({ ...f, schedule: f.schedule.map((w, j) => (j === i ? { ...w, ...patch } : w)) }));
  const toggleDay = (i, d) => setForm((f) => ({
    ...f, schedule: f.schedule.map((w, j) => (j !== i ? w
      : { ...w, days: w.days.includes(d) ? w.days.filter((x) => x !== d) : [...w.days, d] })),
  }));

  const save = act(async (e) => {
    e.preventDefault();
    if (form.schedule.some((w) => !w.days.length)) throw new Error("Pick at least one day for every time slot.");
    const body = { name: form.name, host: form.host, description: form.description, enabled: form.enabled,
      schedule: form.schedule, ...(form.voice ? { voice: form.voice } : {}),
      rj_user_id: form.rj_user_id ? Number(form.rj_user_id) : null, music_folder: form.music_folder || "",
      talk_every_n_songs: form.talk_every_n_songs ? Number(form.talk_every_n_songs) : null,
      script_emotion: form.script_emotion || "" };
    setBusy(true);
    try {
      const r = form.id
        ? await api(`/api/admin/programs/${encodeURIComponent(form.id)}`, { method: "PUT", json: body })
        : await api("/api/admin/programs", { method: "POST", json: body });
      setForm(null);
      await load();
      const warn = (r.overlaps || []).length ? ` Note: ${r.overlaps.join("; ")}` : "";
      flash((form.id ? "Program updated." : "Program added.") + warn, !!warn);
    } finally {
      setBusy(false);
    }
  });

  const remove = (p) => act(async () => {
    if (!confirm(`Delete "${p.name}" from the schedule on every day it runs?`)) return false;
    await api(`/api/admin/programs/${encodeURIComponent(p.id)}`, { method: "DELETE" });
    if (form && form.id === p.id) setForm(null);
    await load();
  }, "Program deleted");

  const items = data ? dayItems(data.programs, day) : [];
  const isLive = (p, w) => live && live.id === p.id && live.start === w.start && day === live.today;

  return (
    <>
      <div className="panel">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h2 style={{ margin: 0 }}>Program schedule</h2>
          <div className="row">
            {data && data.timezone ? <small className="muted">Times in {data.timezone}</small> : null}
            {editable ? <button className="primary" onClick={openNew}>Add program</button> : null}
          </div>
        </div>
        <div className="day-tabs" role="tablist" aria-label="Day of the week">
          {DAYS.map((d) => (
            <button key={d} role="tab" aria-selected={d === day} onClick={() => setDay(d)}>{LABEL[d]}</button>
          ))}
        </div>
        {data && data.overlaps.length ? (
          <details className="overlaps">
            <summary><span className="chip warn">{data.overlaps.length} overlap{data.overlaps.length > 1 ? "s" : ""}</span>{" "}
              <small className="muted">Allowed; on air the program listed first wins.</small></summary>
            <ul>{data.overlaps.map((o) => <li key={o}><small>{o}</small></li>)}</ul>
          </details>
        ) : null}
        <div className="prog-grid" id="programs">
          {data && !items.length ? <p className="empty muted">No programs on {LABEL[day]}.</p> : null}
          {items.map(({ p, w, key }) => (
            <div key={key} className={"prog-card" + (p.enabled ? "" : " off") + (isLive(p, w) ? " is-live" : "")}>
              {isLive(p, w) ? <span className="chip live-chip">● LIVE</span> : null}
              <div className="prog-time">{ampm(w.start)} - {ampm(w.end)}</div>
              <div className="prog-name">{p.name}</div>
              {p.host ? <div className="prog-host">{p.host}</div> : null}
              {p.music_folder ? <span className="chip">♪ {p.music_folder}</span> : null}
              {!p.enabled ? <span className="chip">disabled</span> : null}
              {editable ? (
                <div className="row prog-actions">
                  <button onClick={() => openEdit(p)}>Edit</button>
                  <button onClick={() => { setForm(null); setScriptFor(p); }}>Script</button>
                  <button className="danger" onClick={remove(p)}>Delete</button>
                </div>
              ) : null}
            </div>
          ))}
        </div>
        {data && data.fallback ? (
          <small className="muted">Hours with no program play <b>{data.fallback.name}</b> (not listed on the schedule).</small>
        ) : null}
      </div>

      {form ? (
        <form className="panel stack" style={{ marginTop: 16 }} onSubmit={save} id="program-form">
          <h2>{form.id ? `Edit "${form.name}"` : "Add a program"}</h2>
          <div className="form-grid">
            <div><label htmlFor="pg-name">Program name</label>
              <input id="pg-name" required maxLength={120} value={form.name}
                onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} /></div>
            <div><label htmlFor="pg-host">RJ / host (optional)</label>
              <input id="pg-host" maxLength={80} value={form.host} placeholder="RJ JANET"
                onChange={(e) => setForm((f) => ({ ...f, host: e.target.value }))} /></div>
            <div><label htmlFor="pg-rj">RJ account (On air console)</label>
              <select id="pg-rj" value={form.rj_user_id} onChange={(e) => setForm((f) => ({ ...f, rj_user_id: e.target.value }))}>
                <option value="">(none: admins only)</option>
                {((data && data.rj_users) || []).map((u) => <option key={u.id} value={u.id}>{u.name} ({u.email})</option>)}
              </select></div>
            <div><label htmlFor="pg-folder">Music folder (random songs for the hour)</label>
              <select id="pg-folder" value={form.music_folder} onChange={(e) => setForm((f) => ({ ...f, music_folder: e.target.value }))}>
                <option value="">(none: only songs picked in On air)</option>
                {((data && data.music_folders) || []).map((m) => <option key={m.folder} value={m.folder}>{m.folder} ({m.songs} songs)</option>)}
              </select></div>
            <div><label htmlFor="pg-every">AI RJ talks every N songs</label>
              <input id="pg-every" type="number" min={1} max={20} placeholder="3" value={form.talk_every_n_songs}
                onChange={(e) => setForm((f) => ({ ...f, talk_every_n_songs: e.target.value }))} /></div>
            <div><label htmlFor="pg-emotion">AI RJ emotion</label>
              <select id="pg-emotion" value={form.script_emotion} onChange={(e) => setForm((f) => ({ ...f, script_emotion: e.target.value }))}>
                <option value="">(default: warm)</option>
                <option value="warm">Warm</option><option value="excited">Excited</option>
                <option value="calm">Calm</option><option value="playful">Playful</option>
              </select></div>
            <div><label htmlFor="pg-voice">AI voice</label>
              <select id="pg-voice" value={form.voice} onChange={(e) => setForm((f) => ({ ...f, voice: e.target.value }))}>
                <option value="">{form.id ? "(keep current)" : "(default: nila_ta)"}</option>
                {((data && data.voices) || []).map((v) => <option key={v} value={v}>{v}</option>)}
              </select></div>
          </div>
          <div><label htmlFor="pg-desc">Description (optional)</label>
            <textarea id="pg-desc" rows={2} maxLength={500} value={form.description}
              onChange={(e) => setForm((f) => ({ ...f, description: e.target.value }))} /></div>

          <h3 style={{ margin: "8px 0 0" }}>Time slots</h3>
          {form.schedule.map((w, i) => (
            <fieldset key={i} className="window">
              <legend>Slot {i + 1}</legend>
              <div className="row">
                {DAYS.map((d) => (
                  <label key={d} className="check day-check">
                    <input type="checkbox" checked={w.days.includes(d)} onChange={() => toggleDay(i, d)} />
                    <span>{LABEL[d].slice(0, 3)}</span></label>
                ))}
              </div>
              <div className="row">
                {PRESETS.map(([label, days]) => (
                  <button type="button" key={label} onClick={() => setWin(i, { days: [...days] })}>{label}</button>
                ))}
              </div>
              <div className="row">
                <label>Start <input type="time" required value={w.start} onChange={(e) => setWin(i, { start: e.target.value })} /></label>
                <label>End <input type="time" required value={w.end} onChange={(e) => setWin(i, { end: e.target.value })} /></label>
                {w.end <= w.start ? <small className="muted">ends the next day</small> : null}
                {form.schedule.length > 1 ? (
                  <button type="button" className="danger"
                    onClick={() => setForm((f) => ({ ...f, schedule: f.schedule.filter((_, j) => j !== i) }))}>Remove slot</button>
                ) : null}
              </div>
            </fieldset>
          ))}
          <div className="row">
            <button type="button" onClick={() => setForm((f) => ({ ...f, schedule: [...f.schedule, { ...NEW_WINDOW, days: [day] }] }))}>
              Add another time slot</button>
          </div>
          <label className="check"><input type="checkbox" checked={form.enabled}
            onChange={(e) => setForm((f) => ({ ...f, enabled: e.target.checked }))} />
            <span>Enabled (on air and on the public schedule)</span></label>
          <div className="row">
            <button className="primary" type="submit" disabled={busy}>{form.id ? "Save changes" : "Add program"}</button>
            <button type="button" onClick={() => setForm(null)}>Cancel</button>
          </div>
        </form>
      ) : null}
      {scriptFor ? <ScriptEditor key={scriptFor.id} program={scriptFor} onClose={() => setScriptFor(null)} /> : null}
    </>
  );
}
