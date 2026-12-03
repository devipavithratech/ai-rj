"""Vault secret source (ENG-099): python -m pytest -q tests/test_vault_secrets.py   (no Vault needed:
the HTTP layer is faked; ops/check_configs.sh + the dev overlay exercise a real Vault)."""
import io
import json
import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "orchestrator"))
import vault_secrets as vs  # noqa: E402


class FakeVault:
    """Minimal Vault HTTP API: approle login, kv v2 read, policy = read-only."""

    def __init__(self, data, role=("rid", "sid")):
        self.data, self.role = dict(data), role
        self.calls = []
        self.down = False
        self.tokens = {"root"}

    def __call__(self, req, timeout):
        path = req.full_url.split("/v1/", 1)[1]
        self.calls.append((req.get_method(), path, req.headers.get("X-vault-token")))
        if self.down:
            raise urllib.error.URLError("connection refused")
        if path == "auth/approle/login":
            body = json.loads(req.data)
            if (body["role_id"], body["secret_id"]) != self.role:
                raise urllib.error.HTTPError(req.full_url, 400, "bad role", {}, io.BytesIO(b'{"errors":["invalid"]}'))
            tok = f"s.{len(self.tokens)}"
            self.tokens.add(tok)
            return io.BytesIO(json.dumps({"auth": {"client_token": tok}}).encode())
        if req.headers.get("X-vault-token") not in self.tokens:
            raise urllib.error.HTTPError(req.full_url, 403, "denied", {}, io.BytesIO(b'{"errors":["permission denied"]}'))
        if path == "secret/data/ai-rj" and req.get_method() == "GET":
            return io.BytesIO(json.dumps({"data": {"data": self.data, "metadata": {"version": 1}}}).encode())
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, io.BytesIO(b"{}"))


class VaultClientTests(unittest.TestCase):
    def make(self, fake, **kw):
        now = [0.0]
        c = vs.VaultClient("http://vault:8200", opener=fake, clock=lambda: now[0], **kw)
        return c, now

    def test_approle_login_then_kv_read_with_name_mapping(self):
        fake = FakeVault({"icecast_source_password": "pw1", "ADMIN_TOKEN": "adm"})
        c, _ = self.make(fake, role_id="rid", secret_id="sid")
        self.assertEqual(c.get("ICECAST_SOURCE_PASSWORD"), "pw1")      # lower-case key
        self.assertEqual(c.get("ADMIN_TOKEN"), "adm")                  # exact key
        self.assertIsNone(c.get("MISSING"))
        self.assertEqual([m for m, *_ in fake.calls], ["POST", "GET"])  # one login, one read (cached)

    def test_cache_ttl_picks_up_rotation(self):
        fake = FakeVault({"internal_token": "old"})
        c, now = self.make(fake, token="root", cache_ttl_s=60)
        self.assertEqual(c.get("INTERNAL_TOKEN"), "old")
        fake.data["internal_token"] = "new"
        now[0] = 30
        self.assertEqual(c.get("INTERNAL_TOKEN"), "old")
        now[0] = 61
        self.assertEqual(c.get("INTERNAL_TOKEN"), "new")

    def test_expired_login_token_relogs_once(self):
        fake = FakeVault({"k": "v"})
        c, _ = self.make(fake, role_id="rid", secret_id="sid")
        c.get("k")
        fake.tokens = {"root"}                                         # Vault forgot our token (TTL)
        c.read_all(force=True)
        self.assertEqual([m for m, *_ in fake.calls], ["POST", "GET", "GET", "POST", "GET"])

    def test_no_credentials_is_an_error(self):
        c, _ = self.make(FakeVault({}))
        with self.assertRaises(vs.VaultError):
            c.get("x")

    def test_namespace_header(self):
        fake = FakeVault({"k": "v"})
        seen = []

        def opener(req, timeout):
            seen.append(req.headers.get("X-vault-namespace"))
            return fake(req, timeout)
        c, _ = self.make(opener, token="root", namespace="admin/station")
        c.get("k")
        self.assertEqual(seen, ["admin/station"])


