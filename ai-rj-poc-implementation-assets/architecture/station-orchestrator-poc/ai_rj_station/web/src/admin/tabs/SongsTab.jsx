/* Songs (admins and RJs): the song library with search and folder filter.
   - "Scan folder": import the station's songs folder (MUSIC_HOST_DIR in .env, sub-folders = moods) - the
     admin's default songs.
   - "Scan local folder": pick a folder on YOUR computer (browser folder picker); its audio files are uploaded
     to the station (data/music_uploads/<you>/<mood>/, the folder holding each file is its mood) and imported
     the same way. A web page cannot read a local folder by path, so the files are sent from the browser.
   GET /api/admin/songs (songs.view), POST /api/admin/onair/scan, /songs/upload, /songs/scan-uploads (songs.upload). */
import { useMemo, useRef, useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { StackTable } from "../components.jsx";

const AUDIO = /\.(mp3|m4a|aac|flac|wav|ogg|opus)$/i;
const fmtDur = (s) => (s ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}` : "-");

export default function SongsTab({ active }) {
  const { api, flash, can } = useAdmin();
  const act = useAct();
  const [data, setData] = useState(null);
  const [folder, setFolder] = useState("");
  const [source, setSource] = useState("");
  const [q, setQ] = useState("");
  const [progress, setProgress] = useState("");
  const picker = useRef(null);
  const canAdd = can("songs.upload");
  const load = async () => setData(await api("/api/admin/songs"));
  useTabLoader(active, load);

  const scan = act(async () => {
    const r = await api("/api/admin/onair/scan", { method: "POST" });
    await load();
    flash(`Station folder scanned: ${r.found} songs (${r.added} new, ${r.deactivated} gone).`);
  });

  const uploadFolder = act(async (e) => {
    const files = [...(e.target.files || [])].filter((f) => AUDIO.test(f.name));
    e.target.value = "";                                  // allow picking the same folder again
    if (!files.length) throw new Error("No audio files (mp3, m4a, aac, flac, wav, ogg, opus) in that folder.");
    let done = 0, failed = 0;
    try {
      for (const f of files) {
        setProgress(`Uploading ${done + failed + 1} of ${files.length}: ${f.name}`);
        const fd = new FormData();
        fd.append("file", f, f.name);
        fd.append("relpath", f.webkitRelativePath || f.name);
        try {
          await api("/api/admin/songs/upload", { method: "POST", body: fd });
          done += 1;
        } catch (err) {
          if (err.message === "unauthorised") throw err;
          failed += 1;
        }
      }
      setProgress("Importing...");
      const r = await api("/api/admin/songs/scan-uploads", { method: "POST" });
      await load();
      flash(`Local folder: ${done} uploaded${failed ? `, ${failed} failed` : ""}; ${r.added} new songs imported.`, !!failed);
    } finally {
      setProgress("");
    }
  });

  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return ((data && data.songs) || []).filter((s) => (!folder || s.folder === folder)
      && (!source || s.source === source)
      && (!needle || s.title.toLowerCase().includes(needle) || (s.artist || "").toLowerCase().includes(needle)));
  }, [data, folder, source, q]);

  return (
    <div className="panel">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2 style={{ margin: 0 }}>Songs</h2>
        {canAdd ? (
          <div className="row">
            <button onClick={scan} disabled={!!progress} title="Import the station's songs folder (MUSIC_HOST_DIR)">Scan folder</button>
            <button className="primary" onClick={() => picker.current && picker.current.click()} disabled={!!progress}
              title="Pick a folder on your computer; its songs are uploaded and imported">Scan local folder</button>
            <input ref={picker} type="file" multiple hidden webkitdirectory="" directory="" onChange={uploadFolder}
              aria-label="Pick a local songs folder" />
          </div>
        ) : null}
      </div>
      {progress ? <p className="chip warn" role="status" style={{ margin: "8px 0" }}>{progress}</p> : null}
      {data ? <p className="muted" style={{ margin: "6px 0" }}><small>Station folder: <code>{data.music_dir}</code> (MUSIC_HOST_DIR in .env).
        {" "}{(data.folders || []).map((f) => `${f.folder}: ${f.songs}`).join(" · ") || "no songs yet"}.
        {canAdd ? " Scan local folder: pick a folder on your computer - sub-folders (Love, Hits, ...) become the mood folders." : ""}</small></p> : null}
      <div className="row" style={{ margin: "10px 0" }}>
        <input type="search" className="grow" placeholder="Search title or artist" value={q} aria-label="Search songs"
          onChange={(e) => setQ(e.target.value)} />
        <select value={folder} onChange={(e) => setFolder(e.target.value)} aria-label="Mood folder" style={{ width: "auto" }}>
          <option value="">All folders</option>
          {((data && data.folders) || []).map((f) => <option key={f.folder} value={f.folder}>{f.folder} ({f.songs})</option>)}
        </select>
        <select value={source} onChange={(e) => setSource(e.target.value)} aria-label="Source" style={{ width: "auto" }}>
          <option value="">All sources</option>
          <option value="default">Station folder</option>
          <option value="uploaded">Uploaded</option>
        </select>
      </div>
      <div className="scroll-x"><StackTable>
        <thead><tr><th>Title</th><th>Artist</th><th>Folder</th><th>Length</th><th>Source</th><th>Used in</th></tr></thead>
        <tbody>
          {data && !rows.length ? <tr><td className="empty" colSpan={6}>No songs match.</td></tr> : null}
          {rows.map((s) => (
            <tr key={s.id}><td><b>{s.title}</b></td><td>{s.artist}</td><td><span className="chip">{s.folder}</span></td>
              <td>{fmtDur(s.duration_s)}</td>
              <td><small>{s.source === "uploaded" ? `Uploaded by ${s.added_by}` : "Station folder"}</small></td>
              <td><small>{(s.used_in || []).join(", ") || "-"}</small></td></tr>
          ))}
        </tbody>
      </StackTable></div>
      <small className="muted">{rows.length} of {(data && data.songs.length) || 0} songs</small>
    </div>
  );
}
