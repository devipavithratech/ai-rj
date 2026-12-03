import { useState } from "react";

/** Sign-in: email + password (normal), or the station's emergency ADMIN_TOKEN (break-glass). */
export default function Login({ message, onSignIn, onTokenSignIn }) {
  const [mode, setMode] = useState("account");        // account | token
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [token, setToken] = useState("");
  const [actor, setActor] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    try {
      if (mode === "account") await onSignIn(email.trim(), password);
      else await onTokenSignIn(token.trim(), actor.trim());
    } finally { setBusy(false); setPassword(""); }
  }

  return (
    <section id="login" className="panel login">
      <h1>AI-RJ Console</h1>
      <form id="login-form" className="stack" onSubmit={submit}>
        {mode === "account" ? <>
          <div><label htmlFor="email">Email</label>
            <input id="email" type="email" autoComplete="username" required maxLength={254} value={email} onChange={(e) => setEmail(e.target.value)} /></div>
          <div><label htmlFor="password">Password</label>
            <input id="password" type="password" autoComplete="current-password" required maxLength={256} value={password} onChange={(e) => setPassword(e.target.value)} /></div>
        </> : <>
          <div><label htmlFor="token">Emergency admin token</label>
            <input id="token" type="password" autoComplete="off" required value={token} onChange={(e) => setToken(e.target.value)} /></div>
          <div><label htmlFor="actor">Your name (for the audit log)</label>
            <input id="actor" maxLength={40} autoComplete="nickname" value={actor} onChange={(e) => setActor(e.target.value)} /></div>
        </>}
        <button className="primary" type="submit" disabled={busy}>Sign in</button>
        <p id="login-msg" className="muted" role="status">{message}</p>
        {mode === "account"
          ? <small>Forgot your password or locked out? Ask a Super Admin to reset or unlock your account.{" "}
              <a href="#token" onClick={(e) => { e.preventDefault(); setMode("token"); }}>Use the emergency admin token</a></small>
          : <small>For emergencies only: acts as Super Admin and may be turned off by your administrator.
              The token is kept in this browser tab only (sessionStorage).{" "}
              <a href="#account" onClick={(e) => { e.preventDefault(); setMode("account"); }}>Sign in with email and password</a></small>}
      </form>
    </section>
  );
}
