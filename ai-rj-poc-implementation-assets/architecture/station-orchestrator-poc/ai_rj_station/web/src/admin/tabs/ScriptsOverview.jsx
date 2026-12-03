/* Every program with the scripts its AI RJ actually uses (intro, talks after songs, thank-you): where each comes
   from (its own, the RJ's default, the station default or the built-in one), how it airs (word for word or AI
   guidance), how many talks, about how long, and the full text. Plus the station default scripts.
   Data: GET /api/admin/program-scripts (programs[].scripts, defaults). */
import { useState } from "react";
import { slotText } from "./ProgramScripts.jsx";

const KIND = { intro: "Intro", link: "Talks after songs", outro: "Thank-you / outro" };
const SOURCE = { program: ["Own script", "ok"], "rj-default": ["RJ's default", "ok"], default: ["Station default", ""],
  "built-in": ["Built-in", "warn"] };
const FILTERS = [["all", "All programs"], ["own", "Has its own scripts"], ["default", "Uses a default"],
  ["builtin", "Uses the built-in text"]];

function ScriptCell({ k, sc }) {
  const [label, tone] = SOURCE[sc.source] || [sc.source, ""];
  return (
    <div className="ov-script">
      <div className="row" style={{ gap: 6 }}>
        <b>{KIND[k]}</b>
        <span className={`chip ${tone}`}>{label}</span>
        <span className="chip">{sc.read_as_written ? "word for word" : "AI guidance"}</span>
      </div>
      <small className="muted">
        {sc.read_as_written && k === "link" ? `${sc.talks} talk${sc.talks === 1 ? "" : "s"}, read in order after songs · ` : ""}
        {sc.seconds_each ? `about ${sc.seconds_each} s${sc.talks > 1 ? " each" : ""} · ` : ""}
        {sc.updated_at ? `saved ${sc.updated_at.slice(0, 16).replace("T", " ")}${sc.updated_by ? ` by ${sc.updated_by}` : ""}` : "never edited"}
      </small>
      <details>
        <summary>Show the text</summary>
        {sc.parts ? (
          <ol className="ov-parts">{sc.parts.map((p, i) => <li key={i}><div className="script">{p}</div></li>)}</ol>
        ) : <div className="script" style={{ whiteSpace: "pre-wrap" }}>{sc.text}</div>}
      </details>
    </div>
  );
}

export default function ScriptsOverview({ data, onOpen }) {
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState("all");
  if (!data || !data.programs) return null;
  const srcs = (p) => ["intro", "link", "outro"].map((k) => (p.scripts && p.scripts[k] ? p.scripts[k].source : "built-in"));
  const shown = data.programs.filter((p) => {
    if (q && !`${p.name} ${p.host || ""} ${p.id}`.toLowerCase().includes(q.toLowerCase())) return false;
    const s = srcs(p);
    if (filter === "own") return s.some((x) => x === "program" || x === "rj-default");
    if (filter === "default") return s.includes("default");
    if (filter === "builtin") return s.includes("built-in");
    return true;
  });
  const own = data.programs.filter((p) => srcs(p).includes("program")).length;

  return (
    <div className="panel stack" style={{ marginBottom: 16 }}>
      <h2 style={{ margin: 0 }}>Scripts by program</h2>
      <p className="muted" style={{ margin: 0 }}><small>What each program's AI RJ says: its own script when it has one, otherwise
        the RJ's default, then the station default, then the built-in text. {own} of {data.programs.length} programs
        have scripts of their own.</small></p>

      {data.defaults ? (
        <details className="card">
          <summary><b>Station default scripts</b> <small className="muted">(used by every program without its own script)</small></summary>
          <div className="ov-grid" style={{ marginTop: 8 }}>
            {["intro", "link", "outro"].map((k) => <ScriptCell key={k} k={k} sc={data.defaults[k]} />)}
          </div>
        </details>
      ) : null}

      <div className="row" style={{ gap: 8 }}>
        <input type="search" aria-label="Find a program" placeholder="Find a program" value={q}
          onChange={(e) => setQ(e.target.value)} style={{ maxWidth: 260 }} />
        <select aria-label="Show" value={filter} onChange={(e) => setFilter(e.target.value)} style={{ width: "auto" }}>
          {FILTERS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <small className="muted">{shown.length} shown</small>
      </div>

      {shown.length ? shown.map((p) => (
        <details key={p.id} className="card ov-program">
          <summary>
            <b>{p.name}</b> <small className="muted">{slotText(p.slots)}{p.host ? ` · ${p.host}` : ""} · {p.language_style}</small>{" "}
            {["intro", "link", "outro"].map((k, i) => {
              const [label, tone] = SOURCE[srcs(p)[i]] || ["", ""];
              return <span key={k} className={`chip ${tone}`} title={`${KIND[k]}: ${label}`}>{k}: {label}</span>;
            })}
          </summary>
          <div className="ov-grid" style={{ marginTop: 8 }}>
            {["intro", "link", "outro"].map((k) => (p.scripts && p.scripts[k]
              ? <ScriptCell key={k} k={k} sc={p.scripts[k]} /> : null))}
          </div>
          {onOpen ? <div className="row" style={{ marginTop: 8 }}><button type="button" onClick={() => onOpen(p)}>Edit scripts</button></div> : null}
        </details>
      )) : <p className="empty">No programs match.</p>}
    </div>
  );
}
