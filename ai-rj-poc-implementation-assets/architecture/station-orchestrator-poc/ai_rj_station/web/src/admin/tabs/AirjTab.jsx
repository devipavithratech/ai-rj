/* AI RJs: the AI hosts (personas) with name, gender, tone, languages, the voices their programs use and the
   programs they host. GET /api/admin/airjs (airj.view: every admin role and RJs).
   Per program (script.edit): choose its voice (PUT /programs/{id}/airj) and "Preview in this voice"
   (POST /programs/{id}/script/preview?kind=intro with voice_id), so a premium Tamil voice (Sarvam) can be
   compared with Edge before it goes on air (AIRJ-132). */
import { useEffect, useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { slotText } from "./ProgramScripts.jsx";

const PREVIEW_GUIDANCE = "Welcome listeners to {program_name} with {rj_name}; mention it is {time} on {day} and " +
  "invite them to stay with the show.";

function voiceLabel(v) {
  return `${v.id} - ${v.voice || "?"} (${v.language || "?"}, ${v.provider})${v.ready ? "" : " - needs SARVAM_API_KEY"}`;
}

/** One program: its voice picker, Save, and Preview in this voice (with the text and the engine that spoke). */
function ProgramVoice({ program, persona, voices, onSaved }) {
  const { api, can } = useAdmin();
  const act = useAct();
  const [voice, setVoice] = useState(program.voice || "");
  const [busy, setBusy] = useState("");
  const [preview, setPreview] = useState(null);
  const [audio, setAudio] = useState(null);
  useEffect(() => setVoice(program.voice || ""), [program.voice]);
  useEffect(() => () => { if (audio) URL.revokeObjectURL(audio); }, [audio]);
  if (!can("script.edit") || !voices.length) return null;
  const chosen = voices.find((v) => v.id === voice);
  const lang = (chosen && chosen.language) || "";
  const style = lang.toLowerCase().startsWith("ta") ? "tamil" : "english";

  const save = act(async () => {
    setBusy("Saving...");
    try {
      await api(`/api/admin/programs/${encodeURIComponent(program.id)}/airj`, { method: "PUT", json: { persona, voice } });
      onSaved();
    } finally { setBusy(""); }
  }, `Voice of ${program.name} set to ${voice}`);

  const listen = act(async () => {
    setBusy("Writing and voicing an intro (up to a minute)...");
    setPreview(null);
    if (audio) { URL.revokeObjectURL(audio); setAudio(null); }
    try {
      const r = await api(`/api/admin/programs/${encodeURIComponent(program.id)}/script/preview?kind=intro`, {
        method: "POST", json: { guidance: PREVIEW_GUIDANCE, language_style: style, voice: true, voice_id: voice } });
      setPreview(r);
      if (r.audio_url) setAudio(URL.createObjectURL(await (await api(r.audio_url)).blob()));
    } finally { setBusy(""); }
  });

  return (
    <div className="airj-voice">
      <label className="sr-only" htmlFor={`voice-${program.id}`}>Voice for {program.name}</label>
      <select id={`voice-${program.id}`} value={voice} onChange={(e) => setVoice(e.target.value)} disabled={!!busy}>
        {voices.map((v) => <option key={v.id} value={v.id}>{voiceLabel(v)}</option>)}
      </select>
      <button type="button" onClick={save} disabled={!!busy || voice === program.voice}>Save voice</button>
      <button type="button" onClick={listen} disabled={!!busy}>Preview in this voice</button>
      {busy ? <small className="muted" role="status">{busy}</small> : null}
      {chosen && !chosen.ready ? <small className="muted">No Sarvam key: the preview falls back to Edge.</small> : null}
      {preview ? (
        <div className="airj-preview">
          <p>{preview.text}</p>
          <small className="muted">Writer: {preview.llm || "-"} · voice engine: {preview.tts_engine || "-"}
            {preview.seconds ? ` · ${preview.seconds}s` : ""}</small>
          {audio ? <audio controls src={audio} /> : null}
        </div>
      ) : null}
    </div>
  );
}

export default function AirjTab({ active }) {
  const { api } = useAdmin();
  const [data, setData] = useState(null);
  const load = async () => setData(await api("/api/admin/airjs"));
  useTabLoader(active, load);

  return (
    <div className="airj-grid">
      {data && !data.airjs.length ? <div className="panel muted">No AI RJs defined (content/personas).</div> : null}
      {data && data.airjs.map((a) => (
        <div className="panel airj-card" key={a.id}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2 style={{ margin: 0 }}>{a.name}</h2>
            <span className="chip">AI voice</span>
          </div>
          {a.tagline ? <p className="muted" style={{ margin: "4px 0 8px" }}>{a.tagline}</p> : null}
          <dl className="airj-facts">
            <dt>Gender</dt><dd>{a.gender || "-"}</dd>
            <dt>Tone</dt><dd>{a.tone || "-"}</dd>
            <dt>Languages</dt><dd>{(a.languages || []).join(", ") || "-"}</dd>
            <dt>Voices</dt>
            <dd>{a.voices.length ? a.voices.map((v) => (
              <div key={v.id}><b>{v.voice || v.id}</b> <small className="muted">({v.id}, {v.language}{v.gender ? `, ${v.gender}` : ""}, {v.provider})</small></div>
            )) : "-"}</dd>
          </dl>
          <h3 style={{ margin: "12px 0 4px" }}>Programs ({a.programs.length})</h3>
          <ul className="airj-programs">
            {a.programs.map((p) => (
              <li key={p.id}><b>{p.name}</b>{p.fallback ? <> <span className="chip">fills gaps</span></> : null}
                {p.slots.length ? <small className="h-sub">{slotText(p.slots)}</small> : null}
                <ProgramVoice program={p} persona={a.id} voices={data.voices || []} onSaved={load} /></li>
            ))}
            {!a.programs.length ? <li className="muted">No programs.</li> : null}
          </ul>
        </div>
      ))}
    </div>
  );
}
