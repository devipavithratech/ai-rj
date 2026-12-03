"""Admin accounts, sessions and role-based access (AIRJ-107..110, 147..149).

Two kinds of user:
  * Listener - anonymous; only the public endpoints in app.py (player, now playing, requests).
  * Admin    - a named account with one role. Roles map to permissions; every /api/admin route is
               mapped to exactly one permission in ROUTE_PERMISSIONS (unmapped routes are Super
               Admin only, so a forgotten mapping fails closed).

Sign-in:
  * Normal: POST /api/auth/login (email + password) -> opaque session token in an httpOnly,
    SameSite=Strict cookie (`airj_session`, path /api). Only its SHA-256 is stored (admin_sessions).
    Sessions end after AUTH_SESSION_IDLE_MIN of inactivity or AUTH_SESSION_MAX_HOURS in total, on
    sign-out, password change/reset, deactivation, or "revoke sessions". Cookie-authenticated
    state changes must carry `X-Requested-With: airj-admin` (CSRF defence in depth).
  * Break-glass: `Authorization: Bearer <ADMIN_TOKEN>` acts as Super Admin while
    ADMIN_TOKEN_ENABLED=1 (the pre-accounts behaviour; scripts and tests use it). Turn it off once
    named accounts exist.

Passwords: salted scrypt (stdlib hashlib, no extra dependency), constant-time compare, per-account
lockout after AUTH_MAX_FAILED_LOGINS failures and a per-IP login rate limit. Every sign-in, failure,
lockout and account change goes to the audit log."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from api_state import Ctx, token_ok
from models.db import admin_sessions, admin_users
from models.store import ua_family

log = logging.getLogger("api.auth")

COOKIE = "airj_session"
COOKIE_PATH = "/api"
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "airj-admin"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

# --------------------------------------------------------------------------- #
# Roles and permissions
# --------------------------------------------------------------------------- #

PERMISSIONS: dict[str, str] = {
    "status.view": "See live status, counts and playout state",
    "live.control": "Live controls: skip, urgent message, safe mode, mute AI-RJ, emergency, dump/rearm, reload content",
    "scripts.view": "Read AI-RJ scripts and play their audio",
    "scripts.review": "Approve, reject, edit and regenerate AI-RJ scripts",
    "requests.view": "Read listener requests and escalations",
    "requests.moderate": "Approve, reject and edit listener requests; resolve escalations",
    "content.view": "Read content files, hour clocks and personas",
    "content.edit": "Edit content files and hour clocks; create persona versions; set program personas",
    "programs.migrate": "Run the programs.yaml -> database migration",
    "onair.control": "On air console: pick and queue songs, AI RJ talk now, skip (an RJ only during their own program)",
    "airj.view": "AI RJ list: personas, gender, tone, voices and their programs",
    "songs.view": "Songs tab: the song library (default songs and uploaded songs)",
    "songs.upload": "Add songs: scan the station songs folder, upload a folder from your own computer",
    "script.edit": "AI RJ talk scripts per program (an RJ only for the programs assigned to them)",
    "library.view": "Browse the music library",
    "library.manage": "Upload songs to the library",
    "analytics.view": "Listener, request and usage analytics",
    "audit.view": "Audit log and consent records",
    "privacy.purge": "Run the listener-data purge",
    "users.manage": "Create admin accounts, assign roles, reset passwords, deactivate accounts",
}

_VIEW = {"status.view", "scripts.view", "requests.view", "content.view", "library.view", "analytics.view",
         "airj.view", "songs.view"}

ROLES: dict[str, dict] = {
    "super_admin": {
        "label": "Super Admin",
        "description": "Full access, including admin accounts, audit log and privacy purge.",
        "permissions": frozenset(PERMISSIONS),
    },
    "program_manager": {
        "label": "Program Manager",
        "description": "Programs, content, hour clocks, personas and the music library.",
        "permissions": frozenset(_VIEW | {"content.edit", "library.manage", "onair.control", "script.edit",
                                          "songs.upload"}),
    },
    # Removed for now (no account used it). To bring it back, uncomment:
    # "operator": {
    #     "label": "Content Approver / Live Operator",
    #     "description": "Script approval, listener requests, escalations and live on-air controls.",
    #     "permissions": frozenset(_VIEW | {"live.control", "scripts.review", "requests.moderate", "onair.control"}),
    # },
    "rj": {
        "label": "RJ",
        "description": "On air console, songs (view, scan, upload their own) and the talk scripts of the programs "
                       "assigned to them.",
        "permissions": frozenset({"onair.control", "script.edit", "songs.view", "songs.upload"}),
    },
    "viewer": {
        "label": "Viewer",
        "description": "Read-only access to status, scripts, requests, content, library and analytics.",
        "permissions": frozenset(_VIEW),
    },
}

A = "/api/admin"
ROUTE_PERMISSIONS: dict[tuple[str, str], str] = {
    # Live
    ("GET", f"{A}/status"): "status.view",
    ("GET", f"{A}/playout"): "status.view",
    ("POST", f"{A}/safe-mode"): "live.control",
    ("POST", f"{A}/skip"): "live.control",
    ("POST", f"{A}/reload-content"): "live.control",
    ("POST", f"{A}/urgent"): "live.control",
    ("POST", f"{A}/mute-rj"): "live.control",
    ("POST", f"{A}/emergency"): "live.control",
    ("POST", f"{A}/dump"): "live.control",
    ("POST", f"{A}/rearm"): "live.control",
    # Script review
    ("GET", f"{A}/segments"): "scripts.view",
    ("GET", f"{A}/segments/{{sid}}"): "scripts.view",
    ("GET", f"{A}/segments/{{sid}}/audio"): "scripts.view",
    ("POST", f"{A}/segments/{{sid}}/approve"): "scripts.review",
    ("POST", f"{A}/segments/{{sid}}/reject"): "scripts.review",
    ("POST", f"{A}/segments/{{sid}}/edit"): "scripts.review",
    ("POST", f"{A}/segments/{{sid}}/regenerate"): "scripts.review",
    # Listener requests and escalations
    ("GET", f"{A}/requests"): "requests.view",
    ("GET", f"{A}/requests/{{rid}}/audio"): "requests.view",
    ("POST", f"{A}/requests/{{rid}}/approve"): "requests.moderate",
    ("POST", f"{A}/requests/{{rid}}/reject"): "requests.moderate",
    ("PATCH", f"{A}/requests/{{rid}}"): "requests.moderate",
    ("GET", f"{A}/escalations"): "requests.view",
    ("POST", f"{A}/escalations/{{eid}}/resolve"): "requests.moderate",
    # Content, clocks, personas (validate endpoints only check, they never write)
    ("GET", f"{A}/content"): "content.view",
    ("GET", f"{A}/content/file"): "content.view",
    ("POST", f"{A}/content/validate"): "content.view",
    ("GET", f"{A}/content/history"): "content.view",
    ("GET", f"{A}/content/history/{{name}}"): "content.view",
    ("PUT", f"{A}/content/file"): "content.edit",
    ("GET", f"{A}/lexicon"): "content.view",
    ("PUT", f"{A}/lexicon"): "content.edit",
    ("GET", f"{A}/clocks"): "content.view",
    ("POST", f"{A}/clocks/{{name}}/validate"): "content.view",
    ("PUT", f"{A}/clocks/{{name}}"): "content.edit",
    ("GET", f"{A}/personas"): "content.view",
    ("GET", f"{A}/personas/ab-stats"): "content.view",
    ("POST", f"{A}/personas/{{pid}}/versions"): "content.edit",
    ("PUT", f"{A}/programs/{{prog_id}}/persona"): "content.edit",
    # Station schedule (admin_programs.py)
    ("GET", f"{A}/programs"): "content.view",
    ("GET", f"{A}/programs/{{prog_id}}"): "content.view",
    ("GET", f"{A}/programs/migration"): "content.view",
    ("POST", f"{A}/programs/migration"): "programs.migrate",
    # On air console (select flow) and AI RJ talk scripts (onair_routes.py)
    ("GET", f"{A}/onair/state"): "onair.control",
    ("GET", f"{A}/onair/songs"): "onair.control",
    ("POST", f"{A}/onair/queue"): "onair.control",
    ("DELETE", f"{A}/onair/queue/{{qid}}"): "onair.control",
    ("POST", f"{A}/onair/queue/{{qid}}/move"): "onair.control",
    ("POST", f"{A}/onair/talk"): "onair.control",
    ("POST", f"{A}/onair/skip"): "onair.control",
    ("POST", f"{A}/onair/source"): "onair.control",
    ("POST", f"{A}/onair/takeover"): "onair.control",
    ("POST", f"{A}/onair/scan"): "songs.upload",
    ("GET", f"{A}/programs/{{prog_id}}/script"): "script.edit",
    ("PUT", f"{A}/programs/{{prog_id}}/script"): "script.edit",
    ("DELETE", f"{A}/programs/{{prog_id}}/script"): "script.edit",
    ("POST", f"{A}/programs/{{prog_id}}/script/preview"): "script.edit",
    ("POST", f"{A}/programs/{{prog_id}}/script/generate"): "script.edit",
    ("POST", f"{A}/programs/{{prog_id}}/script/generate-show"): "script.edit",
    ("PUT", f"{A}/programs/{{prog_id}}/script/show"): "script.edit",
    ("GET", f"{A}/scripts/default"): "content.view",
    ("GET", f"{A}/scripts/my-default"): "script.edit",
    ("PUT", f"{A}/scripts/my-default"): "script.edit",
    ("DELETE", f"{A}/scripts/my-default"): "script.edit",
    ("GET", f"{A}/program-scripts"): "script.edit",
    ("PUT", f"{A}/programs/{{prog_id}}/airj"): "script.edit",
    ("GET", f"{A}/airjs"): "airj.view",
    ("GET", f"{A}/songs"): "songs.view",
    ("POST", f"{A}/songs/upload"): "songs.upload",
    ("POST", f"{A}/songs/scan-uploads"): "songs.upload",
    ("PUT", f"{A}/scripts/default"): "content.edit",
    ("DELETE", f"{A}/scripts/default"): "content.edit",
    ("GET", f"{A}/scripts/preview-audio/{{name}}"): "script.edit",
    ("POST", f"{A}/programs"): "content.edit",
    ("PUT", f"{A}/programs/{{prog_id}}"): "content.edit",
    ("DELETE", f"{A}/programs/{{prog_id}}"): "content.edit",
    # Library
    ("GET", f"{A}/library"): "library.view",
    ("POST", f"{A}/library/upload"): "library.manage",
    # Analytics, audit, privacy
    ("GET", f"{A}/analytics"): "analytics.view",
    ("GET", f"{A}/usage"): "analytics.view",
    ("GET", f"{A}/audit"): "audit.view",
    ("GET", f"{A}/consents"): "audit.view",
    ("POST", f"{A}/privacy/purge"): "privacy.purge",
    # Admin accounts (this module)
    ("GET", f"{A}/users"): "users.manage",
    ("POST", f"{A}/users"): "users.manage",
    ("PATCH", f"{A}/users/{{uid}}"): "users.manage",
    ("POST", f"{A}/users/{{uid}}/password"): "users.manage",
    ("POST", f"{A}/users/{{uid}}/unlock"): "users.manage",
    ("POST", f"{A}/users/{{uid}}/revoke-sessions"): "users.manage",
}


def role_label(role: str) -> str:
    return ROLES.get(role, {}).get("label", role)


def role_permissions(role: str) -> frozenset[str]:
    return ROLES.get(role, {}).get("permissions", frozenset())


# --------------------------------------------------------------------------- #
# Passwords
# --------------------------------------------------------------------------- #

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _DKLEN = 2 ** 14, 8, 1, 32
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,189}$")
_dummy_hash: str | None = None


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_DKLEN)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(dk)}"


def verify_password(password: str, stored: str | None) -> bool:
    try:
        algo, n, r, p, salt, dk = (stored or "").split("$")
        if algo != "scrypt":
            return False
        want = base64.b64decode(dk)
        got = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(want))
        return hmac.compare_digest(got, want)
    except (ValueError, TypeError):
        return False


def _dummy() -> str:
    """A real hash to verify against when the account does not exist (same timing as a wrong password)."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password(secrets.token_hex(16))
    return _dummy_hash


