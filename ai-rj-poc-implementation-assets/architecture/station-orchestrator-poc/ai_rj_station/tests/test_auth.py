"""Admin accounts, sessions and role-based access (api/auth.py, AIRJ-107..110, 147..149).
No network; temp SQLite store and temp DATA_DIR / CONTENT_DIR.
Run: cd tests && python -m unittest test_auth -v"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
sys.path.insert(0, str(ROOT / "api"))
os.environ["ANALYTICS_POLL"] = "0"

try:
    from fastapi.routing import APIRoute
    from fastapi.testclient import TestClient
    import app as api_app
    import auth
    import manage_users
    from api_state import Settings
    from models.store import Store
    HAVE_API = True
except ImportError:
    HAVE_API = False

TOKEN = "test-admin-token"
CSRF = {"X-Requested-With": "airj-admin"}
PW = "correct horse battery"


@unittest.skipUnless(HAVE_API, "fastapi/httpx not installed")
class AuthBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "data").mkdir()
        self.content = self.tmp / "content"
        shutil.copytree(ROOT / "content", self.content)
        self.store = Store(self.tmp / "test.db")
        s = Settings.from_env(self.tmp / "data", self.content)
        s.admin_token, s.internal_token, s.analytics_poll = TOKEN, "", False
        s.admin_token_enabled, s.cookie_secure = True, "0"
        s.bootstrap_email = s.bootstrap_password = ""
        self.settings = s
        self.app = api_app.create_app(store=self.store, settings=s, background=False)
        self.ctx = self.app.state.ctx
        self.c = TestClient(self.app)

    def tearDown(self):
        self.c.close()
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self, email, role="super_admin", password=PW, must_change=False):
        return auth.create_user(self.ctx, email=email, name=email.split("@")[0].title(), role=role,
                                password=password, actor="test", must_change_password=must_change)

    def login(self, email, password=PW, client=None):
        client = client or self.c
        return client.post("/api/auth/login", json={"email": email, "password": password}, headers=CSRF)

    def client_as(self, email, role, **kw):
        self.make(email, role, **kw)
        cl = TestClient(self.app)
        self.addCleanup(cl.close)
        r = self.login(email, client=cl)
        self.assertEqual(r.status_code, 200, r.text)
        return cl


class TestPasswords(AuthBase):
    def test_hash_roundtrip_and_salting(self):
        h1, h2 = auth.hash_password("s3cret-pass"), auth.hash_password("s3cret-pass")
        self.assertNotEqual(h1, h2)
        self.assertTrue(h1.startswith("scrypt$"))
        self.assertTrue(auth.verify_password("s3cret-pass", h1))
        self.assertFalse(auth.verify_password("wrong", h1))
        self.assertFalse(auth.verify_password("x", "garbage"))
        self.assertFalse(auth.verify_password("x", None))

    def test_create_validation(self):
        with self.assertRaises(ValueError):
            self.make("not-an-email")
        with self.assertRaises(ValueError):
            self.make("a@b.c", password="short")
        with self.assertRaises(ValueError):
            self.make("a@b.c", role="god")
        with self.assertRaises(ValueError):
            self.make("same@x.io", password="same@x.io")
        self.make("Mixed@Case.IO")
        self.assertIsNotNone(auth.get_user_by_email(self.ctx, "mixed@case.io"))
        with self.assertRaises(ValueError):
            self.make("mixed@case.io")              # duplicate (case-insensitive)


class TestLogin(AuthBase):
    def test_login_me_logout(self):
        self.make("boss@radio.fm")
        r = self.login("Boss@Radio.FM")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["user"]["role"], "super_admin")
        self.assertIn("users.manage", r.json()["permissions"])
        cookie = r.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        self.assertIn("path=/api", cookie)
        me = self.c.get("/api/auth/me")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["via"], "session")
        self.assertEqual(self.c.get("/api/admin/status").status_code, 200)
        self.assertEqual(self.c.post("/api/auth/logout", headers=CSRF).status_code, 200)
        self.assertEqual(self.c.get("/api/auth/me").status_code, 401)
        actions = [a["action"] for a in self.store.audit_log()]
        self.assertIn("auth.login", actions)
        self.assertIn("auth.logout", actions)

    def test_session_cookie_is_revoked_server_side(self):
        self.make("boss@radio.fm")
        raw = self.login("boss@radio.fm").cookies.get(auth.COOKIE)
        self.c.post("/api/auth/logout", headers=CSRF)
        other = TestClient(self.app, cookies={auth.COOKIE: raw})      # replaying the old cookie
        self.addCleanup(other.close)
        self.assertEqual(other.get("/api/admin/status").status_code, 401)

    def test_wrong_password_unknown_email_inactive_are_indistinguishable(self):
        self.make("a@radio.fm")
        self.make("off@radio.fm")
        auth.update_user(self.ctx, auth.get_user_by_email(self.ctx, "off@radio.fm")["id"], actor="t", is_active=False)
        for email, pw in (("a@radio.fm", "wrong-password"), ("nobody@radio.fm", PW), ("off@radio.fm", PW)):
            r = self.login(email, pw)
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.json()["detail"], "Invalid email or password.")

    def test_lockout_after_failures_and_unlock(self):
        self.settings.max_failed_logins = 3
        u = self.make("a@radio.fm")
        for _ in range(3):
            self.assertEqual(self.login("a@radio.fm", "nope-nope-nope").status_code, 401)
        r = self.login("a@radio.fm")                       # right password, but locked
        self.assertEqual(r.status_code, 429)
        self.assertIn("locked", r.json()["detail"])
        self.assertIn("auth.locked", [a["action"] for a in self.store.audit_log()])
        auth.unlock_user(self.ctx, u["id"], actor="test")
        self.assertEqual(self.login("a@radio.fm").status_code, 200)

    def test_success_resets_failure_count(self):
        self.settings.max_failed_logins = 3
        self.make("a@radio.fm")
        self.login("a@radio.fm", "nope-nope-nope")
        self.login("a@radio.fm", "nope-nope-nope")
        self.assertEqual(self.login("a@radio.fm").status_code, 200)
        self.assertEqual(auth.get_user_by_email(self.ctx, "a@radio.fm")["failed_logins"], 0)

    def test_per_ip_rate_limit(self):
        self.ctx.login_limiter.capacity = 2
        self.ctx.login_limiter.buckets.clear()
        for _ in range(2):
            self.login("x@radio.fm", "whatever-pass")
        self.assertEqual(self.login("x@radio.fm", "whatever-pass").status_code, 429)

    def test_csrf_header_required_for_login_and_cookie_writes(self):
        self.make("a@radio.fm")
        r = self.c.post("/api/auth/login", json={"email": "a@radio.fm", "password": PW})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.login("a@radio.fm").status_code, 200)
        self.assertEqual(self.c.post("/api/admin/skip").status_code, 403)              # no header
        self.assertEqual(self.c.post("/api/admin/skip", headers=CSRF).status_code, 200)
        self.assertEqual(self.c.get("/api/admin/status").status_code, 200)            # reads need none

    def test_idle_and_absolute_expiry(self):
        self.make("a@radio.fm")
        self.login("a@radio.fm")
        real_now = auth._now()
        with mock.patch.object(auth, "_now", return_value=real_now + timedelta(minutes=self.settings.session_idle_min + 1)):
            self.assertEqual(self.c.get("/api/auth/me").status_code, 401)
        with mock.patch.object(auth, "_now", return_value=real_now + timedelta(hours=self.settings.session_max_hours + 1)):
            self.assertEqual(self.c.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.c.get("/api/auth/me").status_code, 200)

    def test_deactivation_ends_sessions_immediately(self):
        self.make("root@radio.fm")
        op = self.client_as("op@radio.fm", "rj")
        uid = auth.get_user_by_email(self.ctx, "op@radio.fm")["id"]
        auth.update_user(self.ctx, uid, actor="test", is_active=False)
        self.assertEqual(op.get("/api/admin/status").status_code, 401)

    def test_role_change_applies_to_open_sessions(self):
        self.make("root@radio.fm")
        v = self.client_as("v@radio.fm", "viewer")
        self.assertEqual(v.post("/api/admin/skip", headers=CSRF).status_code, 403)
        auth.update_user(self.ctx, auth.get_user_by_email(self.ctx, "v@radio.fm")["id"], actor="t", role="super_admin")
        self.assertEqual(v.post("/api/admin/skip", headers=CSRF).status_code, 200)


class TestForcedPasswordChange(AuthBase):
    def test_must_change_blocks_admin_api_until_changed(self):
        self.make("new@radio.fm", must_change=True)
        r = self.login("new@radio.fm")
        self.assertTrue(r.json()["user"]["must_change_password"])
        blocked = self.c.get("/api/admin/status")
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json()["detail"]["code"], "password_change_required")
        bad = self.c.post("/api/auth/change-password", headers=CSRF,
                          json={"current_password": "wrong-one", "new_password": "brand new secret"})
        self.assertEqual(bad.status_code, 400)
        same = self.c.post("/api/auth/change-password", headers=CSRF,
                           json={"current_password": PW, "new_password": PW})
        self.assertEqual(same.status_code, 400)
        ok = self.c.post("/api/auth/change-password", headers=CSRF,
                         json={"current_password": PW, "new_password": "brand new secret"})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(self.c.get("/api/admin/status").status_code, 200)       # same session continues
        self.assertFalse(self.c.get("/api/auth/me").json()["user"]["must_change_password"])

    def test_password_change_signs_out_other_sessions(self):
        self.make("a@radio.fm")
        other = TestClient(self.app)
        self.addCleanup(other.close)
        self.login("a@radio.fm", client=other)
        self.login("a@radio.fm")
        self.c.post("/api/auth/change-password", headers=CSRF,
                    json={"current_password": PW, "new_password": "another long one"})
        self.assertEqual(other.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.c.get("/api/auth/me").status_code, 200)

    def test_token_has_no_password(self):
        r = self.c.post("/api/auth/change-password", headers={"Authorization": f"Bearer {TOKEN}"},
                        json={"current_password": "x", "new_password": "y" * 12})
        self.assertEqual(r.status_code, 400)


class TestBreakGlassToken(AuthBase):
    def test_token_is_super_admin_with_actor_name(self):
        r = self.c.get("/api/auth/me", headers={"Authorization": f"Bearer {TOKEN}", "X-Actor": "Ops Lead"})
        self.assertEqual(r.json()["via"], "token")
        self.assertEqual(r.json()["user"]["role"], "super_admin")
        h = {"Authorization": f"Bearer {TOKEN}", "X-Actor": "Ops Lead"}
        self.assertEqual(self.c.post("/api/admin/skip", headers=h).status_code, 200)   # no CSRF header needed
        self.assertEqual(self.store.audit_log(1)[0]["actor"], "admin:Ops Lead")

    def test_token_can_be_disabled(self):
        self.make("a@radio.fm")
        self.settings.admin_token_enabled = False
        self.assertEqual(self.c.get("/api/admin/status", headers={"Authorization": f"Bearer {TOKEN}"}).status_code, 401)

    def test_503_only_when_no_way_to_sign_in(self):
        self.settings.admin_token = ""
        self.assertEqual(self.c.get("/api/admin/status").status_code, 503)
        self.make("a@radio.fm")
        self.assertEqual(self.c.get("/api/admin/status").status_code, 401)


class TestRoleMatrix(AuthBase):
    def test_every_admin_route_has_a_permission(self):
        missing = []
        for r in self.app.routes:
            if isinstance(r, APIRoute) and r.path.startswith("/api/admin"):
                for m in r.methods:
                    if (m, r.path) not in auth.ROUTE_PERMISSIONS:
                        missing.append(f"{m} {r.path}")
        self.assertEqual(missing, [], "map these routes in auth.ROUTE_PERMISSIONS")
        routes = {(m, r.path) for r in self.app.routes if isinstance(r, APIRoute) for m in r.methods}
        self.assertEqual([k for k in auth.ROUTE_PERMISSIONS if k not in routes], [], "stale entries")
        self.assertTrue(set(auth.ROUTE_PERMISSIONS.values()) <= set(auth.PERMISSIONS))

    def test_role_permissions(self):
        self.make("root@radio.fm")
        cases = {
            "viewer": {"allow": [("GET", "/api/admin/status"), ("GET", "/api/admin/segments"),
                                 ("GET", "/api/admin/library"), ("GET", "/api/admin/analytics"),
                                 ("GET", "/api/admin/content")],
                       "deny": [("POST", "/api/admin/skip"), ("POST", "/api/admin/segments/1/approve"),
                                ("PUT", "/api/admin/content/file?path=station.yaml"), ("GET", "/api/admin/audit"),
                                ("GET", "/api/admin/users"), ("POST", "/api/admin/privacy/purge")]},
            "rj": {"allow": [("GET", "/api/admin/onair/state"), ("GET", "/api/admin/songs"),
                             ("GET", "/api/admin/program-scripts")],
                   "deny": [("POST", "/api/admin/skip"), ("GET", "/api/admin/requests"), ("GET", "/api/admin/airjs"),
                            ("PUT", "/api/admin/content/file?path=station.yaml"), ("GET", "/api/admin/programs"),
                            ("POST", "/api/admin/library/upload"), ("GET", "/api/admin/audit"),
                            ("GET", "/api/admin/users")]},
            "program_manager": {"allow": [("GET", "/api/admin/clocks"), ("GET", "/api/admin/personas")],
                                "deny": [("POST", "/api/admin/skip"), ("POST", "/api/admin/segments/1/approve"),
                                         ("POST", "/api/admin/requests/1/approve"), ("GET", "/api/admin/users"),
                                         ("POST", "/api/admin/privacy/purge")]},
        }
        for role, case in cases.items():
            cl = self.client_as(f"{role}@radio.fm", role)
            for method, path in case["allow"]:
                r = cl.request(method, path, headers=CSRF)
                self.assertNotIn(r.status_code, (401, 403), f"{role} {method} {path}: {r.text}")
            for method, path in case["deny"]:
                r = cl.request(method, path, headers=CSRF, json={"content": "x"})
                self.assertEqual(r.status_code, 403, f"{role} {method} {path}")
                self.assertEqual(r.json()["detail"]["code"], "forbidden")
        root = TestClient(self.app)
        self.addCleanup(root.close)
        self.login("root@radio.fm", client=root)
        for path in ("/api/admin/audit", "/api/admin/users", "/api/admin/consents"):
            self.assertEqual(root.get(path).status_code, 200, path)

    def test_program_manager_can_save_content(self):
        self.make("root@radio.fm")
        pm = self.client_as("pm@radio.fm", "program_manager")
        f = pm.get("/api/admin/content/file?path=station.yaml").json()
        r = pm.put("/api/admin/content/file?path=station.yaml", headers=CSRF, json={"content": f["content"]})
        self.assertEqual(r.status_code, 200, r.text)
        actors = {a["actor"] for a in self.store.audit_log(20) if a["action"] == "content.save"}
        self.assertIn("user:pm@radio.fm", actors)


class TestUserManagement(AuthBase):
    def setUp(self):
        super().setUp()
        self.root = self.make("root@radio.fm")
        self.login("root@radio.fm")

    def test_create_list_update_reset(self):
        r = self.c.post("/api/admin/users", headers=CSRF, json={
            "email": "op@radio.fm", "name": "Op", "role": "rj", "password": "temporary-pass-1"})
        self.assertEqual(r.status_code, 201, r.text)
        uid = r.json()["id"]
        self.assertTrue(r.json()["must_change_password"])
        listing = self.c.get("/api/admin/users").json()
        self.assertEqual({u["email"] for u in listing["users"]}, {"root@radio.fm", "op@radio.fm"})
        self.assertEqual({r["id"] for r in listing["roles"]}, set(auth.ROLES))
        self.assertNotIn("password_hash", listing["users"][0])
        dup = self.c.post("/api/admin/users", headers=CSRF, json={
            "email": "OP@radio.fm", "name": "Op", "role": "rj", "password": "temporary-pass-1"})
        self.assertEqual(dup.status_code, 400)
        removed = self.c.post("/api/admin/users", headers=CSRF, json={      # the operator role is gone
            "email": "old@radio.fm", "name": "Old", "role": "operator", "password": "temporary-pass-1"})
        self.assertEqual(removed.status_code, 400)
        self.assertNotIn("operator", {r["id"] for r in listing["roles"]})
        r = self.c.patch(f"/api/admin/users/{uid}", headers=CSRF, json={"role": "viewer", "name": "Operator 1"})
        self.assertEqual(r.json()["role"], "viewer")
        r = self.c.post(f"/api/admin/users/{uid}/password", headers=CSRF, json={"password": "another-temp-2"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["must_change_password"])
        self.assertEqual(self.c.post(f"/api/admin/users/{uid}/unlock", headers=CSRF).status_code, 200)
        self.assertEqual(self.c.post(f"/api/admin/users/{uid}/revoke-sessions", headers=CSRF).json(), {"revoked": 0})
        self.assertEqual(self.c.patch("/api/admin/users/9999", headers=CSRF, json={"name": "x"}).status_code, 404)
        actions = {a["action"] for a in self.store.audit_log(50)}
        self.assertTrue({"user.create", "user.update", "user.password_reset", "user.unlock",
                         "user.sessions_revoked"} <= actions)

    def test_last_super_admin_and_self_guards(self):
        me = self.root["id"]
        r = self.c.patch(f"/api/admin/users/{me}", headers=CSRF, json={"role": "viewer"})
        self.assertEqual(r.status_code, 400)
        r = self.c.patch(f"/api/admin/users/{me}", headers=CSRF, json={"is_active": False})
        self.assertEqual(r.status_code, 400)
        other = self.make("second@radio.fm")
        # another Super Admin can be demoted while one remains
        self.assertEqual(self.c.patch(f"/api/admin/users/{other['id']}", headers=CSRF,
                                      json={"role": "viewer"}).status_code, 200)
        # CLI (no acting user) still cannot remove the last Super Admin
        with self.assertRaises(ValueError):
            auth.update_user(self.ctx, me, actor="cli", role="viewer")

    def test_weak_password_rejected(self):
        r = self.c.post("/api/admin/users", headers=CSRF, json={
            "email": "x@radio.fm", "name": "X", "role": "viewer", "password": "short"})
        self.assertEqual(r.status_code, 400)


class TestBootstrapAndCli(AuthBase):
    def test_bootstrap_creates_first_super_admin_once(self):
        self.settings.bootstrap_email, self.settings.bootstrap_password = "first@radio.fm", "bootstrap-pass-1"
        u = auth.bootstrap(self.ctx)
        self.assertEqual(u["role"], "super_admin")
        self.assertTrue(u["must_change_password"])
        self.settings.bootstrap_email = "second@radio.fm"
        self.assertIsNone(auth.bootstrap(self.ctx))          # accounts exist: never touched again
        self.assertIsNone(auth.get_user_by_email(self.ctx, "second@radio.fm"))

    def test_bootstrap_runs_on_app_startup(self):
        self.settings.bootstrap_email, self.settings.bootstrap_password = "first@radio.fm", "bootstrap-pass-1"
        with TestClient(self.app):                           # runs the lifespan
            pass
        self.assertIsNotNone(auth.get_user_by_email(self.ctx, "first@radio.fm"))

    def run_cli(self, *argv, stdin=""):
        env = {"DATABASE_URL": "", "DATA_DIR": str(self.tmp / "data"), "CONTENT_DIR": str(self.content)}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch("sys.stdin", io.StringIO(stdin)), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            rc = manage_users.main(list(argv))
        return rc, out.getvalue() + err.getvalue()

    def test_cli_create_list_role_password(self):
        rc, out = self.run_cli("create", "--email", "cli@radio.fm", "--name", "Cli", "--password-stdin",
                               stdin="cli-password-1\n")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("list")
        self.assertIn("cli@radio.fm", out)
        self.assertIn("must change password", out)
        rc, out = self.run_cli("set-role", "--email", "cli@radio.fm", "--role", "viewer")
        self.assertEqual(rc, 1)                               # last Super Admin
        self.assertIn("last active Super Admin", out)
        rc, out = self.run_cli("set-password", "--email", "cli@radio.fm", "--password-stdin", "--no-force-change",
                               stdin="cli-password-2\n")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("roles")
        self.assertIn("program_manager", out)


if __name__ == "__main__":
    unittest.main()
