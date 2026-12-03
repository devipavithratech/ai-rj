/* The whole program, word for word: intro, one talk after every song break (each about a minute, carrying the
   topic on) and a thank-you outro. Every part can be edited and previewed with the voice; "Preview whole program"
   voices every part in order and plays them back to back (songs are left out); "Save whole program" makes them
   this program's own scripts (they air until changed) and sets the AI RJ to talk after every song.
   POST /api/admin/programs/{id}/script/generate-show, PUT .../script/show, POST .../script/preview?kind=... */
import { useEffect, useRef, useState } from "react";
import { useAct, useAdmin } from "../AdminContext.js";

const keyLabel = (key) => (key === "intro" ? "the intro" : key === "outro" ? "the thank-you" : `talk ${Number(key.slice(4)) + 1}`);

export default function ShowPlan({ program, base, plan, setPlan, style, onSaved }) {
  const { api } = useAdmin();
  const act = useAct();
  const [busy, setBusy] = useState("");
  const [audio, setAudio] = useState({});          // part key -> {url, seconds, engine, text}
  const [all, setAll] = useState(null);            // whole-program preview: {done, total} while voicing
  const [playing, setPlaying] = useState(null);    // index into `parts` of the part the player is on
  const stop = useRef(false);
  const player = useRef(null);
  const urls = useRef([]);

  useEffect(() => () => urls.current.forEach((u) => URL.revokeObjectURL(u)), []);

  const parts = [["intro", "Intro (program start)", plan.intro, "intro"],
    ...plan.links.map((t, i) => [`link${i}`, `Talk ${i + 1} (after song ${i + 1})`, t, "link"]),
    ["outro", "Thank-you (last minutes)", plan.outro, "outro"]];
  const setPart = (key, text) => setPlan((p) => (key === "intro" ? { ...p, intro: text } : key === "outro" ? { ...p, outro: text }
    : { ...p, links: p.links.map((x, i) => (`link${i}` === key ? text : x)) }));
  const removeTalk = (i) => setPlan((p) => ({ ...p, links: p.links.filter((_, j) => j !== i) }));
  const fresh = (key, text) => audio[key] && audio[key].text === text;   // voiced and not edited since

  const voice = async (key, kind, text) => {
    const r = await api(`${base}/preview?kind=${kind}`, { method: "POST", json: { guidance: text, tone: style.tone,
      language_style: style.language_style, emotion: style.emotion, read_as_written: true, voice: true } });
    const url = URL.createObjectURL(await (await api(r.audio_url)).blob());
    urls.current.push(url);
    const entry = { url, seconds: r.seconds, engine: r.tts_engine, text };
    setAudio((a) => ({ ...a, [key]: entry }));
    return entry;
  };
  const previewOne = (key, kind, text) => act(async () => {
    setBusy(`Voicing ${keyLabel(key)}...`);
    try { await voice(key, kind, text); } finally { setBusy(""); }
  });
  const previewAll = act(async () => {
    stop.current = false;
    const todo = parts.filter(([key, , text]) => (text || "").trim().length >= 10 && !fresh(key, text));
    setAll({ done: 0, total: todo.length });
    if (playing === null) setPlaying(0);                 // start listening as soon as the intro is ready
    try {
      for (let i = 0; i < todo.length && !stop.current; i += 1) {
        const [key, , text, kind] = todo[i];
        await voice(key, kind, text);
        setAll({ done: i + 1, total: todo.length });
      }
    } finally {
      setAll(null);
    }
  });

  // The player: plays parts[playing]; at the end moves to the next one (waits while it is still being voiced).
  const current = playing !== null ? parts[playing] : null;
  const currentAudio = current && fresh(current[0], current[2]) ? audio[current[0]] : null;
  useEffect(() => {
    if (currentAudio && player.current) player.current.play().catch(() => {});
  }, [currentAudio && currentAudio.url]);
  const next = () => setPlaying((i) => (i !== null && i < parts.length - 1 ? i + 1 : null));

  const save = act(async () => {
    if (!confirm(`Save this as ${program.name}'s program?\n\nThe intro, ${plan.links.length} talks (one after every song, in order) `
      + `and the thank-you replace its current scripts and air word for word until you change them.`)) return false;
    setBusy("Saving...");
    try {
      const r = await api(`${base}/show`, { method: "PUT", json: { intro: plan.intro, links: plan.links, outro: plan.outro,
        tone: style.tone, language_style: style.language_style, emotion: style.emotion, talk_every: plan.talk_every || 1 } });
      onSaved(r);
    } finally {
      setBusy("");
    }
  }, `Saved: ${program.name} now opens with the intro, talks after every song and ends with the thank-you.`);

  const voiced = parts.filter(([key, , text]) => fresh(key, text));
  const total = Math.round(voiced.reduce((n, [key]) => n + (audio[key].seconds || 0), 0));
  return (
    <div className="card stack show-plan" style={{ gap: 10 }} aria-label="Whole program plan">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <b>Whole program: {program.name}{plan.saved ? " (saved scripts)" : ""}</b>
        <button type="button" onClick={() => { stop.current = true; setPlan(null); }}>Close</button>
      </div>
      <small className="muted">
        {plan.slot_minutes ? <>Slot about {plan.slot_minutes} min · </> : null}intro, then <b>{plan.links.length} talks</b>
        {plan.talk_seconds ? <> of about {plan.talk_seconds} s</> : null}, one after every song (in this order; from Talk 1
        again if the songs outnumber them) · thank-you in the last minutes{plan.topic ? <> · topic: <b>{plan.topic}</b></> : null}
        {plan.avoid ? <> · will not talk about: <b>{plan.avoid}</b></> : null}.{plan.saved ? " Edit, then Save whole program."
          : <> Written by the {plan.source}; edit anything.</>} {"{song_title}"} and {"{artist}"} become the song that just played.
      </small>

      <div className="show-player" role="region" aria-label="Whole program preview">
        <div className="row" style={{ gap: 8 }}>
          {all ? <button type="button" onClick={() => { stop.current = true; }}>Stop voicing</button>
            : <button type="button" className="primary" onClick={previewAll} disabled={!!busy}
              title="Voice every part in order and play them back to back (the songs between them are left out)">
              {voiced.length === parts.length ? "Play whole program" : "Preview whole program"}</button>}
          {all ? <small role="status">Voicing {all.done} of {all.total} parts (about 15 s each)...</small> : null}
          <small className="muted">{voiced.length} of {parts.length} parts voiced{total ? ` · ${Math.floor(total / 60)} min ${total % 60} s of talk` : ""}</small>
        </div>
        {current ? (
          <div className="stack" style={{ gap: 4 }}>
            <div className="row" style={{ gap: 6 }}>
              <button type="button" onClick={() => setPlaying((i) => Math.max(0, i - 1))} disabled={playing === 0}
                aria-label="Previous part">Prev</button>
              <small><b>Now: {current[1]}</b> ({playing + 1} of {parts.length})</small>
              <button type="button" onClick={next} disabled={playing === parts.length - 1} aria-label="Next part">Next</button>
              <button type="button" onClick={() => { if (player.current) player.current.pause(); setPlaying(null); }}>Stop</button>
            </div>
            {currentAudio
              ? <audio ref={player} controls src={currentAudio.url} onEnded={next} style={{ width: "100%" }} />
              : <small className="muted">Waiting for {keyLabel(current[0])} to be voiced{all ? "" : " (click Preview whole program)"}...</small>}
          </div>
        ) : null}
      </div>

      <ol className="show-parts">
        {parts.map(([key, label, text, kind], n) => (
          <li key={key} className={`show-part${playing === n ? " now" : ""}`}>
            <div className="row" style={{ justifyContent: "space-between", gap: 6 }}>
              <label htmlFor={`sp-${key}`}><b>{label}</b></label>
              <div className="row" style={{ gap: 6 }}>
                {fresh(key, text) ? <button type="button" onClick={() => setPlaying(n)}>Play from here</button> : null}
                <button type="button" onClick={previewOne(key, kind, text)} disabled={!!busy || !!all || (text || "").trim().length < 10}>
                  {audio[key] && !fresh(key, text) ? "Voice again (edited)" : "Preview with voice"}</button>
                {kind === "link" && plan.links.length > 1
                  ? <button type="button" className="danger" onClick={() => removeTalk(n - 1)} aria-label={`Remove ${label}`}>Remove</button> : null}
              </div>
            </div>
            <textarea id={`sp-${key}`} rows={kind === "link" ? 4 : 5} maxLength={4000} value={text}
              onChange={(e) => setPart(key, e.target.value)} />
            {fresh(key, text) ? (
              <div className="row" style={{ gap: 8 }}>
                <audio controls src={audio[key].url} style={{ flex: 1, minWidth: 200 }} />
                <small className="muted">{audio[key].seconds} s · {audio[key].engine}</small>
              </div>
            ) : null}
          </li>
        ))}
      </ol>
      <div className="row">
        <button type="button" className="primary" onClick={save} disabled={!!busy || !!all}>Save whole program</button>
        {busy ? <small className="muted" role="status">{busy}</small> : null}
      </div>
    </div>
  );
}