def normalise_email(email: str) -> str:
    return (email or "").strip().lower()


def validate_email(email: str) -> str:
    e = normalise_email(email)
    if not _EMAIL_RE.match(e):
        raise ValueError("enter a valid email address")
    return e


def validate_password(password: str, min_length: int, *, email: str | None = None) -> None:
    if len(password or "") < min_length:
        raise ValueError(f"password must be at least {min_length} characters")
    if len(password) > 256:
        raise ValueError("password must be at most 256 characters")
    if email and password.strip().lower() == normalise_email(email):
        raise ValueError("password must not be the email address")


def validate_role(role: str) -> str:
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r} (use one of: {', '.join(ROLES)})")
    return role


# --------------------------------------------------------------------------- #
# Accounts
# --------------------------------------------------------------------------- #

def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _iso(v):
    return v.isoformat(timespec="seconds") if isinstance(v, datetime) else v


def _token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _user_out(u: dict, active_sessions: int = 0) -> dict:
    now = _now()
    return {
        "id": u["id"], "email": u["email"], "name": u["name"], "role": u["role"], "role_label": role_label(u["role"]),
        "is_active": bool(u["is_active"]), "must_change_password": bool(u["must_change_password"]),
        "failed_logins": u["failed_logins"] or 0,
        "locked": bool(u["locked_until"] and u["locked_until"] > now), "locked_until": _iso(u["locked_until"]),
        "last_login_at": _iso(u["last_login_at"]), "password_changed_at": _iso(u["password_changed_at"]),
        "created_at": _iso(u["created_at"]), "created_by": u["created_by"], "updated_at": _iso(u["updated_at"]),
        "active_sessions": active_sessions,
    }


