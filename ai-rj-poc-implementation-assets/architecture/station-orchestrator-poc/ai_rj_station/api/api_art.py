"""Album art for the player (ENG-092): GET /api/art/<track id> and a generated placeholder.

Lookup order for a library track:
  1. cached cover   DATA_DIR/art/<id>.jpg (written at upload / first request)
  2. image file next to the audio: <stem>.jpg|.png|.webp, cover.*, folder.*
  3. remote URL in the track metadata (sidecar/extra): art_url, cover_url or cover_art_url, or a
     MusicBrainz release id (release_mbid) -> Cover Art Archive front image (302 redirect)
  4. cover embedded in the audio file (ID3 APIC / FLAC picture / MP4 covr), extracted once with ffmpeg
  5. a generated SVG placeholder (colour + initial from the title), also used for RJ segments."""
from __future__ import annotations

import hashlib
import html
import logging
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger("api.art")

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
MEDIA_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
CAA = "https://coverartarchive.org/release/{}/front-500"

RJ_KINDS = {"link", "break", "weather_time", "news", "trivia", "dedication", "station_id", "promo",
            "disclosure", "urgent", "back_announce", "show", "show_block", "jingle"}


def placeholder_svg(seed: str = "", kind: str = "") -> str:
    """Deterministic 300x300 cover: two-tone gradient from a hash of the seed + an initial (or "RJ"
    for RJ segments). Pure text, no external assets."""
    seed = (seed or "").strip()
    h = int(hashlib.sha1((seed or kind or "airj").encode("utf-8")).hexdigest()[:8], 16)
    hue, hue2 = h % 360, (h // 360) % 360
    rj = (kind or "").lower() in RJ_KINDS
    letter = "RJ" if rj else (next((ch for ch in seed if ch.isalnum()), "") or "♫").upper()
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 300" width="300" height="300" role="img" '
        f'aria-label="{html.escape(seed or "AI-RJ Radio")}">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="hsl({hue},62%,42%)"/><stop offset="1" stop-color="hsl({hue2},58%,24%)"/>'
        '</linearGradient></defs><rect width="300" height="300" fill="url(#g)"/>'
        '<circle cx="150" cy="150" r="96" fill="none" stroke="rgba(255,255,255,.18)" stroke-width="18"/>'
        '<text x="150" y="150" dy=".35em" text-anchor="middle" font-family="system-ui,sans-serif" '
        f'font-size="{96 if rj else 128}" font-weight="700" fill="#fff">{html.escape(letter)}</text></svg>'
    )


def remote_art_url(meta: dict) -> str | None:
    for k in ("art_url", "cover_url", "cover_art_url"):
        v = str(meta.get(k) or "").strip()
        if v.startswith("https://"):
            return v
    mbid = str(meta.get("release_mbid") or "").strip().lower()
    if len(mbid) == 36 and all(c in "0123456789abcdef-" for c in mbid):
        return CAA.format(mbid)
    return None


def local_art_file(audio: Path) -> Path | None:
    for name in [audio.stem] + ["cover", "folder", "front"]:
        for ext in IMAGE_EXT:
            p = audio.with_name(name + ext)
            if p.is_file():
                return p
    return None


def extract_embedded_art(audio: Path, dest: Path, timeout: float = 20) -> Path | None:
    """Embedded cover -> dest (JPEG, max 600 px wide). Writes `<dest>.none` when the file has none so
    the next request does not run ffmpeg again. Returns dest or None."""
    marker = dest.with_name(dest.name + ".none")
    if dest.is_file():
        return dest
    if marker.exists() or not Path(audio).is_file() or not shutil.which("ffmpeg"):
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part.jpg")
    try:
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(audio), "-an", "-map", "0:v:0",
                            "-frames:v", "1", "-vf", "scale='min(600,iw)':-2", str(tmp)],
                           capture_output=True, timeout=timeout)
        if r.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
            tmp.replace(dest)
            return dest
    except (OSError, subprocess.SubprocessError) as e:
        log.info("cover extraction failed for %s: %s", Path(audio).name, e)
    finally:
        tmp.unlink(missing_ok=True)
    marker.write_text("", encoding="utf-8")
    return None


def track_row(store, track_id: int) -> dict | None:
    import sqlalchemy as sa
    from models.db import tracks as t
    rows = store._select(sa.select(t).where(t.c.id == int(track_id)))
    return rows[0] if rows else None


def resolve(store, data_dir: Path, track_id: int) -> tuple[str, object] | None:
    """('file', Path) | ('redirect', url) | ('svg', text) for a track; None when the id is unknown."""
    row = track_row(store, track_id)
    if row is None:
        return None
    cached = Path(data_dir) / "art" / f"{int(track_id)}.jpg"
    if cached.is_file():
        return "file", cached
    audio = Path(str(row.get("path") or ""))
    if audio.parent.is_dir():
        p = local_art_file(audio)
        if p is not None:
            return "file", p
    meta = dict(row.get("extra") or {})
    url = remote_art_url(meta)
    if url:
        return "redirect", url
    p = extract_embedded_art(audio, cached)
    if p is not None:
        return "file", p
    return "svg", placeholder_svg(row.get("title") or "", "song")
