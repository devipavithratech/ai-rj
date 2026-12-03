import { useEffect, useRef, useState } from "react";
import { publicApi } from "../lib/api.js";
import { loadScript } from "../lib/loadScript.js";
import VoiceRecorder from "./VoiceRecorder.jsx";

const TURNSTILE_JS = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
const EMPTY = { name: "", song: "", message: "", website: "", consent: false };

/** Cloudflare Turnstile widget (ENG-100), rendered explicitly so it survives re-renders. Tokens are
    single-use and expire after 5 minutes: `resetKey` changes after every submission to get a new one. */
function Captcha({ sitekey, onToken, resetKey }) {
  const el = useRef(null);
  const widget = useRef(null);
  const tokenRef = useRef(onToken);
  tokenRef.current = onToken;
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    loadScript(TURNSTILE_JS).then(() => {
      if (!alive || !window.turnstile || !el.current || widget.current != null) return;
      widget.current = window.turnstile.render(el.current, {
        sitekey,
        callback: (t) => tokenRef.current(t),
        "expired-callback": () => tokenRef.current(null),
        "error-callback": () => { tokenRef.current(null); },
      });
    }, () => { if (alive) setFailed(true); });
    return () => {
      alive = false;
      if (widget.current != null && window.turnstile) window.turnstile.remove(widget.current);
      widget.current = null;
    };
  }, [sitekey]);
  useEffect(() => {
    if (!resetKey) return;
    tokenRef.current(null);
    if (widget.current != null && window.turnstile) window.turnstile.reset(widget.current);
  }, [resetKey]);
  return <>
    <div ref={el} className="cf-turnstile" />
    {failed ? <small className="muted">The anti-spam check could not load. Check your connection and reload the page.</small> : null}
  </>;
}

export default function RequestForm({ station }) {
  const [form, setForm] = useState(EMPTY);
  const [status, setStatus] = useState("");
  const [sending, setSending] = useState(false);
  const [captchaToken, setCaptchaToken] = useState(null);
  const [captchaReset, setCaptchaReset] = useState(0);
  const req = station.requests || {};
  const captchaOn = !!(req.captcha && req.captcha_sitekey);
  const captchaMissing = !!(req.captcha_required && !req.captcha_sitekey);
  const resetCaptcha = () => setCaptchaReset((n) => n + 1);
  const retention = station.privacy ? station.privacy.retention_days : 30;

  const field = (k) => ({
    name: k, value: form[k],
    onChange: (e) => setForm((f) => ({ ...f, [k]: e.target.value })),
  });

  async function submit(e) {
    e.preventDefault();
    const body = { name: form.name.trim(), song: form.song.trim() || null, message: form.message.trim(),
      website: form.website, consent: form.consent, captcha: captchaToken };
    if (!body.message && !body.song) { setStatus("Write a message or a song name."); return; }
    if (!body.consent) { setStatus("Please tick the box so the RJ may read your message."); return; }
    if (captchaOn && !captchaToken) { setStatus("Please complete the anti-spam check first."); return; }
    setSending(true); setStatus("Sending...");
    try {
      await publicApi("/api/requests", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      setStatus("Thanks! Our team will check it before it goes on air.");
      setForm((f) => ({ ...f, message: "", song: "" }));
    } catch (err) {
      setStatus(err.status === 429 ? "You've sent a lot of requests. Please try again later." :
        "Could not send: " + (typeof err.message === "string" ? err.message : "please try again"));
    } finally {
      setSending(false);
      if (captchaOn) resetCaptcha();          // a Turnstile token works once
    }
  }

  return (
    <section className="panel" aria-labelledby="req-h">
      <h2 id="req-h">Send a request or dedication</h2>
      <form id="req-form" className="stack" noValidate onSubmit={submit}>
        <div><label htmlFor="r-name">Your first name</label><input id="r-name" maxLength={40} autoComplete="given-name" {...field("name")} /></div>
        <div><label htmlFor="r-song">Song (optional)</label><input id="r-song" maxLength={120} {...field("song")} /></div>
        <div><label htmlFor="r-msg">Message</label><textarea id="r-msg" rows={3} maxLength={280}
          placeholder="Happy birthday to my sister Anu!" {...field("message")} /></div>
        <div className="hp" aria-hidden="true"><label htmlFor="r-web">Website</label>
          <input id="r-web" tabIndex={-1} autoComplete="off" {...field("website")} /></div>
        <label className="check"><input type="checkbox" id="r-consent" name="consent" checked={form.consent}
          onChange={(e) => setForm((f) => ({ ...f, consent: e.target.checked }))} />
          <span>The RJ may read my first name and message on air. I understand my message is kept for{" "}
            <span id="retention">{retention}</span> days and then deleted. Please don&apos;t include phone numbers or addresses.</span></label>
        <div id="captcha">
          {captchaOn ? <Captcha sitekey={req.captcha_sitekey} onToken={setCaptchaToken} resetKey={captchaReset} /> : null}
          {captchaMissing ? <small className="muted">Requests are paused right now. Please try again later.</small> : null}
        </div>
        <div className="row"><button className="primary" type="submit" disabled={sending}>Send</button>
          <span id="req-msg" role="status" className="muted">{status}</span></div>
        <small>Every message is checked by a person before it can be read on air.</small>
      </form>
      <VoiceRecorder station={station} name={form.name} song={form.song} website={form.website} captchaToken={captchaToken}
        captchaOn={captchaOn} onCaptchaUsed={resetCaptcha} />
    </section>
  );
}
