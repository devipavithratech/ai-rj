/* Content editor (ENG-061/111): programs, personas, voices, sponsors, clocks, guardrails; pronunciation (AIRJ-132). */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import LexiconEditor from "./LexiconEditor.jsx";
import PersonaVersions from "./PersonaVersions.jsx";

function ValidationResult({ r }) {
  if (!r) return null;
  const warnings = r.warnings || [];
  return (
    <>
      {r.ok === false
        ? <div className="notice bad"><b>Not valid:</b><ul>{(r.errors || []).map((x, i) => <li key={i}>{x}</li>)}</ul></div>
        : <div className="notice ok">Valid.</div>}
      {warnings.length ? <div className="notice" style={{ marginTop: 8 }}><b>Existing warnings:</b>
        <ul>{warnings.map((x, i) => <li key={i}>{x}</li>)}</ul></div> : null}
    </>
  );
}

export default function ContentTab({ active }) {
  const { api, flash, can } = useAdmin();
  const canEdit = can("content.edit");
  const act = useAct();
  const [listing, setListing] = useState(null);
  const [openFile, setOpenFile] = useState(null);
  const [text, setText] = useState("");
  const [result, setResult] = useState(null);
  const [history, setHistory] = useState(null);
  const [saved, setSaved] = useState(0);

  const load = async () => setListing(await api("/api/admin/content"));
  useTabLoader(active, load);

  const open = (path) => act(async () => {
    const f = await api("/api/admin/content/file?path=" + encodeURIComponent(path));
    setOpenFile(f.path); setText(f.content); setResult(null); setHistory(null);
    const ed = document.getElementById("file-name");
    if (ed && ed.scrollIntoView) ed.scrollIntoView({ block: "start", behavior: "smooth" });
  })();
  const validate = act(async () => {
    if (!openFile) return;
    setResult(await api("/api/admin/content/validate?path=" + encodeURIComponent(openFile), { method: "POST", json: { content: text } }));
  });
  const save = async () => {
    if (!openFile) return;
    try {
      const r = await api("/api/admin/content/file?path=" + encodeURIComponent(openFile), { method: "PUT", json: { content: text } });
      setResult({ ok: true, warnings: r.warnings });
      flash(`Saved ${r.saved}${r.backup ? " (backup " + r.backup + ")" : ""}; the station reloads content shortly`);
      act(load)();
      setSaved((n) => n + 1);
    } catch (e) {
      if (e.body && e.body.detail && e.body.detail.errors) setResult(e.body.detail);
      else if (e.message !== "unauthorised") flash(e.message, true);
    }
  };
  const showHistory = act(async () => {
    if (!openFile) return;
    setHistory(await api("/api/admin/content/history?path=" + encodeURIComponent(openFile)));
  });
  const loadVersion = (name) => act(async () => {
    const f = await api("/api/admin/content/history/" + encodeURIComponent(name));
    setText(f.content);
  }, "Loaded - review, then Save to restore it");

  const problems = (listing && listing.problems) || [];
  const files = (listing && listing.files) || [];

  return (
    <>
      <div id="content-problems">
        {problems.length ? <div className="notice bad" style={{ marginBottom: 12 }}><b>Content problems:</b>
          <ul>{problems.map((p, i) => <li key={i}>{p}</li>)}</ul></div> : null}
      </div>
      <PersonaVersions active={active} onEdit={open} reloadKey={saved} />
      <LexiconEditor active={active} />
      <div className="editor">
        <div className="panel files" id="files">
          {listing && (files.length
            ? files.map((f) => <button key={f.path} className={f.path === openFile ? "sel" : ""} onClick={() => open(f.path)}>{f.path}</button>)
            : <p className="empty">No content files.</p>)}
        </div>
        <div className="panel stack">
          <div className="row"><b id="file-name" className="grow">{openFile || "Pick a file"}</b>
            <button id="file-history" onClick={showHistory}>History</button>
            <button id="file-validate" onClick={validate}>Validate</button>
            {canEdit ? <button id="file-save" className="primary" disabled={!openFile} onClick={save}>Save</button>
              : <span className="chip">read only</span>}</div>
          <textarea id="file-text" className="code" spellCheck={false} aria-label="File content" disabled={!openFile}
            readOnly={!canEdit}
            value={text} onChange={(e) => setText(e.target.value)} />
          <div id="file-msg"><ValidationResult r={result} /></div>
          <div id="file-hist">
            {history && (history.length ? <>
              <h3>Earlier versions</h3>
              {history.map((x) => (
                <div className="row" key={x.name}><code className="grow">{x.name}</code>
                  <button onClick={loadVersion(x.name)}>Load into editor</button></div>
              ))}
            </> : <p className="empty">No earlier versions.</p>)}
          </div>
        </div>
      </div>
    </>
  );
}