def _one(ctx: Ctx, q) -> dict | None:
    with ctx.store.lock, ctx.store.engine.connect() as c:
        r = c.execute(q).first()
    return dict(r._mapping) if r is not None else None


def get_user(ctx: Ctx, uid: int) -> dict | None:
    return _one(ctx, sa.select(admin_users).where(admin_users.c.id == uid))


def get_user_by_email(ctx: Ctx, email: str) -> dict | None:
    return _one(ctx, sa.select(admin_users).where(admin_users.c.email == normalise_email(email)))


def count_users(ctx: Ctx, *, active_only: bool = False, role: str | None = None) -> int:
    q = sa.select(sa.func.count()).select_from(admin_users)
    if active_only:
        q = q.where(admin_users.c.is_active.is_(True))
    if role:
        q = q.where(admin_users.c.role == role)
    with ctx.store.lock, ctx.store.engine.connect() as c:
        return int(c.execute(q).scalar_one())


def list_users(ctx: Ctx) -> list[dict]:
    now = _now()
    s = admin_sessions.c
    with ctx.store.lock, ctx.store.engine.connect() as c:
        users = [dict(r._mapping) for r in c.execute(sa.select(admin_users).order_by(admin_users.c.id))]
        counts = dict(c.execute(sa.select(s.user_id, sa.func.count()).where(
            s.revoked_at.is_(None), s.expires_at > now).group_by(s.user_id)).all())
    return [_user_out(u, counts.get(u["id"], 0)) for u in users]


