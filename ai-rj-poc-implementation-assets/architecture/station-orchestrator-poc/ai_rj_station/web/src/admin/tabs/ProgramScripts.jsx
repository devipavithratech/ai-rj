/* AI RJ per program and its talk-script customization (GET /api/admin/program-scripts, script.edit).
   Shown at the top of Script review for admins, and as the "Program scripts" tab for an RJ (who sees
   only the programs assigned to them). "Script" opens the editor (guidance, tone, language, preview). */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import ScriptEditor from "./ScriptEditor.jsx";
import ScriptsOverview from "./ScriptsOverview.jsx";
import { StackTable } from "../components.jsx";

const DAY = { mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat", sun: "Sun" };
const SOURCE = { program: "own script", "rj-default": "RJ's default script", default: "station default script",
  "built-in": "built-in script" };

export function slotText(slots) {
  return (slots || []).map((w) => {
    const d = w.days.length === 7 ? "Every day" : w.days.join(",") === "mon,tue,wed,thu,fri" ? "Mon-Fri"
      : w.days.map((x) => DAY[x] || x).join(", ");
    return `${d} ${w.start}-${w.end}`;
  }).join("; ");
}

const VIEWS = [["edit", "Generate & edit scripts"], ["list", "Program scripts list"]];

/** Two tabs: "Generate & edit scripts" (the table, the editor and `children`, e.g. Script review's generated
    segments) and "Program scripts list" (every program's saved / default scripts with their text). */
export default function ProgramScripts({ active, title = "AI RJ and script per program", children = null }) {
  const { api, can } = useAdmin();
  const act = useAct();
  const [data, setData] = useState(null);
  const [open, setOpen] = useState(null);
  const [view, setView] = useState("edit");
  const load = async () => setData(await api("/api/admin/program-scripts"));
  useTabLoader(active, load);
  const editable = can("script.edit");

  const setAirj = (p, persona) => act(async () => {
    const r = await api(`/api/admin/programs/${encodeURIComponent(p.id)}/airj`, { method: "PUT", json: { persona } });
    await load();
    return r;
  }, `AI RJ updated for ${p.name}`)();

  const tabs = (
    <div className="day-tabs brand-tabs script-views" role="tablist" aria-label="Scripts view">
      {VIEWS.map(([v, label]) => (
        <button type="button" key={v} role="tab" id={`sv-${v}`} aria-selected={view === v} aria-controls={`sv-panel-${v}`}
          onClick={() => setView(v)}>{label}</button>
      ))}
    </div>
  );
  if (view === "list") {
    return (
      <>
        {tabs}
        <div role="tabpanel" id="sv-panel-list" aria-labelledby="sv-list">
          {data ? <ScriptsOverview data={data} onOpen={editable ? (p) => { setOpen(p); setView("edit");
            window.scrollTo({ top: 0, behavior: "smooth" }); } : null} /> : <p className="muted">Loading scripts...</p>}
        </div>
      </>
    );
  }
  return (
    <>
    {tabs}
    <div role="tabpanel" id="sv-panel-edit" aria-labelledby="sv-edit">
    <div className="panel" style={{ marginBottom: 16 }}>
      <h2>{title}</h2>
      <p className="muted" style={{ marginTop: 0 }}><small>When a program starts, its AI RJ talks for 1-2 minutes following
        the program's script, and again between songs. Edit the script to change what the AI RJ talks about.</small></p>
      <div className="scroll-x"><StackTable>
        <thead><tr><th>Program</th><th>Time</th><th>AI RJ (voice)</th><th>Music</th><th>Script</th><th /></tr></thead>
        <tbody>
          {data && !data.programs.length ? <tr><td className="empty" colSpan={6}>No programs assigned to you.</td></tr> : null}
          {data && data.programs.map((p) => (
            <tr key={p.id}>
              <td><b>{p.name}</b>{p.host ? <small className="h-sub">{p.host}</small> : null}</td>
              <td><small>{slotText(p.slots)}</small></td>
              <td>
                {editable && data.personas && data.personas.length ? (
                  <select aria-label={`AI RJ for ${p.name}`} value={p.persona || ""} style={{ width: "auto", minWidth: 130 }}
                    onChange={(e) => setAirj(p, e.target.value)}>
                    {data.personas.map((a) => (
                      <option key={a.id} value={a.id}>{a.name}{a.gender ? ` (${a.gender})` : ""}</option>
                    ))}
                  </select>
                ) : p.ai_rj}
                <small className="h-sub">voice: {p.voice}</small></td>
              <td><small>{p.music_folder ? `${p.music_folder} folder, talk every ${p.talk_every_n_songs || 3} songs` : "default song pool"}</small></td>
              <td>{["intro", "link", "outro"].map((k) => {
                const src = (p.script_sources || {})[k] || (k === "intro" ? p.script_source : "built-in");
                return <span key={k} className={"chip" + (src === "program" || src === "rj-default" ? " ok" : "")}
                  title={SOURCE[src] || src}>{k}{src === "program" ? " ✓" : src === "rj-default" ? " (RJ default)" : ""}</span>;
              })}
                <small className="h-sub">{p.tone} · {p.emotion || "warm"} · {p.language_style}</small></td>
              <td><button onClick={() => setOpen(p)}>Script</button></td>
            </tr>
          ))}
        </tbody>
      </StackTable></div>
      {open ? <ScriptEditor key={open.id} program={open} onClose={() => { setOpen(null); load(); }} /> : null}
    </div>
    {children}
    </div>
    </>
  );
}
