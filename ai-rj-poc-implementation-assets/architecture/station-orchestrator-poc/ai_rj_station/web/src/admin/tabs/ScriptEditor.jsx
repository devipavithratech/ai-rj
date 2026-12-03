/* AI RJ talk scripts for one program: Intro (program start, 1-2 min), Link (between songs / when the live
   RJ talks in mirror mode) and Outro (before the program ends). Each is guidance the AI writer follows (not
   read word for word); tone, emotion and language style apply to all of the program's talks. Preview writes
   one talk from the text in the box without saving; "Preview with voice" also renders it with TTS.
   GET/PUT/DELETE /api/admin/programs/{id}/script?kind=intro|link|outro, POST .../script/preview?kind=... */
import { useEffect, useRef, useState } from "react";
import { useAct, useAdmin } from "../AdminContext.js";
import ShowPlan from "./ShowPlan.jsx";

const STYLES = [["tamil", "Tamil"], ["english", "English"], ["tanglish", "Tanglish (Tamil + English)"]];
const styleLabel = (v) => (STYLES.find(([k]) => k === v) || [v, v || "Tamil"])[1];
// = orchestrator/tts/prosody.py EMOTION_PRESETS (Edge renders each as its own speed / pitch / volume / pauses)
const EMOTIONS = [["warm", "Warm"], ["excited", "Excited"], ["happy", "Happy"], ["energetic", "Energetic"],
  ["playful", "Playful"], ["surprised", "Surprised"], ["calm", "Calm"], ["romantic", "Romantic"],
  ["nostalgic", "Nostalgic"], ["sad", "Sad"], ["devotional", "Devotional"], ["serious", "Serious"],
  ["news", "News (formal)"], ["mysterious", "Mysterious"], ["whisper", "Whisper (soft)"]];
const KINDS = [["intro", "Intro", "When the program starts"], ["link", "Link", "Between songs / when the live RJ talks"],
  ["outro", "Outro", "In the last minutes of the program"]];
const SOURCE = { program: "this program's own script", "rj-default": "the RJ's default script",
  default: "the station default script", "built-in": "the built-in script" };

/** API script -> editor state: the box holds only this program's own text; a default it falls back to is
    kept in `inherited` (shown separately), so a shared script never looks like this program's own. */
const own = (d) => (d.source === "program" ? { ...d, inherited: null }
  : { ...d, inherited: d.source === "built-in" ? null : d.guidance, guidance: "" });

