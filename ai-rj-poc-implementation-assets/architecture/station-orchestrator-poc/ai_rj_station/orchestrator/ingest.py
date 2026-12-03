#!/usr/bin/env python3
"""Track ingest (ENG-021): analyse audio, fill sidecar JSON, optionally look up MusicBrainz and
upsert into the tracks table.

    python ingest.py <music_dir>                      # dry run: analyse + report, writes nothing
    python ingest.py <music_dir> --write              # also write/merge <track>.json sidecars
    python ingest.py <music_dir> --musicbrainz        # look up mbid/album/year (1 request/s)
    python ingest.py <music_dir> --db sqlite:///x.db  # upsert into models.store.Store (+ similarity embedding)
    python ingest.py <music_dir> --write --upload     # also put audio + sidecar into media storage
                                                      # (STORAGE_BACKEND=s3 -> S3/MinIO, key music/<rel path>)

Human-entered fields (facts, intro_ms, licence, ...) are never overwritten unless --force; the
detected values are always kept under the sidecar's "analysis" key for the operator to compare.
Tracks without a licence reference are flagged and stored inactive (never scheduled) unless
--allow-unlicensed.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

log = logging.getLogger("ingest")

AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a"}
MEASURED = ("duration_s", "lufs")                       # objective: always refreshed
DETECTED = ("bpm", "energy", "intro_ms", "outro_ms")      # filled when missing, replaced only with --force
USER_AGENT = "AI-RJ-Station/0.1 ( https://github.com/arffy/ai-rj )"


class MusicBrainzClient:
    """Minimal recording search (https://musicbrainz.org/doc/MusicBrainz_API). MusicBrainz requires a
    meaningful User-Agent and at most ~1 request/second."""

    BASE = "https://musicbrainz.org/ws/2/recording/"

    def __init__(self, user_agent: str = USER_AGENT, min_interval: float = 1.0, fetch=None, min_score: int = 90):
        self.user_agent, self.min_interval, self.min_score = user_agent, min_interval, min_score
        self.fetch = fetch or self._fetch
        self._last = 0.0

    def _fetch(self, url: str) -> dict:
        req = urllib.request.Request(url, headers={"User-Agent": self.user_agent, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))

    def lookup(self, title: str, artist: str) -> dict | None:
        q = f'recording:"{title}"' + (f' AND artist:"{artist}"' if artist and artist != "Unknown" else "")
        url = f"{self.BASE}?{urllib.parse.urlencode({'query': q, 'fmt': 'json', 'limit': 1})}"
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        try:
            data = self.fetch(url)
        except Exception as e:
            log.warning("MusicBrainz lookup failed for %s - %s: %s", artist, title, e)
            return None
        recs = data.get("recordings") or []
        if not recs or int(recs[0].get("score", 0)) < self.min_score:
            return None
        r = recs[0]
        out = {"mbid": r.get("id")}
        rel = (r.get("releases") or [{}])[0]
        if rel.get("id"):
            out["release_mbid"] = rel["id"]      # Cover Art Archive key for album art
        if rel.get("title"):
            out["album"] = rel["title"]
        date = r.get("first-release-date") or rel.get("date") or ""
        if date[:4].isdigit():
            out["year"] = int(date[:4])
        return out


def merge_meta(meta: dict, analysis: dict, *, force: bool = False) -> tuple[dict, list[str]]:
    """Merge analysis results into a sidecar dict. Returns (new_meta, changed_keys)."""
    out, changed = dict(meta), []
    for k in MEASURED + DETECTED:
        v = analysis.get(k)
        if v is None:
            continue
        missing = out.get(k) in (None, 0, "")
        if (k in MEASURED or force or missing) and out.get(k) != v:
            out[k] = v
            changed.append(k)
    out["analysis"] = {**{k: analysis.get(k) for k in MEASURED + DETECTED},
                       "analysed_at": datetime.now().isoformat(timespec="seconds")}
    return out, changed


def _default_meta(path: Path) -> dict:
    return {"title": path.stem.replace("_", " ").title(), "artist": "Unknown", "language": "en",
            "mood": "upbeat", "facts": []}


def _embed(store, track_id: int, path: Path, row: dict) -> None:
    """Metadata embedding for 'songs like this one' (ENG-103): pgvector on PostgreSQL, JSON elsewhere."""
    from types import SimpleNamespace

    from selector.similarity import MODEL, embed
    fields = {k: row.get(k) for k in ("energy", "bpm", "year", "popularity", "mood", "language", "genre", "tags")}
    if isinstance(fields["genre"], (list, tuple)):
        fields["genre"] = ",".join(fields["genre"])
    store.upsert_embedding(track_id, embed(SimpleNamespace(path=path, **fields)), model=MODEL)


def ingest_file(path: Path, *, write: bool = False, force: bool = False, mb: MusicBrainzClient | None = None,
                store=None, allow_unlicensed: bool = False, analyze=None, storage=None, root: Path | None = None) -> dict:
    """Analyse one file; returns a report dict (path, status, changed, issues, meta)."""
    if analyze is None:
        from audio.analysis import analyze_track as analyze
    side = path.with_suffix(".json")
    report = {"path": str(path), "status": "ok", "changed": [], "issues": []}
    try:
        meta = json.loads(side.read_text(encoding="utf-8")) if side.exists() else _default_meta(path)
        if not side.exists():
            report["issues"].append("no sidecar: created with placeholder title/artist")
        meta, changed = merge_meta(meta, analyze(path), force=force)
        if mb is not None and (force or not meta.get("mbid")):
            found = mb.lookup(meta.get("title", ""), meta.get("artist", "")) or {}
            for k, v in found.items():
                if v and (force or not meta.get(k)):
                    meta[k] = v
                    changed.append(k)
        report["changed"] = changed
    except Exception as e:
        log.exception("analysis failed for %s", path.name)
        return {**report, "status": "error", "issues": [str(e)]}
    if not meta.get("licence"):
        report["issues"].append("missing licence reference")
        report["status"] = "ok" if allow_unlicensed else "needs_licence"
    if write:
        side.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if store is not None:
        row = {k: v for k, v in meta.items() if k != "analysis"}
        row.update(path=str(path), extra_analysis=meta.get("analysis"),
                   active=bool(meta.get("licence")) or allow_unlicensed)
        report["track_id"] = store.upsert_track(row)
        if hasattr(store, "upsert_embedding"):
            try:
                _embed(store, report["track_id"], path, row)
            except Exception as e:                  # similarity is optional: never fail the ingest
                log.warning("embedding failed for %s: %s", path.name, e)
                report["issues"].append(f"embedding failed: {e}")
    if storage is not None:
        rel = path.relative_to(root).as_posix() if root is not None else path.name
        report["key"] = storage.put(f"music/{rel}", path)
        if side.exists():
            storage.put(f"music/{Path(rel).with_suffix('.json').as_posix()}", side)
    report["meta"] = meta
    return report


def ingest_dir(music_dir, **kw) -> list[dict]:
    files = [p for p in sorted(Path(music_dir).rglob("*")) if p.suffix.lower() in AUDIO_EXT]
    return [ingest_file(p, root=Path(music_dir), **kw) for p in files]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("music_dir", type=Path)
    ap.add_argument("--write", action="store_true", help="write/merge sidecar JSON files")
    ap.add_argument("--force", action="store_true", help="overwrite human-entered fields with detected values")
    ap.add_argument("--musicbrainz", action="store_true", help="look up mbid/album/year (network, 1 req/s)")
    ap.add_argument("--db", help="SQLAlchemy URL or sqlite path; upserts into the tracks table")
    ap.add_argument("--allow-unlicensed", action="store_true", help="keep tracks without licence active")
    ap.add_argument("--json", action="store_true", help="print the full report as JSON")
    ap.add_argument("--upload", action="store_true",
                    help="put audio + sidecar into media storage (STORAGE_BACKEND, see storage.py) as music/<path>")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if not args.music_dir.is_dir():
        ap.error(f"not a directory: {args.music_dir}")
    store = None
    if args.db:
        from models.store import Store       # lazy: SQLAlchemy only needed with --db
        store = Store(args.db)
    storage = None
    if args.upload:
        from storage import get_storage
        storage = get_storage()
    try:
        reports = ingest_dir(args.music_dir, write=args.write, force=args.force,
                             mb=MusicBrainzClient() if args.musicbrainz else None, store=store,
                             allow_unlicensed=args.allow_unlicensed, storage=storage)
    finally:
        if store is not None:
            store.close()
    if args.json:
        print(json.dumps(reports, indent=2, default=str))
    else:
        for r in reports:
            a = r.get("meta", {}).get("analysis", {})
            print(f"{r['status']:13s} {Path(r['path']).name:28s} dur={a.get('duration_s')} lufs={a.get('lufs')} "
                  f"bpm={a.get('bpm')} energy={a.get('energy')} intro={a.get('intro_ms')} outro={a.get('outro_ms')}"
                  f"{'  changed=' + ','.join(r['changed']) if r['changed'] else ''}"
                  f"{'  ! ' + '; '.join(r['issues']) if r['issues'] else ''}")
        if not args.write:
            print("(dry run: pass --write to update sidecars)")
    return 1 if any(r["status"] == "error" for r in reports) else 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())
