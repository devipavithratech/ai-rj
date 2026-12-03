"""Admin account CLI (AIRJ-147): bootstrap the first Super Admin and recover access without the
console. Uses the same database as the API (DATABASE_URL, else DATA_DIR/station.db).

    python manage_users.py create --email you@example.com --name "Your Name" --role super_admin
    python manage_users.py list
    python manage_users.py set-password --email you@example.com
    python manage_users.py set-role --email you@example.com --role rj
    python manage_users.py deactivate --email you@example.com      (activate to undo)
    python manage_users.py unlock --email you@example.com
    python manage_users.py revoke-sessions --email you@example.com
    python manage_users.py roles

Passwords are prompted (twice) unless --password-stdin is given (first line of stdin), so they never
appear in shell history or `ps`. `./airj admin ...` runs this inside the API container when the
Docker stack is up, else locally."""
from __future__ import annotations

import argparse
import getpass
import logging
import sys

from api_state import Ctx, Settings  # also puts orchestrator/ on sys.path
import auth

ACTOR = "cli"


def _password(args, confirm: bool = True) -> str:
    if args.password_stdin:
        pw = sys.stdin.readline().rstrip("\r\n")
        if not pw:
            sys.exit("error: no password on stdin")
        return pw
    if not sys.stdin.isatty():
        sys.exit("error: no terminal for the password prompt; use --password-stdin")
    pw = getpass.getpass("Password: ")
    if confirm and getpass.getpass("Repeat password: ") != pw:
        sys.exit("error: passwords do not match")
    return pw


def _user(ctx: Ctx, email: str) -> dict:
    u = auth.get_user_by_email(ctx, email)
    if u is None:
        sys.exit(f"error: no account with email {auth.normalise_email(email)}")
    return u


def _show(u: dict) -> None:
    flags = [] if u["is_active"] else ["INACTIVE"]
    if u.get("locked"):
        flags.append("LOCKED")
    if u["must_change_password"]:
        flags.append("must change password")
    print(f"{u['id']:>4}  {u['email']:<32} {u['name']:<24} {u['role_label']:<34} {', '.join(flags)}")


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="manage_users", description="AI-RJ admin accounts")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def with_email(name, help_):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--email", required=True)
        return p

    p = with_email("create", "create an admin account")
    p.add_argument("--name", required=True)
    p.add_argument("--role", default="super_admin", choices=list(auth.ROLES))
    p.add_argument("--password-stdin", action="store_true")
    p.add_argument("--no-force-change", action="store_true",
                   help="do not ask for a new password at first sign-in")
    sub.add_parser("list", help="list admin accounts")
    sub.add_parser("roles", help="list roles and their permissions")
    p = with_email("set-password", "set a new password (signs out the account's sessions, unlocks it)")
    p.add_argument("--password-stdin", action="store_true")
    p.add_argument("--no-force-change", action="store_true")
    p = with_email("set-role", "change an account's role")
    p.add_argument("--role", required=True, choices=list(auth.ROLES))
    with_email("deactivate", "block sign-in and end the account's sessions")
    with_email("activate", "allow sign-in again")
    with_email("unlock", "clear a failed-sign-in lockout")
    with_email("revoke-sessions", "sign the account out everywhere")
    args = ap.parse_args(argv)

    if args.cmd == "roles":
        for rid, r in auth.ROLES.items():
            print(f"{rid}  ({r['label']}): {r['description']}")
            for perm in sorted(r["permissions"]):
                print(f"    - {perm}: {auth.PERMISSIONS[perm]}")
        return 0

    ctx = Ctx(Settings.from_env())
    try:
        if args.cmd == "list":
            users = auth.list_users(ctx)
            if not users:
                print("no admin accounts yet: create one with `create --email ... --name ...`")
            for u in users:
                _show(u)
        elif args.cmd == "create":
            u = auth.create_user(ctx, email=args.email, name=args.name, role=args.role, password=_password(args),
                                 actor=ACTOR, must_change_password=not args.no_force_change)
            print("created:")
            _show(u)
        elif args.cmd == "set-password":
            u = _user(ctx, args.email)
            _show(auth.set_password(ctx, u["id"], _password(args), actor=ACTOR,
                                    must_change_password=not args.no_force_change))
        elif args.cmd == "set-role":
            _show(auth.update_user(ctx, _user(ctx, args.email)["id"], actor=ACTOR, role=args.role))
        elif args.cmd in ("deactivate", "activate"):
            _show(auth.update_user(ctx, _user(ctx, args.email)["id"], actor=ACTOR, is_active=args.cmd == "activate"))
        elif args.cmd == "unlock":
            _show(auth.unlock_user(ctx, _user(ctx, args.email)["id"], actor=ACTOR))
        elif args.cmd == "revoke-sessions":
            n = auth.revoke_user_sessions(ctx, _user(ctx, args.email)["id"], actor=ACTOR)
            print(f"revoked {n} session(s)")
    except (ValueError, LookupError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        try:
            ctx.store.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