export default function ScriptEditor({ program, onClose }) {
  const { api, flash, can, me } = useAdmin();
  const isRj = !!(me && me.user && me.user.role === "rj");
  const act = useAct();
  const [kind, setKind] = useState("intro");
  const [s, setS] = useState(null);
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState("");
  const [audio, setAudio] = useState(null);
  const [brief, setBrief] = useState("");
  const [genLength, setGenLength] = useState("medium");
  const [gen, setGen] = useState(null);          // {source, undo} after "Generate"
  const [plan, setPlan] = useState(null);        // the whole program after "Generate whole program"
  const [part, setPart] = useState(1);           // link script with several talks: which one "Preview" voices
  const box = useRef(null);
  const editable = can("script.edit") || can("content.edit");
  const base = `/api/admin/programs/${encodeURIComponent(program.id)}/script`;
  const q = `?kind=${kind}`;

  useEffect(() => {
    let alive = true;
    setS(null);
    setPreview(null);
    setGen(null);
    api(base + q).then((d) => { if (alive) setS(own(d)); }, (e) => flash(e.message, true));
    return () => { alive = false; };
  }, [base, q]);
  useEffect(() => () => { if (audio) URL.revokeObjectURL(audio); }, [audio]);

  const body = (guidance = s.guidance) => ({ guidance, tone: s.tone, language_style: s.language_style, emotion: s.emotion,
    read_as_written: !!s.read_as_written });
  const save = act(async (e) => {
    e.preventDefault();
    if ((s.guidance || "").trim().length < 10) { flash("Write (or generate) at least a sentence before saving.", true); return false; }
    setS(own(await api(base + q, { method: "PUT", json: body() })));
  }, s?.read_as_written
    ? `Saved for ${program.name}. Every ${kind} of this program now reads this script word for word, until you change it.`
    : `Saved for ${program.name} only. Its next ${kind} talk uses it.`);
  const saveMyDefault = act(async () => {
    if ((s.guidance || "").trim().length < 10) { flash("Write (or generate) at least a sentence first.", true); return false; }
    await api(`/api/admin/scripts/my-default${q}`, { method: "PUT", json: body() });
    setS(own(await api(base + q)));
  }, `Saved as your default ${kind} script: it is used by every program assigned to you that has no ${kind} script of its own.`);
  const saveStationDefault = act(async () => {
    if ((s.guidance || "").trim().length < 10) { flash("Write (or generate) at least a sentence first.", true); return false; }
    if (!confirm(`This does NOT save it for ${program.name}.\n\nIt becomes the station default ${kind} script for EVERY program that has no ${kind} script of its own. Continue?`)) return false;
    await api(`/api/admin/scripts/default${q}`, { method: "PUT", json: body() });
    setS(own(await api(base + q)));
  }, `Saved as the station default ${kind} script.`);
  const reset = act(async () => {
    if (!confirm(`Remove this program's own ${kind} script? It will use the default ${kind} script again.`)) return false;
    setS(own(await api(base + q, { method: "DELETE" })));
  }, "This program uses the default script again.");
  const clearStationDefault = act(async () => {
    if (!confirm(`Remove the station default ${kind} script? Programs without their own ${kind} script will use the built-in text.`)) return false;
    await api(`/api/admin/scripts/default${q}`, { method: "DELETE" });
    setS(own(await api(base + q)));
  }, `Station default ${kind} script removed.`);
  const generate = act(async () => {
    // Always the words the RJ will say (in the chosen language), read word for word once saved.
    setBusy(`Writing the ${kind} in ${styleLabel(s.language_style)}...`);
    setPreview(null);
    try {
      const r = await api(`${base}/generate${q}`, { method: "POST", json: { brief, tone: s.tone, language_style: s.language_style,
        emotion: s.emotion, read_as_written: true, length: genLength, seed: Math.floor(Math.random() * 1e9) } });
      setGen({ source: r.source, undo: s.guidance, undoWritten: s.read_as_written, language: r.language_style,
        topic: r.topic, avoid: r.avoid });
      setS({ ...s, guidance: r.text, read_as_written: true });
    } finally {
      setBusy("");
    }
  });
  const generateShow = act(async () => {
    setBusy(`Writing the whole program in ${styleLabel(s.language_style)}...`);
    try {
      setPlan(await api(`${base}/generate-show`, { method: "POST", json: { brief, tone: s.tone, language_style: s.language_style,
        emotion: s.emotion, read_as_written: true, length: genLength, talk_every: 1, seed: Math.floor(Math.random() * 1e9) } }));
    } finally {
      setBusy("");
    }
  });
  const talks = kind === "link" && s && s.read_as_written ? ((s.guidance || "").split(/^\s*-{3,}\s*$/m).filter((x) => x.trim()).length) : 0;
  // The program's saved intro / talks / thank-you in the whole-program panel (to hear them all or edit them together)
  const openSaved = act(async () => {
    setBusy("Loading the program's scripts...");
    try {
      const [i, l, o] = await Promise.all(["intro", "link", "outro"].map((k) => api(`${base}?kind=${k}`)));
      const links = (l.guidance || "").split(/^\s*-{3,}\s*$/m).map((x) => x.trim()).filter(Boolean);
      setPlan({ intro: i.guidance || "", links: links.length ? links : [""], outro: o.guidance || "", talk_every: 1,
        saved: true, source: "saved scripts" });
    } finally {
      setBusy("");
    }
  });
  const showSaved = async () => { setPlan(null); setS(own(await api(base + q))); };
  // Inline tags: insert "[excited] " / "[pause] " at the cursor in the script box
  const insertTag = (tag) => {
    const el = box.current, text = s.guidance || "";
    const at = el ? el.selectionStart : text.length;
    const ins = `${at && !/\s$/.test(text.slice(0, at)) ? " " : ""}[${tag}] `;
    setS({ ...s, guidance: text.slice(0, at) + ins + text.slice(at) });
    requestAnimationFrame(() => { if (el) { el.focus(); el.selectionStart = el.selectionEnd = at + ins.length; } });
  };
  const run = (voice) => act(async () => {
    setBusy(voice ? "Writing and voicing a talk (up to a minute)..." : "Writing a talk...");
    setPreview(null);
    if (audio) { URL.revokeObjectURL(audio); setAudio(null); }
    try {
      const r = await api(`${base}/preview${q}`, { method: "POST", json: { ...body(s.guidance || s.inherited || ""), voice, part: kind === "link" ? part : null } });
      setPreview(r);
      if (r.audio_url) {
        const blob = await (await api(r.audio_url)).blob();
        setAudio(URL.createObjectURL(blob));
      }
    } finally {
      setBusy("");
    }
  });

  return (
    <form className="panel stack" style={{ marginTop: 16 }} onSubmit={save} id="script-form">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2 style={{ margin: 0 }}>AI RJ script: {program.name}</h2>
        <button type="button" onClick={onClose}>Close</button>
      </div>
      <div className="day-tabs brand-tabs" role="tablist" aria-label="Script kind" style={{ justifyContent: "flex-start", margin: "4px 0" }}>
        {KINDS.map(([k, label]) => (
          <button type="button" key={k} role="tab" aria-selected={k === kind} onClick={() => setKind(k)}>{label}</button>
        ))}
      </div>
      {!s ? <p className="muted">Loading script...</p> : (
        <>
          <p className="muted" style={{ margin: 0 }}>
            <small><b>{KINDS.find((x) => x[0] === kind)[2]}</b>: the AI RJ talks for about {s.seconds[0]}-{s.seconds[1]} s.
              Write what it should talk about; the AI writes fresh words each time. Variables: {s.variables.map((v) => `{${v}}`).join(" ")}.
              {" "}Using: <b>{s.source === "rj-default" && isRj ? "your default script" : SOURCE[s.source] || s.source}</b>.</small>
          </p>
          {s.source !== "program" ? (
            <div className="notice" role="note" style={{ margin: 0 }}>
              <b>{program.name} has no {kind} script of its own yet.</b>{" "}
              {s.inherited ? <>Until you save one here, it uses <b>{s.source === "rj-default" && isRj ? "your default script" : SOURCE[s.source]}</b>
                {s.source === "default" ? " (shared by every program without its own script)" : ""}.</>
                : "Until you save one here, the AI RJ uses the built-in talk."}
              {s.inherited ? (
                <details style={{ marginTop: 6 }}>
                  <summary>Show the {s.source === "default" ? "station default" : "default"} script</summary>
                  <div className="script" style={{ whiteSpace: "pre-wrap", marginTop: 6 }}>{s.inherited}</div>
                  <div className="row" style={{ marginTop: 6 }}>
                    {editable ? <button type="button" onClick={() => setS({ ...s, guidance: s.inherited })}>Copy into this program's box</button> : null}
                    {editable && s.source === "default" && can("content.edit") && !isRj
                      ? <button type="button" className="danger" onClick={clearStationDefault}>Remove station default</button> : null}
                  </div>
                </details>
              ) : null}
            </div>
          ) : null}
          {editable ? (
            <div className="card stack gen-box" style={{ gap: 8 }}>
              <label htmlFor="sc-brief" style={{ margin: 0 }}><b>Write the RJ's {kind} from your idea</b></label>
              <ol className="gen-steps muted">
                <li>Type the topic, pick the language and length, <b>Generate</b>.</li>
                <li><b>Preview with voice</b> to hear it. Edit the text or Generate again until it sounds right.</li>
                <li><b>Save for this program</b>: from then on every {kind} of {program.name} is read exactly like this, until you change it.</li>
              </ol>
              <small className="muted"><b>Generate whole program</b> writes the intro, a talk of about a minute after every song for the
                whole slot (carrying the topic on) and the thank-you, to preview and save together.</small>
              <textarea id="sc-brief" rows={2} maxLength={600} value={brief} onChange={(e) => setBrief(e.target.value)}
                placeholder={kind === "intro" ? "e.g. late-night melodies; talk about old memories; no talk about rain"
                  : kind === "link" ? "e.g. a quick thought about friendship between songs" : "e.g. thank listeners, recap tonight's songs"} />
              <div className="row" style={{ gap: 8 }}>
                <label className="sr-only" htmlFor="sc-gen-lang">Language</label>
                <select id="sc-gen-lang" aria-label="Language" value={s.language_style} style={{ width: "auto" }}
                  title="The language the draft is written in and the AI RJ speaks (same as Language style below)"
                  onChange={(e) => setS({ ...s, language_style: e.target.value })}>
                  {STYLES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
                <select aria-label="Length" value={genLength} onChange={(e) => setGenLength(e.target.value)} style={{ width: "auto" }}>
                  <option value="short">Short</option><option value="medium">Medium</option><option value="long">Long</option>
                </select>
                <button type="button" onClick={generate} disabled={!!busy}>{gen ? `Generate ${kind} again` : `Generate ${kind}`}</button>
                <button type="button" onClick={generateShow} disabled={!!busy}
                  title="Intro + a talk of about a minute after every song (continuing the topic) + thank-you, for the whole slot">
                  Generate whole program</button>
                {gen && !plan ? <button type="button" className="primary" onClick={run(true)} disabled={!!busy}>Preview this {kind} with voice</button> : null}
                {gen ? <button type="button" onClick={() => { setS({ ...s, guidance: gen.undo, read_as_written: gen.undoWritten }); setGen(null); }}>Undo</button> : null}
                {gen ? <small className="muted">Written in <b>{styleLabel(gen.language)}</b> by the {gen.source} into the script box
                  below{gen.topic ? <> · topic: <b>{gen.topic}</b></> : null}{gen.avoid ? <> · will not talk about: <b>{gen.avoid}</b></> : null}.
                  Not saved yet.</small>
                  : <small className="muted">Leave empty to use the program description. Nothing is saved until you click Save.</small>}
              </div>
            </div>
          ) : null}
          {plan ? <ShowPlan program={program} base={base} plan={plan} setPlan={setPlan}
            style={{ tone: s.tone, language_style: s.language_style, emotion: s.emotion }} onSaved={showSaved} /> : null}
          {kind === "link" && s.read_as_written ? (
            <small className="muted">Several talks in one link script: separate them with a line containing only <code>---</code>.
              After each song the next one is read, in order.</small>) : null}
          <label className="check"><input type="checkbox" checked={!!s.read_as_written} disabled={!editable}
            onChange={(e) => setS({ ...s, read_as_written: e.target.checked })} />
            <span><b>Read my script word for word</b> - the AI RJ voice reads exactly this text (variables filled in);
              the length follows your text. Untick to let the AI write a fresh talk from it as guidance.</span></label>
          {!s.read_as_written && s.ai_writer === "template" ? (
            <p className="chip warn" style={{ margin: 0 }}>No AI writer is configured (ANTHROPIC_API_KEY is empty), so guidance is
              ignored and a short generic line airs instead. Tick "Read my script word for word", or add an API key.</p>
          ) : null}
          <div><label htmlFor="sc-guidance">{s.read_as_written ? `Script (${kind}), read word for word` : `Guidance for the AI RJ (${kind})`}</label>
            <textarea ref={box} id="sc-guidance" rows={kind === "link" ? 12 : 7} maxLength={24000} value={s.guidance} disabled={!editable}
              placeholder={`Empty: ${program.name} uses the ${s.inherited ? "default" : "built-in"} script. Type here, generate one above, or copy the default.`}
              onChange={(e) => setS({ ...s, guidance: e.target.value })} />
            {s.read_as_written && editable ? (
              <div className="tag-bar" aria-label="Insert an emotion tag">
                <small className="muted">Change the emotion part-way (until the next tag), e.g. <code>[excited] வணக்கம் சென்னை! [calm] இப்போ ஒரு மெலடி…</code>:</small>
                <div className="row" style={{ gap: 4, flexWrap: "wrap" }}>
                  {EMOTIONS.map(([v, l]) => <button type="button" key={v} className="chip" onClick={() => insertTag(v)}
                    title={`Insert [${v}]`}>{l}</button>)}
                  <button type="button" className="chip" onClick={() => insertTag("pause")} title="Insert [pause] (0.5 s; [pause 1s] for longer, max 1.5 s)">Pause</button>
                </div>
              </div>
            ) : null}</div>
          <div className="form-grid">
            <div><label htmlFor="sc-tone">Tone</label>
              <input id="sc-tone" maxLength={64} value={s.tone} disabled={!editable} placeholder="warm, friendly"
                onChange={(e) => setS({ ...s, tone: e.target.value })} /></div>
            <div><label htmlFor="sc-emotion">Emotion</label>
              <select id="sc-emotion" value={s.emotion} disabled={!editable} onChange={(e) => setS({ ...s, emotion: e.target.value })}>
                {EMOTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select></div>
            <div><label htmlFor="sc-style">Language style</label>
              <select id="sc-style" value={s.language_style} disabled={!editable}
                onChange={(e) => setS({ ...s, language_style: e.target.value })}>
                {STYLES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select></div>
          </div>
          <small className="muted">Tone, emotion and language style apply to all of this program's talks. Emotion is the
            default; [tags] in a word-for-word script override it line by line.</small>
          <div className="row">
            {editable ? <button className="primary" type="submit" disabled={!!busy}>Save for this program</button> : null}
            {editable && !plan ? <button type="button" onClick={openSaved} disabled={!!busy}
              title="Open the saved intro, every talk and the thank-you together: hear them all back to back, edit, save">
              Preview whole program</button> : null}
            {editable && talks > 1 ? (
              <select aria-label="Which talk to preview" value={Math.min(part, talks)} style={{ width: "auto" }}
                onChange={(e) => setPart(Number(e.target.value))}>
                {Array.from({ length: talks }, (_, i) => <option key={i} value={i + 1}>Talk {i + 1} of {talks}</option>)}
              </select>) : null}
            {editable ? <button type="button" onClick={run(false)} disabled={!!busy}>Preview {kind} text</button> : null}
            {editable ? <button type="button" onClick={run(true)} disabled={!!busy}
              title={`Voices only the ${kind} in the box above${talks > 1 ? " (the talk chosen on the left)" : ""}. For every part, use Preview whole program.`}>
              Preview {kind} with voice</button> : null}
            {editable && isRj ? <button type="button" onClick={saveMyDefault} disabled={!!busy}
              title="Use this script for all programs assigned to you that have no script of their own">Save as my default</button> : null}
            {editable && !isRj && can("content.edit") ? <button type="button" onClick={saveStationDefault} disabled={!!busy}
              title="Use this script for all programs that have no script of their own">Save as station default (all programs)</button> : null}
            {editable && s.source === "program" ? <button type="button" className="danger" onClick={reset}>Delete this program's script</button> : null}
            {busy ? <small className="muted" role="status">{busy}</small> : null}
          </div>
          {preview ? (
            <div className="card" id="script-preview">
              <small className="muted">Preview ({preview.llm}{preview.seconds ? `, ${preview.seconds} s` : preview.estimated_s ? `, about ${preview.estimated_s} s` : ""}) - not saved</small>
              <div className="script">{preview.text}</div>
              {audio ? <audio controls src={audio} /> : null}
            </div>
          ) : null}
        </>
      )}
    </form>
  );
}
