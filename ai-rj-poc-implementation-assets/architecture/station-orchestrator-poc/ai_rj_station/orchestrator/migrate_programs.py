"""Migrate programs from content/programs.yaml to the database (platform phase 1).

    python migrate_programs.py                      # dry run: validate + print the plan, write nothing
    python migrate_programs.py --apply              # write (idempotent: run it as often as you like)
    python migrate_programs.py --content ../content --db postgresql+psycopg://...   # explicit sources
    python migrate_programs.py --json               # machine-readable report

Validation runs first and any error aborts before anything is written: program ids, days, HH:MM
times, start != end, mode / music source, and every persona and voice must exist in the content tree.
Programs are upserted by id (slug) in one transaction and keep their YAML order as priority; programs
that exist only in the DB are left alone and listed. After an applied run the DB is the source of truth
for programs (settings `programs_source`), and content/programs.yaml is read-only legacy.

Exit codes: 0 ok (dry run or applied), 1 validation errors, 2 cannot read the inputs."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))


def read_yaml(content_dir: Path) -> tuple[list[dict], str | None, str]:
    """(programs, station default_program, sha256 of programs.yaml)."""
    text = (content_dir / "programs.yaml").read_text(encoding="utf-8")
    data = yaml.safe_load(text) or {}
    progs = data.get("programs") or []
    if not isinstance(progs, list):
        raise ValueError("programs.yaml: `programs` is not a list")
    station = {}
    if (content_dir / "station.yaml").exists():
        station = yaml.safe_load((content_dir / "station.yaml").read_text(encoding="utf-8")) or {}
    return [p for p in progs if isinstance(p, dict)], station.get("default_program"), \
        hashlib.sha256(text.encode("utf-8")).hexdigest()


def content_problems(content_dir: Path, progs: list[dict]) -> list[str]:
    """Persona / voice references that the content tree cannot resolve."""
    from programs.registry import ContentRegistry
    reg = ContentRegistry(content_dir)
    out = []
    for p in progs:
        pid = p.get("id", "?")
        if p.get("persona") and p["persona"] not in reg.personas:
            out.append(f"program {pid}: unknown persona {p['persona']!r}")
        if p.get("voice") and p["voice"] not in reg.voices:
            out.append(f"program {pid}: unknown voice {p['voice']!r}")
    return out


def yaml_sha256(content_dir: Path) -> str:
    return hashlib.sha256((content_dir / "programs.yaml").read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def field_problems(progs: list[dict]) -> list[str]:
    """Ids, days, HH:MM times, modes: checked before anything parses the programs further."""
    from programs.repo import ProgramError, normalise
    out = []
    for p in progs:
        try:
            normalise(p)
        except ProgramError as e:
            out.append(str(e))
    return out


def migrate(content_dir: Path, repo, *, apply: bool, actor: str = "migration") -> dict:
    progs, default_program, sha = read_yaml(content_dir)
    problems = field_problems(progs) or content_problems(content_dir, progs)
    if problems:
        return {"apply": apply, "created": [], "updated": [], "unchanged": [], "db_only": [], "errors": problems}
    return repo.migrate_from_yaml(progs, default_program=default_program, apply=apply, actor=actor,
                                  source_info={"yaml_sha256": sha, "yaml_path": "content/programs.yaml"})


def format_report(r: dict) -> str:
    lines = [("APPLIED" if r["apply"] else "DRY RUN (nothing written; add --apply)")]
    if r["errors"]:
        lines.append(f"{len(r['errors'])} validation error(s), nothing migrated:")
        lines += [f"  - {e}" for e in r["errors"]]
        return "\n".join(lines)
    for key, label in (("created", "create"), ("updated", "update"), ("unchanged", "unchanged"),
                       ("db_only", "only in the DB (left as is)")):
        if r[key]:
            lines.append(f"{label}: {len(r[key])}  {', '.join(r[key])}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true", help="write to the database (default: dry run)")
    ap.add_argument("--content", type=Path, default=None, help="content dir (default: CONTENT_DIR)")
    ap.add_argument("--db", default=None, help="database URL (default: DATABASE_URL / DATA_DIR/station.db)")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    args = ap.parse_args(argv)

    from models.store import Store
    from paths import content_dir
    from programs.repo import ProgramRepo
    try:
        store = Store(args.db)
        report = migrate(args.content or content_dir(), ProgramRepo.from_store(store), apply=args.apply,
                         actor="cli")
    except (OSError, ValueError, yaml.YAMLError) as e:
        print(f"cannot migrate: {e}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else format_report(report))
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