def create_user(ctx: Ctx, *, email: str, name: str, role: str, password: str, actor: str,
                must_change_password: bool = True) -> dict:
    email = validate_email(email)
    name = (name or "").strip()[:80]
    if not name:
        raise ValueError("name is required")
    validate_role(role)
    validate_password(password, ctx.settings.password_min_length, email=email)
    now = _now()
    try:
        with ctx.store.lock, ctx.store.engine.begin() as c:
            uid = c.execute(admin_users.insert().values(
                email=email, name=name, role=role, password_hash=hash_password(password), is_active=True,
                must_change_password=bool(must_change_password), failed_logins=0, password_changed_at=now,
                created_at=now, created_by=actor, updated_at=now)).inserted_primary_key[0]
            ctx.store._audit(c, actor, "user.create", {"user_id": uid, "email": email, "role": role})
    except sa.exc.IntegrityError:
        raise ValueError(f"an account with email {email} already exists")
    return _user_out(get_user(ctx, uid))


def _super_admins_left(ctx: Ctx, excluding: int) -> int:
    q = (sa.select(sa.func.count()).select_from(admin_users)
         .where(admin_users.c.role == "super_admin", admin_users.c.is_active.is_(True), admin_users.c.id != excluding))
    with ctx.store.lock, ctx.store.engine.connect() as c:
        return int(c.execute(q).scalar_one())


def update_user(ctx: Ctx, uid: int, *, actor: str, actor_id: int | None = None, name: str | None = None,
                role: str | None = None, is_active: bool | None = None) -> dict:
    u = get_user(ctx, uid)
    if u is None:
        raise LookupError("no such account")
    vals: dict = {}
    if name is not None:
        name = name.strip()[:80]
        if not name:
            raise ValueError("name is required")
        vals["name"] = name
    if role is not None and role != u["role"]:
        vals["role"] = validate_role(role)
    if is_active is not None and bool(is_active) != bool(u["is_active"]):
        vals["is_active"] = bool(is_active)
    if not vals:
        return _user_out(u)
    loses_super = u["role"] == "super_admin" and u["is_active"] and (
        vals.get("role", "super_admin") != "super_admin" or vals.get("is_active", True) is False)
    if loses_super:
        if actor_id is not None and actor_id == uid:
            raise ValueError("you cannot remove your own Super Admin access or deactivate yourself; "
                             "ask another Super Admin")
        if _super_admins_left(ctx, uid) == 0:
            raise ValueError("this is the last active Super Admin: make another account Super Admin first")
    if actor_id is not None and actor_id == uid and vals.get("is_active") is False:
        raise ValueError("you cannot deactivate your own account")
    vals["updated_at"] = _now()
    with ctx.store.lock, ctx.store.engine.begin() as c:
        c.execute(admin_users.update().where(admin_users.c.id == uid).values(**vals))
        if vals.get("is_active") is False:
            c.execute(admin_sessions.update().where(admin_sessions.c.user_id == uid,
                                                    admin_sessions.c.revoked_at.is_(None)).values(revoked_at=_now()))
        ctx.store._audit(c, actor, "user.update", {"user_id": uid, "email": u["email"],
                                                   **{k: v for k, v in vals.items() if k != "updated_at"}})
    return _user_out(get_user(ctx, uid))


