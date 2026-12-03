"""Optional HashiCorp Vault secret source (ENG-099). Standard library only (no hvac).

`paths.secret(NAME)` asks this module first when VAULT_ADDR is set; a key missing from Vault falls
through to NAME_FILE / NAME as before, so Vault can be adopted one secret at a time.

Configuration (env; every value may also come from NAME_FILE):
  VAULT_ADDR               e.g. http://vault:8200 (unset = this module is never used)
  auth, first match wins:
    VAULT_TOKEN            static token (dev / CI)
    VAULT_ROLE_ID + VAULT_SECRET_ID          AppRole login (VMs / compose)
    VAULT_K8S_ROLE [+ VAULT_K8S_JWT_PATH]    Kubernetes auth with the pod's service-account token
  VAULT_NAMESPACE          Vault Enterprise / HCP namespace (optional)
  VAULT_KV_MOUNT           KV v2 mount (default "secret")
  VAULT_SECRET_PATH        path under the mount (default "ai-rj"); one secret holding every key
  VAULT_CACHE_TTL_S        re-read interval (default 300 s): rotated values are picked up without a restart
  VAULT_REQUIRED=1         fail closed: raise instead of falling back when Vault is unreachable
  VAULT_CACERT             CA bundle for https Vault (optional)

Key names: NAME is looked up as-is ("ICECAST_SOURCE_PASSWORD") and lower-cased
("icecast_source_password"), so `vault kv put secret/ai-rj icecast_source_password=...` works.

Non-Python components (Icecast, Liquidsoap) keep reading NAME_FILE: render Vault into files with
    python -m vault_secrets render --out /run/vault-secrets ICECAST_SOURCE_PASSWORD HARBOR_PASSWORD ...
(ops/compose/docker-compose.vault.yml does this in an init container), or use Vault Agent templates.
"""
from __future__ import annotations

import json
import logging
import os
import ssl
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

log = logging.getLogger("vault")


class VaultError(RuntimeError):
    pass


def _env(name: str, default: str = "") -> str:
    path = os.environ.get(f"{name}_FILE")
    if path and Path(path).exists():
        return Path(path).read_text(encoding="utf-8").strip()
    return os.environ.get(name, default)


