/* Library upload (ENG-061): drop or pick audio files, enter metadata + licence, then
   POST /api/admin/library/upload (multipart). The API saves the file into MUSIC_DIR/uploads, writes the
   sidecar and analyses it in the background (orchestrator/ingest.py); the table shows the status. */
import { useRef, useState } from "react";
import { useAdmin } from "../AdminContext.js";
import { API, authHeaders } from "../../lib/api.js";

const EMPTY = { title: "", artist: "", album: "", year: "", language: "", mood: "", genre: "", licence: "",
  licence_expires: "", allow_unlicensed: false };
const ACCEPT = ".mp3,.wav,.flac,.ogg,.m4a,audio/*";

/** XHR (not fetch) so the operator sees upload progress for large files. */
function send(form, auth, onProgress) {
  return new Promise((ok, fail) => {
    const x = new XMLHttpRequest();
    x.open("POST", API + "/api/admin/library/upload");
    x.withCredentials = true;                        // session cookie (also when ?api= points elsewhere)
    for (const [k, v] of Object.entries(authHeaders(auth))) x.setRequestHeader(k, v);
    x.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    x.onload = () => {
      let body = null;
      try { body = JSON.parse(x.responseText); } catch { /* not json */ }
      if (x.status >= 200 && x.status < 300) ok(body);
      else fail(Object.assign(new Error((body && (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail))) || x.statusText || "upload failed"), { status: x.status }));
    };
    x.onerror = () => fail(new Error("network error"));
    x.send(form);
  });
}

export default function LibraryUpload({ onUploaded }) {
  const { flash, getAuth } = useAdmin();
  const [files, setFiles] = useState([]);
  const [meta, setMeta] = useState(EMPTY);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(null);           // {name, progress}
  const pick = useRef(null);
  const one = files.length === 1;

  const field = (k, props = {}) => ({
    id: "up-" + k, value: meta[k], onChange: (e) => setMeta((m) => ({ ...m, [k]: e.target.value })), ...props,
  });

  async function submit(e) {
    e.preventDefault();
    if (!files.length) { flash("Choose or drop an audio file first.", true); return; }
    if (!meta.licence.trim() && !meta.allow_unlicensed &&
      !confirm("No licence reference: the track is stored but never scheduled until a licence is added. Upload anyway?")) return;
    let done = 0;
    for (const f of files) {
      const form = new FormData();
      form.append("file", f, f.name);
      for (const [k, v] of Object.entries(meta)) {
        if (!one && (k === "title")) continue;          // several files: titles come from the file names
        form.append(k, typeof v === "boolean" ? String(v) : v.trim());
      }
      setBusy({ name: f.name, progress: 0 });
      try {
        const r = await send(form, getAuth(), (p) => setBusy({ name: f.name, progress: p }));
        done += 1;
        flash(`Uploaded ${r.file}: analysing…${r.active ? "" : " (inactive until it has a licence)"}`);
      } catch (err) {
        if (err.status === 401) { flash("Session expired: sign in again.", true); break; }
        flash(`${f.name}: ${err.message}`, true);
      }
    }
    setBusy(null);
    if (done) { setFiles([]); setMeta(EMPTY); if (pick.current) pick.current.value = ""; onUploaded(); }
  }

  const drop = (e) => {
    e.preventDefault(); setOver(false);
    const list = [...e.dataTransfer.files].filter((f) => /^audio\//.test(f.type) || /\.(mp3|wav|flac|ogg|m4a)$/i.test(f.name));
    if (list.length) setFiles(list); else flash("Only audio files (mp3, wav, flac, ogg, m4a).", true);
  };

  return (
    <form id="upload-form" className="panel stack" onSubmit={submit}>
      <h2>Upload tracks</h2>
      <div id="drop-zone" className={"dropzone" + (over ? " over" : "")} role="button" tabIndex={0}
        onClick={() => pick.current && pick.current.click()}
        onKeyDown={(e) => { if ((e.key === "Enter" || e.key === " ") && pick.current) { e.preventDefault(); pick.current.click(); } }}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={drop}>
        {files.length ? <b>{files.map((f) => f.name).join(", ")}</b> : <span>Drop audio files here, or click to choose (mp3, wav, flac, ogg, m4a)</span>}
        <input ref={pick} id="up-file" type="file" accept={ACCEPT} multiple hidden onChange={(e) => setFiles([...e.target.files])} />
      </div>
      <div className="form-grid">
        <div><label htmlFor="up-title">Title{one ? "" : " (single file only)"}</label><input {...field("title", { maxLength: 200, disabled: files.length > 1 })} placeholder="from the file name" /></div>
        <div><label htmlFor="up-artist">Artist</label><input {...field("artist", { maxLength: 200 })} /></div>
        <div><label htmlFor="up-album">Album</label><input {...field("album", { maxLength: 200 })} /></div>
        <div><label htmlFor="up-year">Year</label><input {...field("year", { inputMode: "numeric", maxLength: 4 })} /></div>
        <div><label htmlFor="up-language">Language</label><input {...field("language", { maxLength: 16 })} placeholder="en" /></div>
        <div><label htmlFor="up-mood">Mood</label><input {...field("mood", { maxLength: 32 })} placeholder="upbeat" /></div>
        <div><label htmlFor="up-genre">Genres (comma separated)</label><input {...field("genre", { maxLength: 200 })} /></div>
        <div><label htmlFor="up-licence">Licence reference</label><input {...field("licence", { maxLength: 200 })} placeholder="e.g. PPL-2026-0042 or CC-BY-4.0" /></div>
        <div><label htmlFor="up-licence_expires">Licence expires</label><input type="date" {...field("licence_expires")} /></div>
      </div>
      <label className="check"><input type="checkbox" id="up-unlicensed" checked={meta.allow_unlicensed}
        onChange={(e) => setMeta((m) => ({ ...m, allow_unlicensed: e.target.checked }))} />
        <span>Schedule even without a licence reference (royalty-free / own material)</span></label>
      <div className="row">
        <button id="up-submit" className="primary" type="submit" disabled={!!busy || !files.length}>Upload</button>
        {busy ? <span className="grow"><small>{busy.name}: {Math.round(busy.progress * 100)}%</small>
          <span className="meter" style={{ display: "block" }}><i style={{ width: Math.round(busy.progress * 100) + "%" }} /></span></span> : null}
      </div>
    </form>
  );
}