def set_password(ctx: Ctx, uid: int, password: str, *, actor: str, must_change_password: bool,
                 keep_session_hash: str | None = None, action: str = "user.password_reset") -> dict:
    u = get_user(ctx, uid)
    if u is None:
        raise LookupError("no such account")
    validate_password(password, ctx.settings.password_min_length, email=u["email"])
    now = _now()
    with ctx.store.lock, ctx.store.engine.begin() as c:
        c.execute(admin_users.update().where(admin_users.c.id == uid).values(
            password_hash=hash_password(password), must_change_password=bool(must_change_password),
            password_changed_at=now, failed_logins=0, locked_until=None, updated_at=now))
        q = admin_sessions.update().where(admin_sessions.c.user_id == uid, admin_sessions.c.revoked_at.is_(None))
        if keep_session_hash:
            q = q.where(admin_sessions.c.token_hash != keep_session_hash)
        c.execute(q.values(revoked_at=now))
        ctx.store._audit(c, actor, action, {"user_id": uid, "email": u["email"]})
    return _user_out(get_user(ctx, uid))


def unlock_user(ctx: Ctx, uid: int, *, actor: str) -> dict:
    u = get_user(ctx, uid)
    if u is None:
        raise LookupError("no such account")
    with ctx.store.lock, ctx.store.engine.begin() as c:
        c.execute(admin_users.update().where(admin_users.c.id == uid).values(failed_logins=0, locked_until=None,
                                                                              updated_at=_now()))
        ctx.store._audit(c, actor, "user.unlock", {"user_id": uid, "email": u["email"]})
    return _user_out(get_user(ctx, uid))


def revoke_user_sessions(ctx: Ctx, uid: int, *, actor: str) -> int:
    u = get_user(ctx, uid)
    if u is None:
        raise LookupError("no such account")
    with ctx.store.lock, ctx.store.engine.begin() as c:
        n = c.execute(admin_sessions.update().where(admin_sessions.c.user_id == uid,
                                                    admin_sessions.c.revoked_at.is_(None))
                      .values(revoked_at=_now())).rowcount
        ctx.store._audit(c, actor, "user.sessions_revoked", {"user_id": uid, "email": u["email"], "sessions": n})
    return n


def bootstrap(ctx: Ctx) -> dict | None:
    """First start: with ADMIN_BOOTSTRAP_EMAIL + ADMIN_BOOTSTRAP_PASSWORD set and no accounts yet,
    create that Super Admin (password change forced at first sign-in). Never touches existing accounts."""
    s = ctx.settings
    if not (s.bootstrap_email and s.bootstrap_password):
        return None
    try:
        if count_users(ctx) > 0:
            return None
        u = create_user(ctx, email=s.bootstrap_email, name=s.bootstrap_name, role="super_admin",
                        password=s.bootstrap_password, actor="system:bootstrap", must_change_password=True)
        log.warning("created the first Super Admin %s from ADMIN_BOOTSTRAP_EMAIL (password change required at "
                    "first sign-in); remove ADMIN_BOOTSTRAP_PASSWORD from the environment", u["email"])
        return u
    except ValueError as e:
        log.error("ADMIN_BOOTSTRAP_EMAIL/ADMIN_BOOTSTRAP_PASSWORD rejected: %s", e)
    except Exception:
        log.exception("admin bootstrap failed")
    return None


# --------------------------------------------------------------------------- #
# Sessions and the current principal
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Principal:
    id: int | None                 # None = break-glass ADMIN_TOKEN
    email: str | None
    name: str
    role: str
    permissions: frozenset
    via: str                       # session | token
    actor: str                     # written to the audit log
    must_change_password: bool = False
    session_hash: str | None = None

    def can(self, perm: str) -> bool:
        return perm in self.permissions

    def payload(self, ctx: Ctx) -> dict:
        return {
            "user": {"id": self.id, "email": self.email, "name": self.name, "role": self.role,
                     "role_label": role_label(self.role), "must_change_password": self.must_change_password},
            "via": self.via, "permissions": sorted(self.permissions),
            "session": {"idle_min": ctx.settings.session_idle_min, "max_hours": ctx.settings.session_max_hours},
            "password_min_length": ctx.settings.password_min_length,
        }