class VaultClient:
    def __init__(self, addr: str, *, token: str = "", role_id: str = "", secret_id: str = "", k8s_role: str = "",
                 k8s_jwt_path: str = "/var/run/secrets/kubernetes.io/serviceaccount/token", namespace: str = "",
                 kv_mount: str = "secret", secret_path: str = "ai-rj", cache_ttl_s: float = 300, cacert: str = "",
                 timeout: float = 5.0, opener=None, clock=time.monotonic):
        self.addr = addr.rstrip("/")
        self.token, self.role_id, self.secret_id = token, role_id, secret_id
        self.k8s_role, self.k8s_jwt_path, self.namespace = k8s_role, k8s_jwt_path, namespace
        self.kv_mount, self.secret_path = kv_mount.strip("/"), secret_path.strip("/")
        self.cache_ttl_s, self.timeout, self.clock = cache_ttl_s, timeout, clock
        self._ctx = ssl.create_default_context(cafile=cacert) if cacert else None
        self._opener = opener or self._urlopen
        self._data: dict[str, str] | None = None
        self._loaded_at = 0.0
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> "VaultClient":
        return cls(_env("VAULT_ADDR"), token=_env("VAULT_TOKEN"), role_id=_env("VAULT_ROLE_ID"),
                   secret_id=_env("VAULT_SECRET_ID"), k8s_role=_env("VAULT_K8S_ROLE"),
                   k8s_jwt_path=_env("VAULT_K8S_JWT_PATH", "/var/run/secrets/kubernetes.io/serviceaccount/token"),
                   namespace=_env("VAULT_NAMESPACE"), kv_mount=_env("VAULT_KV_MOUNT", "secret"),
                   secret_path=_env("VAULT_SECRET_PATH", "ai-rj"),
                   cache_ttl_s=float(_env("VAULT_CACHE_TTL_S", "300") or 300), cacert=_env("VAULT_CACERT"))

    # ---- HTTP ---------------------------------------------------------------------------------- #
    def _urlopen(self, req, timeout):
        return urllib.request.urlopen(req, timeout=timeout, context=self._ctx)

    def _request(self, method: str, path: str, body: dict | None = None, token: str | None = None) -> dict:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Vault-Token"] = token
        if self.namespace:
            headers["X-Vault-Namespace"] = self.namespace
        req = urllib.request.Request(f"{self.addr}/v1/{path}", method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with self._opener(req, self.timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:200] if hasattr(e, "read") else ""
            raise VaultError(f"vault {method} {path}: HTTP {e.code} {detail}") from e
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise VaultError(f"vault {method} {path}: {e}") from e

    # ---- auth ---------------------------------------------------------------------------------- #
    def login(self) -> str:
        if self.token:
            return self.token
        if self.role_id and self.secret_id:
            r = self._request("POST", "auth/approle/login", {"role_id": self.role_id, "secret_id": self.secret_id})
        elif self.k8s_role:
            jwt = Path(self.k8s_jwt_path).read_text(encoding="utf-8").strip()
            r = self._request("POST", "auth/kubernetes/login", {"role": self.k8s_role, "jwt": jwt})
        else:
            raise VaultError("no Vault credentials: set VAULT_TOKEN, VAULT_ROLE_ID+VAULT_SECRET_ID or VAULT_K8S_ROLE")
        token = (r.get("auth") or {}).get("client_token")
        if not token:
            raise VaultError("vault login returned no client_token")
        self.token = token
        return token

    # ---- KV v2 --------------------------------------------------------------------------------- #
    def read_all(self, force: bool = False) -> dict[str, str]:
        with self._lock:
            fresh = self._data is not None and self.clock() - self._loaded_at < self.cache_ttl_s
            if fresh and not force:
                return self._data
            path = f"{self.kv_mount}/data/{self.secret_path}"
            try:
                r = self._request("GET", path, token=self.login())
            except VaultError as e:
                if "HTTP 403" in str(e) and (self.role_id or self.k8s_role):   # expired login token: re-login once
                    self.token = ""
                    r = self._request("GET", path, token=self.login())
                else:
                    raise
            data = ((r.get("data") or {}).get("data")) or {}
            self._data = {str(k): "" if v is None else str(v) for k, v in data.items()}
            self._loaded_at = self.clock()
            return self._data

    def get(self, name: str) -> str | None:
        data = self.read_all()
        for key in (name, name.lower()):
            if key in data:
                return data[key]
        return None


_client: VaultClient | None = None
_client_lock = threading.Lock()


def client() -> VaultClient:
    global _client
    with _client_lock:
        if _client is None or _client.addr != _env("VAULT_ADDR").rstrip("/"):
            _client = VaultClient.from_env()
        return _client


def reset() -> None:
    """Forget the cached client (tests, or after changing VAULT_* env)."""
    global _client
    with _client_lock:
        _client = None


def vault_secret(name: str) -> str | None:
    """Value of NAME from Vault, or None when Vault is not configured / has no such key / is down
    (unless VAULT_REQUIRED=1, which raises VaultError instead: fail closed in production)."""
    if not _env("VAULT_ADDR"):
        return None
    try:
        return client().get(name)
    except VaultError as e:
        if _env("VAULT_REQUIRED", "0").lower() in ("1", "true", "yes"):
            raise
        log.warning("vault unavailable for %s, falling back to env/file: %s", name, e)
        return None


def render(names: list[str], out_dir: Path) -> list[Path]:
    """Write each NAME to <out_dir>/<name lower-case> (mode 0600) for components that read NAME_FILE."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    data = client().read_all(force=True)
    for name in names:
        value = data.get(name, data.get(name.lower()))
        if value is None:
            raise VaultError(f"{name} not found in {client().kv_mount}/{client().secret_path}")
        p = out_dir / name.lower()
        p.write_text(value, encoding="utf-8")
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        written.append(p)
    return written


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Vault secret source (ENG-099)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="write secrets to files for NAME_FILE consumers")
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("names", nargs="+")
    sub.add_parser("check", help="log in and list the key names (not values)")
    a = ap.parse_args(argv)
    if a.cmd == "render":
        for p in render(a.names, a.out):
            print(f"wrote {p}")
    else:
        keys = sorted(client().read_all(force=True))
        print(f"{len(keys)} keys at {client().kv_mount}/{client().secret_path}: {', '.join(keys)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
