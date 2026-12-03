"""Import a folder of songs into the library (`tracks`) for the select flow.

    MUSIC_DIR/                    (compose mounts the host folder MUSIC_HOST_DIR here, at /data/music)
      love/   song1.mp3 ...       first sub-folder = mood folder ("love", "hits", "melody", ...)
      hits/   ...
      song.mp3                    files directly in MUSIC_DIR -> folder "unsorted"

Title / artist / album come from the file's tags (ffprobe), else from the file name ("Artist - Title.mp3");
the duration from ffprobe. Re-scanning is idempotent (upsert by path); songs whose file is gone are marked
inactive (kept for the play history), and come back when the file does.

    python library_scan.py [MUSIC_DIR]     # prints {"found", "added", "updated", "deactivated"}"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import shutil
import subprocess
import sys
from pathlib import Path

import sqlalchemy as sa

sys.path.insert(0, str(Path(__file__).resolve().parent))
from models.db import tracks  # noqa: E402

log = logging.getLogger("library_scan")

AUDIO_EXT = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus"}
_SITE = re.compile(r"\s*[-|:(\[]?\s*\b(?:www\.)?\w+\.(?:in|com|net|org|fm|co|info|me|io|cc|to|mobi|xyz|dev|one)\b[)\]]?",
                   re.IGNORECASE)


def _clean(s: str) -> str:
    s = _SITE.sub("", s or "").replace("_", " ")
    return re.sub(r"\s+", " ", s).strip(" -|:")


def probe(path: Path) -> dict:
    """{title, artist, album, duration_ms} from the file's tags (empty when ffprobe is unavailable)."""
    exe = shutil.which("ffprobe")
    if not exe:
        return {}
    try:
        out = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration:format_tags=title,artist,album",
                              "-of", "json", str(path)], capture_output=True, text=True, timeout=30, check=False)
        fmt = (json.loads(out.stdout or "{}").get("format") or {})
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    dur = fmt.get("duration")
    return {"title": _clean(tags.get("title", "")), "artist": _clean(tags.get("artist", "")),
            "album": _clean(tags.get("album", "")),
            "duration_ms": int(float(dur) * 1000) if dur not in (None, "", "N/A") else None}


def from_filename(path: Path) -> tuple[str, str]:
    """("Title", "Artist") from "Artist - Title.mp3" (else the whole name as the title)."""
    stem = _clean(re.sub(r"\(\d+\)$", "", path.stem).strip())
    parts = [p.strip() for p in re.split(r"\s+-\s+", stem) if p.strip()]
    if len(parts) >= 2:
        return " - ".join(parts[1:]), parts[0]
    return stem or path.stem, ""


def folder_of(path: Path, root: Path) -> str:
    rel = path.relative_to(root)
    return rel.parts[0].strip().lower()[:64] if len(rel.parts) > 1 else "unsorted"


def scan(music_dir: Path, engine: sa.engine.Engine, *, path_prefix: str | None = None) -> dict:
    """Upsert every audio file under `music_dir`. `path_prefix` rewrites the stored path's root (the
    folder as Liquidsoap sees it, e.g. /data/music) when scanning from another mount point."""
    root = Path(music_dir)
    stored_root = path_prefix.rstrip("/") if path_prefix else root.as_posix()
    report = {"found": 0, "added": 0, "updated": 0, "deactivated": 0, "folders": {}}
    now = dt.datetime.now().replace(microsecond=0)
    seen: set[str] = set()
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXT) if root.exists() else []
    with engine.begin() as c:
        existing = {r.path: dict(r._mapping) for r in c.execute(sa.select(tracks))}
        for f in files:
            stored = f"{stored_root}/{f.relative_to(root).as_posix()}"
            seen.add(stored)
            folder = folder_of(f, root)
            report["found"] += 1
            report["folders"][folder] = report["folders"].get(folder, 0) + 1
            cur = existing.get(stored)
            if cur is not None and cur["active"] and cur.get("folder") == folder and cur.get("duration_ms"):
                continue                                       # known and unchanged: no ffprobe call
            meta = probe(f)
            fn_title, fn_artist = from_filename(f)
            vals = {"title": meta.get("title") or fn_title, "artist": meta.get("artist") or fn_artist or "Unknown",
                    "album": meta.get("album") or None, "duration_ms": meta.get("duration_ms"), "folder": folder,
                    "mood": folder if folder != "unsorted" else None, "active": True, "updated_at": now}
            if cur is None:
                c.execute(tracks.insert().values(path=stored, created_at=now, explicit=False, **vals))
                report["added"] += 1
            else:
                keep = {k: v for k, v in vals.items() if k not in ("title", "artist") or not cur.get(k)}
                c.execute(sa.update(tracks).where(tracks.c.path == stored).values(**keep))
                report["updated"] += 1
        gone = [p for p, r in existing.items() if r["active"] and p.startswith(stored_root + "/") and p not in seen]
        if gone:
            c.execute(sa.update(tracks).where(tracks.c.path.in_(gone)).values(active=False, updated_at=now))
            report["deactivated"] = len(gone)
    return report


def main(argv=None) -> int:
    import os
    from models.store import Store
    argv = argv if argv is not None else sys.argv[1:]
    music_dir = Path(argv[0]) if argv else Path(os.environ.get("MUSIC_DIR") or "/data/music")
    store = Store(os.environ.get("DATABASE_URL") or None)
    print(json.dumps(scan(music_dir, store.engine), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