def _principal_for_user(u: dict, session_hash: str | None) -> Principal:
    return Principal(id=u["id"], email=u["email"], name=u["name"], role=u["role"],
                     permissions=role_permissions(u["role"]), via="session", actor=f"user:{u['email']}",
                     must_change_password=bool(u["must_change_password"]), session_hash=session_hash)


def client_ip(request: Request, ctx: Ctx) -> str:
    if ctx.settings.trust_proxy_headers:
        ip = request.headers.get("x-real-ip", "").strip()
        if ip:
            return ip[:64]
    return request.client.host if request.client else "unknown"


def create_session(ctx: Ctx, user_id: int, *, ip: str, user_agent: str | None) -> str:
    raw = secrets.token_urlsafe(32)
    now = _now()
    old = now - timedelta(days=1)
    with ctx.store.lock, ctx.store.engine.begin() as c:
        c.execute(admin_sessions.delete().where(sa.or_(admin_sessions.c.expires_at < old,
                                                       admin_sessions.c.revoked_at < old)))
        c.execute(admin_sessions.insert().values(
            token_hash=_token_hash(raw), user_id=user_id, created_at=now, last_seen_at=now,
            expires_at=now + timedelta(hours=ctx.settings.session_max_hours), ip=ip, ua_family=ua_family(user_agent)))
    return raw


def session_principal(ctx: Ctx, raw: str) -> Principal | None:
    h = _token_hash(raw)
    s = admin_sessions.c
    q = (sa.select(s.id.label("session_id"), s.last_seen_at.label("session_last_seen"),
                   s.expires_at.label("session_expires"), s.revoked_at.label("session_revoked"), admin_users)
         .join(admin_users, admin_users.c.id == s.user_id).where(s.token_hash == h))
    row = _one(ctx, q)
    if row is None:
        return None
    now = _now()
    idle = timedelta(minutes=ctx.settings.session_idle_min)
    if (row["session_revoked"] is not None or row["session_expires"] <= now or not row["is_active"]
            or now - row["session_last_seen"] > idle):
        return None
    if (now - row["session_last_seen"]).total_seconds() >= 60:
        with ctx.store.lock, ctx.store.engine.begin() as c:
            c.execute(admin_sessions.update().where(s.id == row["session_id"]).values(last_seen_at=now))
    return _principal_for_user(row, h)


def revoke_session(ctx: Ctx, raw: str) -> None:
    with ctx.store.lock, ctx.store.engine.begin() as c:
        c.execute(admin_sessions.update().where(admin_sessions.c.token_hash == _token_hash(raw),
                                                admin_sessions.c.revoked_at.is_(None)).values(revoked_at=_now()))


def admin_login_available(ctx: Ctx) -> bool:
    s = ctx.settings
    if s.admin_token and s.admin_token_enabled:
        return True
    try:
        return count_users(ctx, active_only=True) > 0
    except Exception:
        return False


def authenticate(request: Request) -> Principal:
    """The signed-in admin (session cookie or break-glass Bearer ADMIN_TOKEN), else 401
    (503 when no way to sign in is configured at all)."""
    cached = getattr(request.state, "principal", None)
    if cached is not None:
        return cached
    ctx: Ctx = request.app.state.ctx
    s = ctx.settings
    auth = request.headers.get("authorization", "")
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else None
    p: Principal | None = None
    if bearer is not None:
        if s.admin_token and s.admin_token_enabled and token_ok(bearer, s.admin_token):
            name = re.sub(r"[^A-Za-z0-9_.@ -]", "", request.headers.get("x-actor", ""))[:40].strip()
            p = Principal(id=None, email=None, name=name or "Emergency admin", role="super_admin",
                          permissions=role_permissions("super_admin"), via="token",
                          actor=f"admin:{name}" if name else "admin")
    else:
        raw = request.cookies.get(COOKIE)
        if raw:
            p = session_principal(ctx, raw)
            if p is not None and request.method not in SAFE_METHODS and \
                    request.headers.get(CSRF_HEADER, "") != CSRF_VALUE:
                raise HTTPException(403, f"missing {CSRF_HEADER}: {CSRF_VALUE} header")
    if p is None:
        if not admin_login_available(ctx):
            raise HTTPException(503, "admin API disabled: no admin account exists and ADMIN_TOKEN is not "
                                     "configured (create one with ./airj admin create)")
        raise HTTPException(401, "not signed in, or the session has expired", headers={"WWW-Authenticate": "Bearer"})
    request.state.principal = p
    return p


