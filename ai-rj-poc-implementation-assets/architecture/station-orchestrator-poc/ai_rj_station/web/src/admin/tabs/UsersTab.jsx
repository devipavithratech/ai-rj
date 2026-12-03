/* Admin accounts (AIRJ-110): create accounts, assign roles, reset passwords, unlock, deactivate and
   sign out. Super Admin only (users.manage). The API refuses to remove the last active Super Admin and
   refuses to demote or deactivate yourself. */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { fmtTime } from "../../lib/format.js";
import { StackTable } from "../components.jsx";

const EMPTY = { email: "", name: "", role: "rj", password: "", must_change_password: true };

export default function UsersTab({ active }) {
  const { api, flash, me } = useAdmin();
  const act = useAct();
  const [data, setData] = useState(null);
  const [form, setForm] = useState(EMPTY);

  const load = async () => setData(await api("/api/admin/users"));
  useTabLoader(active, load);

  const minLen = (data && data.password_min_length) || 10;
  const roles = (data && data.roles) || [];
  const myId = me && me.user && me.user.id;

  const create = act(async (e) => {
    e.preventDefault();
    const u = await api("/api/admin/users", { method: "POST", json: form });
    setForm(EMPTY);
    await load();
    flash(`Account created for ${u.email}. Give them the temporary password through a private channel.`);
  });

  const patch = (u, body, msg) => act(async () => {
    await api(`/api/admin/users/${u.id}`, { method: "PATCH", json: body });
    await load();
  }, msg);

  const resetPw = (u) => act(async () => {
    const pw = prompt(`New temporary password for ${u.email} (at least ${minLen} characters).\n` +
      "They must choose their own password at the next sign-in, and all their sessions end now.");
    if (pw === null) return false;
    await api(`/api/admin/users/${u.id}/password`, { method: "POST", json: { password: pw, must_change_password: true } });
    await load();
  }, "Password reset");

  const unlock = (u) => act(async () => {
    await api(`/api/admin/users/${u.id}/unlock`, { method: "POST" });
    await load();
  }, "Account unlocked");

  const revoke = (u) => act(async () => {
    if (!confirm(`Sign ${u.email} out of every browser now?`)) return false;
    const r = await api(`/api/admin/users/${u.id}/revoke-sessions`, { method: "POST" });
    await load();
    flash(`${r.revoked} session(s) ended`);
  });

  const toggleActive = (u) => {
    if (u.is_active && !confirm(`Deactivate ${u.email}? They are signed out now and cannot sign in until reactivated.`)) {
      return () => { };
    }
    return patch(u, { is_active: !u.is_active }, u.is_active ? "Account deactivated" : "Account reactivated");
  };

  return (
    <>
      <div className="panel"><h2>Admin accounts</h2><div className="scroll-x"><StackTable>
        <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th><th>Last sign-in</th><th>Sessions</th><th>Actions</th></tr></thead>
        <tbody id="users">
          {data && data.users.length === 0 ? <tr><td className="empty" colSpan={7}>No accounts yet.</td></tr> : null}
          {data && data.users.map((u) => (
            <tr key={u.id}>
              <td>{u.name}{u.id === myId ? <> <span className="chip">you</span></> : null}</td>
              <td>{u.email}</td>
              <td>
                <select aria-label={`Role for ${u.email}`} value={u.role} disabled={u.id === myId}
                  onChange={(e) => patch(u, { role: e.target.value }, "Role updated")()}>
                  {roles.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
                </select>
              </td>
              <td>
                {u.is_active ? <span className="chip">active</span> : <span className="chip bad">inactive</span>}
                {u.locked ? <> <span className="chip bad">locked</span></> : null}
                {u.must_change_password ? <> <span className="chip warn">must change password</span></> : null}
              </td>
              <td><small>{u.last_login_at ? fmtTime(u.last_login_at) : "never"}</small></td>
              <td>{u.active_sessions}</td>
              <td className="row">
                <button onClick={resetPw(u)}>Reset password</button>
                {u.locked ? <button onClick={unlock(u)}>Unlock</button> : null}
                <button onClick={revoke(u)} disabled={!u.active_sessions}>Sign out</button>
                {u.id !== myId ? <button className={u.is_active ? "danger" : ""} onClick={() => toggleActive(u)()}>
                  {u.is_active ? "Deactivate" : "Reactivate"}</button> : null}
              </td>
            </tr>
          ))}
        </tbody>
      </StackTable></div></div>

      <div className="grid" style={{ marginTop: 16 }}>
        <form id="user-form" className="panel stack" onSubmit={create}>
          <h2>Add an account</h2>
          <div className="form-grid">
            <div><label htmlFor="nu-name">Name</label>
              <input id="nu-name" required maxLength={80} value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} /></div>
            <div><label htmlFor="nu-email">Email</label>
              <input id="nu-email" type="email" required maxLength={254} autoComplete="off" value={form.email} onChange={(e) => setForm((f) => ({ ...f, email: e.target.value }))} /></div>
            <div><label htmlFor="nu-role">Role</label>
              <select id="nu-role" value={form.role} onChange={(e) => setForm((f) => ({ ...f, role: e.target.value }))}>
                {roles.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
              </select></div>
            <div><label htmlFor="nu-password">Temporary password (at least {minLen} characters)</label>
              <input id="nu-password" type="password" required minLength={minLen} maxLength={256} autoComplete="new-password" value={form.password} onChange={(e) => setForm((f) => ({ ...f, password: e.target.value }))} /></div>
          </div>
          <label className="check"><input type="checkbox" checked={form.must_change_password}
            onChange={(e) => setForm((f) => ({ ...f, must_change_password: e.target.checked }))} />
            <span>Ask them to choose their own password at the first sign-in (recommended)</span></label>
          <div className="row"><button className="primary" type="submit">Create account</button></div>
        </form>

        <div className="panel stack">
          <h2>Roles</h2>
          {roles.map((r) => (
            <details key={r.id}>
              <summary><b>{r.label}</b> <small className="muted">{r.description}</small></summary>
              <ul>{r.permissions.map((p) => <li key={p}><code>{p}</code> <small className="muted">{data.permissions[p]}</small></li>)}</ul>
            </details>
          ))}
        </div>
      </div>
    </>
  );
}
