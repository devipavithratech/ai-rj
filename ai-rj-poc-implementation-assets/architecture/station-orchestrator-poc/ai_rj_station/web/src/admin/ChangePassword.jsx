import { useState } from "react";
import { authApi } from "../lib/api.js";

/** Change own password. `forced`: first sign-in or after a reset (the API blocks everything else until done). */
export default function ChangePassword({ forced, minLength = 10, onDone, onCancel }) {
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    if (next !== again) { setMsg("The new passwords do not match."); return; }
    if (next.length < minLength) { setMsg(`The new password must be at least ${minLength} characters.`); return; }
    setBusy(true);
    try {
      const r = await authApi("/change-password", { json: { current_password: cur, new_password: next } });
      setCur(""); setNext(""); setAgain("");
      onDone(r.message || "Password changed.");
    } catch (err) {
      setMsg(err.message);
    } finally { setBusy(false); }
  }

  return (
    <section id="change-password" className="panel login">
      <h1>{forced ? "Set a new password" : "Change password"}</h1>
      {forced ? <p className="muted">Your password was set by an administrator. Choose your own password to continue.</p> : null}
      <form className="stack" onSubmit={submit}>
        <div><label htmlFor="cp-current">Current password</label>
          <input id="cp-current" type="password" autoComplete="current-password" required value={cur} onChange={(e) => setCur(e.target.value)} /></div>
        <div><label htmlFor="cp-new">New password (at least {minLength} characters)</label>
          <input id="cp-new" type="password" autoComplete="new-password" required minLength={minLength} maxLength={256} value={next} onChange={(e) => setNext(e.target.value)} /></div>
        <div><label htmlFor="cp-again">Repeat new password</label>
          <input id="cp-again" type="password" autoComplete="new-password" required value={again} onChange={(e) => setAgain(e.target.value)} /></div>
        <div className="row">
          <button className="primary" type="submit" disabled={busy}>Save password</button>
          <button type="button" onClick={onCancel}>{forced ? "Sign out" : "Cancel"}</button>
        </div>
        <p className="muted" role="status">{msg}</p>
      </form>
    </section>
  );
}