class ModuleFunctionTests(unittest.TestCase):
    def setUp(self):
        vs.reset()
        self.addCleanup(vs.reset)

    def env(self, **kw):
        base = {k: v for k, v in os.environ.items() if not k.startswith("VAULT_")}
        return mock.patch.dict(os.environ, {**base, **kw}, clear=True)

    def test_unconfigured_returns_none_without_network(self):
        with self.env():
            self.assertIsNone(vs.vault_secret("ANYTHING"))

    def test_outage_falls_back_unless_required(self):
        fake = FakeVault({"k": "v"})
        fake.down = True
        with self.env(VAULT_ADDR="http://vault:8200", VAULT_TOKEN="root"):
            vs.client()._opener = fake
            with self.assertLogs("vault", "WARNING"):
                self.assertIsNone(vs.vault_secret("K"))
        vs.reset()
        with self.env(VAULT_ADDR="http://vault:8200", VAULT_TOKEN="root", VAULT_REQUIRED="1"):
            vs.client()._opener = fake
            with self.assertRaises(vs.VaultError):
                vs.vault_secret("K")

    def test_render_writes_files_for_file_consumers(self):
        import tempfile
        fake = FakeVault({"icecast_source_password": "pw", "harbor_password": "hb"})
        with tempfile.TemporaryDirectory() as tmp, self.env(VAULT_ADDR="http://vault:8200", VAULT_TOKEN="root"):
            vs.client()._opener = fake
            paths = vs.render(["ICECAST_SOURCE_PASSWORD", "HARBOR_PASSWORD"], Path(tmp))
            self.assertEqual([p.read_text() for p in paths], ["pw", "hb"])
            with self.assertRaises(vs.VaultError):
                vs.render(["NOT_IN_VAULT"], Path(tmp))

    def test_paths_secret_hook_order(self):
        """The 4-line hook proposed for paths.secret(): Vault first, then NAME_FILE, then NAME."""
        def secret(name, default=""):
            if os.environ.get("VAULT_ADDR"):
                value = vs.vault_secret(name)
                if value is not None:
                    return value
            return os.environ.get(name, default)
        fake = FakeVault({"admin_token": "from-vault"})
        with self.env(VAULT_ADDR="http://vault:8200", VAULT_TOKEN="root", ADMIN_TOKEN="from-env", OTHER="env-only"):
            vs.client()._opener = fake
            self.assertEqual(secret("ADMIN_TOKEN"), "from-vault")
            self.assertEqual(secret("OTHER"), "env-only")


class PathsSecretTests(unittest.TestCase):
    """paths.secret() asks Vault first only when VAULT_ADDR is set (ENG-099)."""

    def env(self, **kw):
        base = {k: v for k, v in os.environ.items() if not k.startswith("VAULT_") and k != "ADMIN_TOKEN"
                and k != "ADMIN_TOKEN_FILE"}
        return mock.patch.dict(os.environ, {**base, **kw}, clear=True)

    def test_without_vault_addr_vault_is_not_consulted(self):
        import paths
        with self.env(ADMIN_TOKEN="from-env"),                 mock.patch.object(vs, "vault_secret", side_effect=AssertionError("vault called")):
            self.assertEqual(paths.secret("ADMIN_TOKEN"), "from-env")
            self.assertEqual(paths.secret("MISSING_NAME", "dflt"), "dflt")

    def test_with_vault_addr_uses_vault_then_falls_through(self):
        import paths
        values = {"ADMIN_TOKEN": "from-vault"}
        with self.env(VAULT_ADDR="http://vault:8200", ADMIN_TOKEN="from-env", OTHER="env-only"),                 mock.patch.object(vs, "vault_secret", side_effect=values.get) as stub:
            self.assertEqual(paths.secret("ADMIN_TOKEN"), "from-vault")
            self.assertEqual(paths.secret("OTHER"), "env-only")
            self.assertEqual([c.args[0] for c in stub.call_args_list], ["ADMIN_TOKEN", "OTHER"])


if __name__ == "__main__":
    unittest.main()
