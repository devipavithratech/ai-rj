/* Admin console shell: sign-in, forced password change, role-filtered tabs, flash messages.
   Normal sign-in is an admin account (email + password -> httpOnly session cookie); the emergency
   ADMIN_TOKEN (Bearer, sessionStorage) is the break-glass alternative. Tabs and action buttons follow
   the signed-in role's permissions (GET /api/auth/me); the API enforces the same rules.
   Local dev: `./airj web` then http://localhost:3000/admin.html (or admin.html?api=http://host:8080). */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { authApi, createAdminApi, publicApi } from "../lib/api.js";
import { initSentry } from "../lib/sentry.js";
import { AdminContext } from "./AdminContext.js";
import Login from "./Login.jsx";
import ChangePassword from "./ChangePassword.jsx";
import LiveTab from "./tabs/LiveTab.jsx";
import ScriptsTab from "./tabs/ScriptsTab.jsx";
// import RequestsTab from "./tabs/RequestsTab.jsx";   // tab hidden for now (see TABS)
// import EscalationsTab from "./tabs/EscalationsTab.jsx";   // tab hidden for now (see TABS)
import ContentTab from "./tabs/ContentTab.jsx";
import ProgramsTab from "./tabs/ProgramsTab.jsx";
import OnAirTab from "./tabs/OnAirTab.jsx";
import SongsTab from "./tabs/SongsTab.jsx";
import AirjTab from "./tabs/AirjTab.jsx";
import ProgramScripts from "./tabs/ProgramScripts.jsx";
// import LibraryTab from "./tabs/LibraryTab.jsx";   // tab hidden for now (see TABS)
import AnalyticsTab from "./tabs/AnalyticsTab.jsx";
// import AuditTab from "./tabs/AuditTab.jsx";   // tab hidden for now (see TABS)
import UsersTab from "./tabs/UsersTab.jsx";

