"""Listener request intake (ENG-070/071/073/075/100/113): sanitize -> escalation check -> moderation.
Nothing a listener sends is ever auto-approved: requests land as `pending` (or `escalated`) and a
human approves them in the admin console. Guardrails/ASR are imported lazily because they are
optional (and built by other packages)."""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

log = logging.getLogger("api.intake")

CONSENT_DOC = "privacy-notice-v1"      # what the listener ticked on the form (ENG-113)


def sanitize(text: str | None, limit: int = 140) -> str:
    if not text:
        return ""
    try:
        from guardrails.sanitize import sanitize_listener_text
    except ImportError:
        from rj_poc import sanitize_listener_text
    return sanitize_listener_text(str(text), limit=limit)


def detect_sensitive(text: str):
    try:
        from guardrails.escalation import detect_sensitive as det
    except ImportError:
        return None
    try:
        return det(text)
    except Exception:
        log.exception("escalation check failed")
        return None


def moderate(text: str):
    """guardrails ModerationResult or None when the package is unavailable."""
    try:
        from guardrails.moderation import HeuristicModerator
    except ImportError:
        return None
    try:
        blocklist = None
        try:
            from guardrails.blocklists import default_blocklist
            blocklist = default_blocklist()
        except Exception:
            pass
        return HeuristicModerator(blocklist=blocklist).classify(text)
    except Exception:
        log.exception("moderation failed")
        return None


def screen(store, request_id: int, raw_text: str) -> dict:
    """Escalation + moderation for an existing request. Uses the RAW text (before PII scrubbing) so a
    self-harm message is caught even if sanitising mangled it. Returns {status, escalation, moderation}."""
    out: dict = {"status": "pending", "escalation": None, "moderation": None}
    if not raw_text:
        return out
    hit = detect_sensitive(raw_text)
    if hit:
        category, score = hit
        eid = store.add_escalation(category, raw_text[:1000], source="request", ref_id=request_id)
        try:
            store.set_request_status(request_id, "escalated", actor="intake", note=f"{category} ({score:.2f})")
        except ValueError:          # already decided by a moderator; the open escalation still flags it
            log.warning("request %s escalation (%s) after a moderator decision", request_id, category)
        out.update(status="escalated", escalation={"id": eid, "category": category, "score": score})
    res = moderate(raw_text)
    if res is not None:
        store.log_moderation("request", request_id, flagged=res.flagged, categories=res.categories,
                             provider=res.provider, text=raw_text[:1000])
        out["moderation"] = {"flagged": res.flagged, "categories": res.categories, "provider": res.provider}
    return out


def create_request(store, *, name: str, message: str, song: str | None, channel: str, contact=None,
                   consent: bool = False) -> dict:
    clean_name = sanitize(name, 40) or "A listener"
    clean_msg = sanitize(message, 280)
    clean_song = sanitize(song, 120) or None
    rid = store.add_request(clean_name, clean_msg, channel=channel, song_query=clean_song, contact=contact)
    if consent:
        store.add_consent(f"request:{rid}", "air_listener_message", document_ref=CONSENT_DOC,
                          granted_by="listener")
    result = screen(store, rid, " ".join(x for x in (name, message, song) if x))
    return {"id": rid, "status": result["status"], "name": clean_name, "message": clean_msg, "song": clean_song,
            "flagged": bool(result["moderation"] and result["moderation"]["flagged"]),
            "escalated": result["escalation"] is not None}


def update_request_fields(store, request_id: int, **vals) -> None:
    """Store has no generic request update; edit the row directly (message/name/song/audio_path)."""
    from models.db import listener_requests as t
    from models.store import _now
    cols = {"name": "display_name", "message": "message", "song": "song_query", "audio_path": "audio_path"}
    upd = {cols[k]: v for k, v in vals.items() if k in cols}
    if not upd:
        return
    with store.lock, store.engine.begin() as c:
        n = c.execute(t.update().where(t.c.id == request_id).values(updated_at=_now(), **upd)).rowcount
        if not n:
            raise KeyError(f"request {request_id} not found")


# --------------------------------------------------------------------------- #
# CAPTCHA (ENG-100): Cloudflare Turnstile. Checked when TURNSTILE_SECRET is configured; with
# REQUIRE_CAPTCHA=1 a missing secret fails closed instead of letting submissions through.
# --------------------------------------------------------------------------- #

TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def verify_turnstile(secret: str, token: str | None, ip: str | None, *, required: bool = False,
                     url: str = TURNSTILE_VERIFY_URL, timeout: float = 5.0) -> bool:
    """Server-side Turnstile check (siteverify). True without a secret unless `required`. Network or
    Cloudflare errors fail closed (the listener can retry)."""
    if not secret:
        if required:
            log.error("REQUIRE_CAPTCHA is on but TURNSTILE_SECRET is not set: refusing submissions")
        return not required
    if not token or len(token) > 2048:
        return False
    fields = {"secret": secret, "response": token}
    if ip and ip != "unknown":
        fields["remoteip"] = ip
    data = urllib.parse.urlencode(fields).encode()
    try:
        req = urllib.request.Request(url or TURNSTILE_VERIFY_URL, data,
                                     {"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read())
    except Exception as e:
        log.warning("turnstile verification failed: %s", e)
        return False
    if not res.get("success"):
        log.info("turnstile rejected a token: %s", res.get("error-codes"))
    return bool(res.get("success"))


# --------------------------------------------------------------------------- #
# Voice notes (ENG-073)
# --------------------------------------------------------------------------- #

AUDIO_TYPES = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mpeg": ".mp3", "audio/mp3": ".mp3",
               "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/aac": ".aac", "audio/wav": ".wav",
               "audio/x-wav": ".wav", "audio/wave": ".wav", "audio/flac": ".flac"}


def transcribe(path: Path, kind: str) -> str | None:
    """Offline ASR of a saved voice note via realtime.asr (faster-whisper). None when unavailable."""
    if not kind or not shutil.which("ffmpeg"):
        return None
    try:
        from realtime.asr import FasterWhisperASR
        asr = FasterWhisperASR()
    except Exception as e:
        log.info("voice-note ASR unavailable (%s); a moderator will type the transcript", e)
        return None
    with tempfile.TemporaryDirectory() as w:
        raw = Path(w) / "a.pcm"
        rate = getattr(getattr(asr, "fmt", None), "rate", 16000)
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(rate),
                            "-f", "s16le", str(raw)], capture_output=True, timeout=60)
        if r.returncode != 0:
            log.warning("could not decode voice note %s: %s", path.name, r.stderr[-300:])
            return None
        return asr._decode(raw.read_bytes()) or None


def process_voice_note(store, request_id: int, path: Path, kind: str) -> None:
    """Background job: transcript -> request message -> screening. Never raises."""
    try:
        text = transcribe(path, kind)
        if not text:
            return
        update_request_fields(store, request_id, message=sanitize(text, 280))
        screen(store, request_id, text)
        store.audit("asr", "request.transcribed", {"request_id": request_id})
    except Exception:
        log.exception("voice note processing failed for request %s", request_id)

