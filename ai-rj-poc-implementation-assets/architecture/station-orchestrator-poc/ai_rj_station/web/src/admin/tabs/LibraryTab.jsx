/* Library + clocks (ENG-061): upload, library table with analysis/licence status, clock preview and
   the drag-and-drop clock editor. */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { dur } from "../../lib/format.js";
import LibraryUpload from "./LibraryUpload.jsx";
import ClockEditor from "./ClockEditor.jsx";

const STATUS_CHIP = { done: "ok", analysing: "warn", "not analysed": "warn" };

const LICENCE_CHIP = { ok: "ok", expiring: "warn", expired: "bad", missing: "bad", invalid: "bad", unknown: "" };

export default function LibraryTab({ active }) {
  const { api, can } = useAdmin();
  const act = useAct();
  const [lib, setLib] = useState(null);
  const [clocks, setClocks] = useState(null);
  const [q, setQ] = useState("");

  const load = async () => {
    const [l, c] = await Promise.all([api("/api/admin/library"), api("/api/admin/clocks")]);
    setLib(l); setClocks(c);
  };
  useTabLoader(active, load);
  // While an upload is being analysed, refresh the table every 5 s so the status flips to "done".
  const analysing = ((lib && lib.tracks) || []).some((t) => t.analysis_status === "analysing");
  useTabLoader(active && analysing, async () => setLib(await api("/api/admin/library")), 5000);

  const needle = q.toLowerCase();
  const rows = ((lib && lib.tracks) || []).filter((t) => !needle || [t.title, t.artist, t.language, t.mood, t.genre].join(" ").toLowerCase().includes(needle));

  return (
    <>
      <div className="panel"><h2>Clocks</h2>
        <div id="clocks">
          {clocks ? <>
            {clocks.error ? <p className="notice bad">{clocks.error}</p> : null}
            {clocks.preview.length ? <p>Next slots in <b>{clocks.active}</b>:{" "}
              {clocks.preview.map((s, i) => <span key={i}><span className="chip">{s.kind}</span> </span>)}</p> : null}
            {clocks.files.schedule ? <details><summary><b>schedule</b> (daypart mapping)</summary>
              <pre>{JSON.stringify(clocks.files.schedule, null, 2)}</pre></details> : null}
            <p className="muted">Reorder, add and remove slots in the Clock editor below; the daypart mapping (clocks/schedule.yaml) is edited in the Content tab.</p>
          </> : null}
        </div>
      </div>
      {can("content.view") ? <ClockEditor clocks={clocks} onSaved={act(load)} /> : null}
      {can("library.manage") ? <LibraryUpload onUploaded={act(load)} /> : null}
      <div className="panel"><h2>Library <small id="lib-count">{lib ? `${lib.count} tracks (from ${lib.source})` : ""}</small></h2>
        <input id="lib-search" placeholder="Filter by title, artist, language..." style={{ marginBottom: 8 }} value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="scroll-x"><table>
          <thead><tr><th>Title</th><th>Artist</th><th>Lang</th><th>Mood</th><th>BPM</th>
            <th>Dur</th><th>Intro</th><th>Licence</th><th>Analysis</th></tr></thead>
          <tbody id="library">
            {lib && (rows.length ? rows.map((t, i) => (
              <tr key={t.id || t.path || i}><td>{t.title}</td><td>{t.artist}</td><td>{t.language}</td><td>{t.mood}</td>
                <td>{t.bpm ? Math.round(t.bpm) : ""}</td><td>{dur(t.duration_s)}</td><td>{t.intro_ms != null ? (t.intro_ms / 1000).toFixed(1) + "s" : ""}</td>
                <td><span className={"chip " + (LICENCE_CHIP[t.licence_status] || "")}>{t.licence_status}</span> <small>{t.licence_expires || ""}</small></td>
                <td><span className={"chip " + (STATUS_CHIP[t.analysis_status] || (String(t.analysis_status).startsWith("failed") ? "bad" : ""))}
                  title={t.analysis_status}>{String(t.analysis_status || (t.analysed ? "done" : "not analysed")).slice(0, 40)}</span>
                  {t.active === false ? <> <span className="chip">inactive</span></> : null}</td></tr>
            )) : <tr><td className="empty" colSpan={9}>No tracks.</td></tr>)}
          </tbody>
        </table></div>
      </div>
    </>
  );
}