const ss = {
  get: (k) => { try { return sessionStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { sessionStorage.setItem(k, v); } catch { /* private mode */ } },
  del: (k) => { try { sessionStorage.removeItem(k); } catch { /* ignore */ } },
};

/** `perm`: the permission needed to see the tab (api/auth.py PERMISSIONS); `unless`: hidden for users who
    also have this permission (e.g. RJs get "Program scripts", admins find it inside Script review). */
const tabVisible = (t, perms) => perms.includes(t.perm) && !(t.unless && perms.includes(t.unless));
const TABS = [
  { id: "onair", label: "On air", perm: "onair.control", Panel: OnAirTab },
  { id: "live", label: "Live", perm: "status.view", Panel: LiveTab },
  { id: "scripts", label: "Script review", perm: "scripts.view", count: "scripts", Panel: ScriptsTab },
  // Hidden for now - uncomment (and its import above) to show the tab again:
  // { id: "requests", label: "Requests", perm: "requests.view", count: "requests", Panel: RequestsTab },
  // Hidden for now - uncomment (and its import above) to show the tab again:
  // { id: "escalations", label: "Escalations", perm: "requests.view", count: "escalations", Panel: EscalationsTab },
  { id: "programs", label: "Programs", perm: "content.view", Panel: ProgramsTab },
  { id: "songs", label: "Songs", perm: "songs.view", Panel: SongsTab },
  { id: "airjs", label: "AI RJs", perm: "airj.view", Panel: AirjTab },
  { id: "myscripts", label: "Program scripts", perm: "script.edit", unless: "scripts.view", Panel: ProgramScripts },
  { id: "content", label: "Content", perm: "content.view", Panel: ContentTab },
  // Hidden for now - uncomment (and its import above) to show the tab again:
  // { id: "library", label: "Library & clocks", perm: "library.view", Panel: LibraryTab },
  { id: "analytics", label: "Analytics", perm: "analytics.view", Panel: AnalyticsTab },
  // Hidden for now - uncomment (and its import above) to show the tab again:
  // { id: "audit", label: "Audit & privacy", perm: "audit.view", Panel: AuditTab },
  { id: "users", label: "Users", perm: "users.manage", Panel: UsersTab },
];

const DISABLED_MSG = "The admin console is not set up yet: no admin account exists. " +
  "Create the first one on the station machine with ./airj admin create.";

export default function AdminApp() {
  const authRef = useRef({ token: ss.get("airj_token") || "", actor: ss.get("airj_actor") || "" });
  const [view, setView] = useState("checking");   // checking | login | password | app
  const [me, setMe] = useState(null);
  const [loginMsg, setLoginMsg] = useState("");
  const [tab, setTab] = useState("live");
  const [counts, setCounts] = useState({});
  const [flashMsg, setFlashMsg] = useState(null);
  const [changingPw, setChangingPw] = useState(false);
  const flashTimer = useRef(null);

  const clearToken = () => {
    authRef.current = { token: "", actor: "" };
    ss.del("airj_token"); ss.del("airj_actor");
  };

  const toLogin = useCallback((msg) => {
    clearToken();
    setMe(null);
    setLoginMsg(msg || "");
    setView("login");
  }, []);

  const toPasswordChange = useCallback(() => setView("password"), []);

  const api = useMemo(() => createAdminApi(() => authRef.current, toLogin, toPasswordChange), [toLogin, toPasswordChange]);

  const flash = useCallback((text, bad) => {
    setFlashMsg({ text, bad: !!bad });
    clearTimeout(flashTimer.current);
    flashTimer.current = setTimeout(() => setFlashMsg(null), 5000);
  }, []);
  useEffect(() => () => clearTimeout(flashTimer.current), []);
  // Phones: the tab bar scrolls sideways; keep the selected tab fully in view.
  useEffect(() => {
    const el = document.querySelector('nav.tabs [aria-selected="true"]');
    if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [tab, view]);
  // Optional error tracking (ENG-063): only when the API hands out a browser DSN.
  useEffect(() => { publicApi("/api/station").then((st) => initSentry(st, "admin"), () => {}); }, []);

  const enter = useCallback((m) => {
    setMe(m);
    const first = TABS.find((t) => tabVisible(t, m.permissions));
    setTab((cur) => (TABS.some((t) => t.id === cur && tabVisible(t, m.permissions)) ? cur : first ? first.id : "live"));
    setView(m.user.must_change_password ? "password" : "app");
  }, []);

  // On load: is there a live session cookie (or an emergency token in this tab)?
  useEffect(() => {
    if (view !== "checking") return;
    authApi("/me", { auth: authRef.current }).then(enter, (err) => {
      clearToken();
      setLoginMsg(err.status === 503 ? DISABLED_MSG : "");
      setView("login");
    });
  }, [view, enter]);

  async function signIn(email, password) {
    clearToken();
    try {
      enter(await authApi("/login", { json: { email, password } }));
      setLoginMsg("");
    } catch (err) {
      setLoginMsg(err.status === 503 ? DISABLED_MSG : err.message);
    }
  }

  async function tokenSignIn(token, actor) {
    authRef.current = { token, actor };
    try {
      const m = await authApi("/me", { auth: authRef.current });
      ss.set("airj_token", token); ss.set("airj_actor", actor);
      enter(m);
      setLoginMsg("");
    } catch (err) {
      clearToken();
      setLoginMsg(err.status === 503 ? DISABLED_MSG : err.status === 401 ? "Wrong token, or the emergency token is turned off." : err.message);
    }
  }

  async function signOut() {
    if (!authRef.current.token) {
      try { await authApi("/logout", { method: "POST" }); } catch { /* already signed out */ }
    }
    toLogin("You are signed out.");
  }

  async function passwordChanged(msg) {
    setChangingPw(false);
    try {
      enter(await authApi("/me"));
      flash(msg);
    } catch {
      toLogin(msg + " Please sign in again.");
    }
  }

  const can = useCallback((perm) => !!(me && me.permissions.includes(perm)), [me]);
  const ctx = useMemo(() => ({ api, flash, setCounts, getAuth: () => authRef.current, me, can }), [api, flash, me, can]);

  if (view === "checking") return null;
  if (view === "login") return <Login message={loginMsg} onSignIn={signIn} onTokenSignIn={tokenSignIn} />;
  if (view === "password" || changingPw) {
    return <ChangePassword forced={view === "password"} onDone={passwordChanged}
      minLength={(me && me.password_min_length) || 10}
      onCancel={view === "password" ? signOut : () => setChangingPw(false)} />;
  }

  const visible = TABS.filter((t) => tabVisible(t, (me && me.permissions) || []));
  const viaToken = me && me.via === "token";

  return (
    <AdminContext.Provider value={ctx}>
      <main id="app" className="wrap admin">
        <header className="row admin-head" style={{ marginBottom: 12 }}>
          <h1 className="grow" style={{ margin: 0 }}>AI-RJ Console</h1>
          <span id="who" className="chip" title={me.user.email || "emergency admin token"}>{me.user.name}</span>
          <span id="role" className={"chip" + (viaToken ? " warn" : "")}>{viaToken ? "Emergency token" : me.user.role_label}</span>
          {!viaToken ? <button id="change-pw" onClick={() => setChangingPw(true)}>Change password</button> : null}
          <button id="logout" onClick={signOut}>Sign out</button>
        </header>
        {viaToken ? <div className="notice bad" role="note">Signed in with the emergency admin token. Use a named account for normal work so the audit log shows who did what.</div> : null}
        <nav className="tabs" role="tablist">
          {visible.map((t) => (
            <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}>
              {t.label}{t.count ? <> <span className="chip">{counts[t.count] || ""}</span></> : null}
            </button>
          ))}
        </nav>
        <div id="flash" className={"notice " + (flashMsg && flashMsg.bad ? "bad" : "ok")} role="status" hidden={!flashMsg}>
          {flashMsg ? flashMsg.text : ""}
        </div>
        {/* Panels stay mounted (hidden) so filters, open files and edits survive tab switches. */}
        {visible.map(({ id, Panel }) => (
          <section key={id} data-panel={id} hidden={tab !== id}>
            <Panel active={tab === id} />
          </section>
        ))}
      </main>
    </AdminContext.Provider>
  );
}