def authorize_route(request: Request, p: Principal) -> None:
    """403 unless the principal's role grants the permission mapped to this route."""
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    method = "GET" if request.method == "HEAD" else request.method
    perm = ROUTE_PERMISSIONS.get((method, path))
    if p.must_change_password:
        raise HTTPException(403, {"message": "Change your password before continuing.",
                                  "code": "password_change_required"})
    if perm is None:
        if p.role != "super_admin":
            log.warning("admin route %s %s has no permission mapping: Super Admin only", method, path)
            raise HTTPException(403, {"message": "Only a Super Admin can do this.", "code": "forbidden"})
        return
    if not p.can(perm):
        raise HTTPException(403, {"message": f"Your role ({role_label(p.role)}) does not allow this.",
                                  "code": "forbidden", "permission": perm})


def require_admin(request: Request) -> str:
    """FastAPI dependency for every /api/admin route: authenticate, check the route's permission,
    and return the actor name for the audit log."""
    p = authenticate(request)
    authorize_route(request, p)
    return p.actor


def current_principal(request: Request) -> Principal:
    return authenticate(request)


def _cookie_secure(request: Request, ctx: Ctx) -> bool:
    mode = ctx.settings.cookie_secure
    if mode in ("1", "true", "yes", "on"):
        return True
    if mode in ("0", "false", "no", "off"):
        return False
    proto = request.headers.get("x-forwarded-proto", "") if ctx.settings.trust_proxy_headers else ""
    return (proto.split(",")[0].strip() or request.url.scheme) == "https"


def _require_csrf(request: Request) -> None:
    if request.headers.get(CSRF_HEADER, "") != CSRF_VALUE:
        raise HTTPException(403, f"missing {CSRF_HEADER}: {CSRF_VALUE} header")


def _get_ctx(request: Request) -> Ctx:
    return request.app.state.ctx


# --------------------------------------------------------------------------- #
# /api/auth: sign-in, sign-out, me, change password
# --------------------------------------------------------------------------- #

class LoginIn(BaseModel):
    email: str = Field(..., max_length=254)
    password: str = Field(..., max_length=256)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(..., max_length=256)
    new_password: str = Field(..., max_length=256)


auth_router = APIRouter(prefix="/api/auth", tags=["auth"])


@auth_router.post("/login")
def login(body: LoginIn, request: Request, response: Response, ctx: Ctx = Depends(_get_ctx)):
    _require_csrf(request)
    ip = client_ip(request, ctx)
    if not ctx.login_limiter.allow(f"login:{ip}"):
        raise HTTPException(429, "Too many sign-in attempts from this address. Try again in a few minutes.")
    email = normalise_email(body.email)
    u = get_user_by_email(ctx, email) if email else None
    now = _now()
    if u is not None and u["locked_until"] and u["locked_until"] > now:
        ctx.store.audit(f"login:{email}"[:80], "auth.login_locked", {"ip": ip})
        raise HTTPException(429, "This account is locked after too many failed sign-ins. Try again after "
                                 f"{u['locked_until'].strftime('%H:%M')} or ask a Super Admin to unlock it.")
    ok = verify_password(body.password, u["password_hash"] if u else _dummy())
    if u is None or not ok or not u["is_active"]:
        reason = "unknown_email" if u is None else ("inactive" if ok else "bad_password")
        if u is not None and not ok:
            fails = (u["failed_logins"] or 0) + 1
            vals = {"failed_logins": fails}
            if fails >= ctx.settings.max_failed_logins > 0:
                vals.update(failed_logins=0, locked_until=now + timedelta(minutes=ctx.settings.lock_minutes))
            with ctx.store.lock, ctx.store.engine.begin() as c:
                c.execute(admin_users.update().where(admin_users.c.id == u["id"]).values(**vals))
                if "locked_until" in vals:
                    ctx.store._audit(c, f"login:{email}"[:80], "auth.locked",
                                     {"user_id": u["id"], "minutes": ctx.settings.lock_minutes, "ip": ip})
        ctx.store.audit(f"login:{email}"[:80], "auth.login_failed", {"ip": ip, "reason": reason})
        raise HTTPException(401, "Invalid email or password.")
    raw = create_session(ctx, u["id"], ip=ip, user_agent=request.headers.get("user-agent"))
    with ctx.store.lock, ctx.store.engine.begin() as c:
        c.execute(admin_users.update().where(admin_users.c.id == u["id"]).values(
            failed_logins=0, locked_until=None, last_login_at=now))
        ctx.store._audit(c, f"user:{u['email']}", "auth.login", {"ip": ip})
    response.set_cookie(COOKIE, raw, max_age=int(ctx.settings.session_max_hours * 3600), path=COOKIE_PATH,
                        httponly=True, secure=_cookie_secure(request, ctx), samesite="strict")
    return _principal_for_user(u, _token_hash(raw)).payload(ctx)


