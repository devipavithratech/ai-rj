/* In-player voice-note recorder (ENG-073): MediaRecorder, max 20 s, preview, consent checkbox, upload
   to POST /api/requests/voice (multipart: audio, name, song, consent, captcha, website honeypot).
   The microphone is released as soon as recording stops. Nothing airs before a moderator approves it. */
import { useEffect, useRef, useState } from "react";
import { publicApi } from "../lib/api.js";

const MAX_S = 20;
const MIN_S = 2;
const TYPES = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm"];
const EXT = { "audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a" };

export const canRecord = () => typeof window !== "undefined" && !!window.MediaRecorder &&
  !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);

export default function VoiceRecorder({ station, name, song, website, captchaToken, captchaOn, onCaptchaUsed }) {
  const req = station.requests || {};
  const maxBytes = req.max_voice_bytes || 2 * 1024 * 1024;
  const retention = station.privacy ? station.privacy.retention_days : 30;
  const [state, setState] = useState("idle");          // idle | recording | recorded | sending | sent
  const [secs, setSecs] = useState(0);
  const [clip, setClip] = useState(null);              // {blob, url, type, secs}
  const [consent, setConsent] = useState(false);
  const [msg, setMsg] = useState("");
  const rec = useRef(null);
  const timer = useRef(null);
  const startedAt = useRef(0);

  const release = () => {
    clearInterval(timer.current);
    const r = rec.current;
    if (r && r.stream) r.stream.getTracks().forEach((t) => t.stop());     // MediaRecorder.stream = the mic stream
  };
  useEffect(() => () => { release(); if (clip) URL.revokeObjectURL(clip.url); }, []);   // eslint-disable-line react-hooks/exhaustive-deps

  async function start() {
    setMsg("");
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (e) {
      setMsg(e && e.name === "NotAllowedError" ? "Microphone permission was denied." : "No microphone available.");
      return;
    }
    const mimeType = TYPES.find((t) => window.MediaRecorder.isTypeSupported && window.MediaRecorder.isTypeSupported(t)) || "";
    const r = new window.MediaRecorder(stream, { ...(mimeType ? { mimeType } : {}), audioBitsPerSecond: 48000 });
    const chunks = [];
    r.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
    r.onstop = () => {
      release();
      const type = (r.mimeType || mimeType || "audio/webm").split(";")[0];
      const blob = new Blob(chunks, { type });
      const took = Math.min(MAX_S, (Date.now() - startedAt.current) / 1000);
      if (took < MIN_S || blob.size < 1024) { setState("idle"); setMsg(`Too short: record at least ${MIN_S} seconds.`); return; }
      if (clip) URL.revokeObjectURL(clip.url);
      setClip({ blob, url: URL.createObjectURL(blob), type, secs: Math.round(took) });
      setState("recorded");
    };
    rec.current = r;
    startedAt.current = Date.now();
    setSecs(0);
    r.start(250);
    setState("recording");
    timer.current = setInterval(() => {
      const s = (Date.now() - startedAt.current) / 1000;
      setSecs(Math.min(MAX_S, Math.floor(s)));
      if (s >= MAX_S && r.state === "recording") r.stop();
    }, 200);
  }

  const stop = () => { if (rec.current && rec.current.state === "recording") rec.current.stop(); };
  const discard = () => { if (clip) URL.revokeObjectURL(clip.url); setClip(null); setState("idle"); setMsg(""); };

  async function send() {
    if (!clip) return;
    if (!consent) { setMsg("Please tick the box so our team may use your voice note."); return; }
    if (clip.blob.size > maxBytes) { setMsg(`Recording too large (max ${Math.round(maxBytes / 1024)} KB).`); return; }
    if (captchaOn && !captchaToken) { setMsg("Please complete the anti-spam check above first."); return; }
    const form = new FormData();
    form.append("audio", clip.blob, `voice-note.${EXT[clip.type] || "webm"}`);
    form.append("name", (name || "").trim());
    form.append("song", (song || "").trim());
    form.append("website", website || "");
    form.append("consent", "true");
    if (captchaToken) form.append("captcha", captchaToken);
    setState("sending"); setMsg("Sending...");
    try {
      await publicApi("/api/requests/voice", { method: "POST", body: form });
      URL.revokeObjectURL(clip.url);
      setClip(null); setState("sent"); setConsent(false);
      setMsg("Thanks! A person will listen to it before anything goes on air.");
    } catch (err) {
      setState("recorded");
      setMsg(err.status === 429 ? "You've sent a lot of requests. Please try again later." : "Could not send: " + (err.message || "please try again"));
    } finally {
      if (captchaOn && onCaptchaUsed) onCaptchaUsed();
    }
  }

  if (req.voice_notes === false) return null;
  if (!canRecord()) return <p className="muted" id="vn-unsupported"><small>Voice notes need a browser with microphone recording support.</small></p>;

  return (
    <div className="voice-note stack" id="voice-note">
      <h3 style={{ margin: 0 }}>Or record a voice note <small>(up to {MAX_S} s)</small></h3>
      <div className="row">
        {state === "recording" ? <>
          <button type="button" id="vn-stop" className="danger" onClick={stop}>■ Stop</button>
          <span className="rec-dot" aria-hidden="true" />
          <span role="timer" aria-live="off" id="vn-time">0:{String(secs).padStart(2, "0")} / 0:{MAX_S}</span>
          <span className="meter grow" aria-hidden="true"><i style={{ width: (secs / MAX_S) * 100 + "%" }} /></span>
        </> : state === "recorded" || state === "sending" ? <>
          <audio controls src={clip && clip.url} id="vn-preview" />
          <button type="button" id="vn-redo" onClick={discard} disabled={state === "sending"}>Record again</button>
        </> : (
          <button type="button" id="vn-record" onClick={start}>● {state === "sent" ? "Record another" : "Record"}</button>
        )}
      </div>
      {clip ? <>
        <label className="check"><input type="checkbox" id="vn-consent" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
          <span>Our team may listen to my voice note, the RJ may repeat what I said, and the recording may be played on air
            after review. It is kept for {retention} days and then deleted.</span></label>
        <div className="row"><button type="button" id="vn-send" className="primary" disabled={state === "sending" || !consent} onClick={send}>Send voice note</button></div>
      </> : null}
      <span id="vn-msg" role="status" className="muted">{msg}</span>
    </div>
  );
}