@auth_router.post("/logout")
def logout(request: Request, response: Response, ctx: Ctx = Depends(_get_ctx)):
    _require_csrf(request)
    raw = request.cookies.get(COOKIE)
    if raw:
        p = session_principal(ctx, raw)
        revoke_session(ctx, raw)
        if p is not None:
            ctx.store.audit(p.actor, "auth.logout", {})
    response.delete_cookie(COOKIE, path=COOKIE_PATH, httponly=True, samesite="strict",
                           secure=_cookie_secure(request, ctx))
    return {"ok": True}


@auth_router.get("/me")
def me(request: Request, ctx: Ctx = Depends(_get_ctx)):
    return authenticate(request).payload(ctx)


@auth_router.post("/change-password")
def change_password(body: ChangePasswordIn, request: Request, ctx: Ctx = Depends(_get_ctx)):
    p = authenticate(request)              # cookie POSTs are CSRF-checked inside authenticate()
    if p.via != "session" or p.id is None:
        raise HTTPException(400, "the emergency admin token has no password; sign in with an account")
    u = get_user(ctx, p.id)
    if u is None or not verify_password(body.current_password, u["password_hash"]):
        raise HTTPException(400, "current password is wrong")
    if body.new_password == body.current_password:
        raise HTTPException(400, "the new password must be different")
    try:
        set_password(ctx, p.id, body.new_password, actor=p.actor, must_change_password=False,
                     keep_session_hash=p.session_hash, action="auth.password_change")
    except ValueError as e:
        raise HTTPException(400, str(e))
    request.state.principal = None
    return {"ok": True, "message": "Password changed. Other sessions of this account were signed out."}


# --------------------------------------------------------------------------- #
# /api/admin/users: account management (users.manage)
# --------------------------------------------------------------------------- #

class CreateUserIn(BaseModel):
    email: str = Field(..., max_length=254)
    name: str = Field(..., max_length=80)
    role: str = Field(..., max_length=32)
    password: str = Field(..., max_length=256)
    must_change_password: bool = True


class UpdateUserIn(BaseModel):
    name: str | None = Field(None, max_length=80)
    role: str | None = Field(None, max_length=32)
    is_active: bool | None = None


class ResetPasswordIn(BaseModel):
    password: str = Field(..., max_length=256)
    must_change_password: bool = True


users_router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])


def _catalogue() -> dict:
    return {"roles": [{"id": k, "label": v["label"], "description": v["description"],
                       "permissions": sorted(v["permissions"])} for k, v in ROLES.items()],
            "permissions": PERMISSIONS}


def _errors(fn):
    try:
        return fn()
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@users_router.get("/users")
def users_list(ctx: Ctx = Depends(_get_ctx)):
    return {"users": list_users(ctx), **_catalogue(),
            "password_min_length": ctx.settings.password_min_length}


@users_router.post("/users", status_code=201)
def users_create(body: CreateUserIn, ctx: Ctx = Depends(_get_ctx), actor: str = Depends(require_admin)):
    return _errors(lambda: create_user(ctx, email=body.email, name=body.name, role=body.role, password=body.password,
                                       actor=actor, must_change_password=body.must_change_password))


@users_router.patch("/users/{uid}")
def users_update(uid: int, body: UpdateUserIn, request: Request, ctx: Ctx = Depends(_get_ctx),
                 actor: str = Depends(require_admin)):
    p = current_principal(request)
    return _errors(lambda: update_user(ctx, uid, actor=actor, actor_id=p.id, name=body.name, role=body.role,
                                       is_active=body.is_active))


@users_router.post("/users/{uid}/password")
def users_reset_password(uid: int, body: ResetPasswordIn, ctx: Ctx = Depends(_get_ctx),
                         actor: str = Depends(require_admin)):
    return _errors(lambda: set_password(ctx, uid, body.password, actor=actor,
                                        must_change_password=body.must_change_password))


@users_router.post("/users/{uid}/unlock")
def users_unlock(uid: int, ctx: Ctx = Depends(_get_ctx), actor: str = Depends(require_admin)):
    return _errors(lambda: unlock_user(ctx, uid, actor=actor))


@users_router.post("/users/{uid}/revoke-sessions")
def users_revoke(uid: int, ctx: Ctx = Depends(_get_ctx), actor: str = Depends(require_admin)):
    return {"revoked": _errors(lambda: revoke_user_sessions(ctx, uid, actor=actor))}
