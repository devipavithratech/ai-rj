"""One entry point for script checks (ENG-053/051/052/030/114) and listener-message screening (ENG-050/075).

`check_script` generalises `rj_poc.check_script` to every segment kind: it accepts today's
`rj_poc.build_context` dict (must_mention defaults to [next_track.title]) and the extended ctx contract
(news / trivia / station_id without next_track, explicit `must_mention`, `allowed_facts`)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from guardrails.blocklists import POLITICS, Blocklist, default_blocklist
from guardrails.escalation import Escalator, detect_sensitive
from guardrails.factcheck import invented_numbers, unknown_entities
from guardrails.moderation import HeuristicModerator, ModerationResult
from guardrails.normalize import normalize
from guardrails.sanitize import has_injection, sanitize_listener_text

# Stable prefixes so callers can route on problem type.
P_BANNED = "contains a banned word/topic"
P_POLITICS = "politics:"
P_MODERATION = "moderation flagged"
P_ENTITIES = "entities not present in context"
P_NUMBERS = "numbers not present in context"
P_FACTS = "used_facts not copied from context"

_WORDS = re.compile(r"[\w'’]+")
_MARKUP = re.compile(r"[*_#<>{}\[\]|`\\]|https?://|www\.|\S+@\S+\.\w+")
_default_moderator = HeuristicModerator()
# Categories that do not reject a listener message: injection and PII are stripped by the sanitiser,
# and "I'm human" is only a policy problem when the RJ says it.
LISTENER_IGNORED = ("injection", "pii", "ai_disclosure")


def wc(text: str) -> int:
    return len(_WORDS.findall(text))


def must_mention(ctx: dict) -> list[str]:
    if "must_mention" in ctx and ctx["must_mention"] is not None:
        return [m for m in ctx["must_mention"] if str(m).strip()]
    nt = ctx.get("next_track")
    return [nt["title"]] if nt and nt.get("title") else []


def allowed_facts(ctx: dict) -> list[str]:
    """Every fact string a script may cite in used_facts."""
    facts = list(ctx.get("allowed_facts") or [])
    for key in ("next_track", "prev_track"):
        facts += list((ctx.get(key) or {}).get("facts") or [])
    facts += [t for t in (ctx.get("trivia") or []) if isinstance(t, str)]
    facts += [n.get("headline", "") for n in (ctx.get("news") or []) if isinstance(n, dict)]
    return [f for f in facts if f]


def _context_names(ctx: dict) -> list[str]:
    """Titles/artists/persona/station: allowlisted for the blocklist (a song called "Highway to Hell")."""
    out = []
    for key in ("next_track", "prev_track"):
        t = ctx.get(key) or {}
        out += [t.get("title"), t.get("artist")]
    out += [ctx.get("persona_name"), (ctx.get("station") or {}).get("name"), (ctx.get("program") or {}).get("name")]
    return [str(x) for x in out if x]


def _fact_key(s: str) -> str:
    return normalize(str(s)).rstrip(" .!?")


def check_script(script: dict, ctx: dict, max_words: int, *, lang: str = "en", blocklist: Blocklist | None = None,
                 moderator=None, repetition=None) -> list[str]:
    """Return a list of problems; empty list == safe to air.

    blocklist None -> default lists from CONTENT_DIR; moderator None -> offline heuristic (pass False to
    skip); repetition None -> no repetition check (pass a RepetitionGuard)."""
    text = script.get("text") if isinstance(script, dict) else None
    if not isinstance(text, str) or not text.strip():
        return ["missing 'text'"]
    ctx = ctx or {}
    problems: list[str] = []
    n = wc(text)
    if n > max_words:
        problems.append(f"too long: {n} words, limit {max_words}")
    if _MARKUP.search(text):
        problems.append("contains markup or URL")
    low = normalize(text)
    missing = [m for m in must_mention(ctx) if normalize(m) not in low]
    if missing:
        title = (ctx.get("next_track") or {}).get("title")
        problems.append(f"must mention the song title: {missing}" if title in missing else f"must mention: {missing}")
    names = _context_names(ctx)
    bl = blocklist if blocklist is not None else default_blocklist()
    hits = bl.matches(text, lang, extra_allow=names)
    banned = [f"{c}:{t}" for c, t in hits if c != POLITICS]
    political = [t for c, t in hits if c == POLITICS]
    if banned:
        problems.append(f"{P_BANNED}: {banned}")
    if political:
        problems.append(f"{P_POLITICS} mentions {political} (use the neutral template)")
    invented = invented_numbers(text, ctx)
    if invented:
        problems.append(f"{P_NUMBERS}: {invented}")
    used = script.get("used_facts", [])
    if not isinstance(used, list):
        problems.append(f"{P_FACTS} (used_facts must be a list)")
    else:
        known = {_fact_key(f) for f in allowed_facts(ctx)}
        if any(_fact_key(f) not in known for f in used):
            problems.append(P_FACTS)
    unknown = unknown_entities(text, ctx, allowed=[*names, *allowed_facts(ctx)])
    if unknown:
        problems.append(f"{P_ENTITIES}: {unknown}")
    if moderator is not False:
        verdict: ModerationResult = (moderator or _default_moderator).classify(text)
        if verdict.flagged:
            problems.append(f"{P_MODERATION}: {verdict.flagged_categories or sorted(verdict.categories)}")
    if repetition is not None:
        problems += repetition.problems(text)
    problems += _tamil_problems(text, ctx, names, max_words)
    return problems


def _tamil_problems(text: str, ctx: dict, names, max_words: int) -> list[str]:
    """AIRJ-132: Tamil / Tanglish program talk must be in Tamil script, without romanised Tamil or digits that
    the Tamil voice would misread, and fit the slot by speaking time."""
    style = ctx.get("language_style")
    if not style or str(style).lower() not in ("tamil", "tanglish"):
        return []
    try:
        from programs.tamil_style import check
        from tts.normalize_ta import normalize_ta
    except ImportError:                               # normaliser not installed: script checks only
        from programs.tamil_style import check
        normalize_ta = None
    allowed = [str(n) for n in (names or [])]
    prog = ctx.get("program") or {}
    allowed += [str(v) for v in (prog.get("name"), prog.get("host"), ctx.get("station_name"), ctx.get("persona_name")) if v]
    return check(text, style, allowed=allowed, max_words=max_words, normalizer=normalize_ta)


def needs_neutral_template(problems: list[str]) -> bool:
    """True when the script touched politics: skip regeneration and air the neutral template."""
    return any(p.startswith(P_POLITICS) for p in problems)


# --------------------------------------------------------------------------- #
# Listener messages (requests / dedications)
# --------------------------------------------------------------------------- #

@dataclass
class ScreenResult:
    allowed: bool                  # safe to use on air (after sanitising)
    status: str                    # "approved" | "rejected" | "escalated"
    name: str
    message: str                   # sanitised text: the only version that may reach an LLM or the air
    reasons: list = field(default_factory=list)
    moderation: ModerationResult | None = None
    escalation: str | None = None
    injection_stripped: bool = False


def screen_listener_text(name: str, message: str, *, lang: str = "en", blocklist: Blocklist | None = None,
                         moderator=None, escalator: Escalator | None = None, source: str = "listener",
                         ref_id=None, store=None) -> ScreenResult:
    """Escalation check on the RAW text first (so a crisis is never lost to sanitising), then sanitise,
    then blocklist + moderation on the sanitised text. Moderation verdicts are stored when `store` is given."""
    raw = f"{name or ''} {message or ''}".strip()
    category = escalator.check(raw, source, ref_id) if escalator else (detect_sensitive(raw) or (None,))[0]
    clean_name = sanitize_listener_text(name or "", 30) or "a listener"
    clean_msg = sanitize_listener_text(message or "")
    injected = has_injection(message or "") or has_injection(name or "")
    if category:
        return ScreenResult(False, "escalated", clean_name, clean_msg, [f"sensitive: {category}"],
                            escalation=category, injection_stripped=injected)
    reasons = []
    bl = blocklist if blocklist is not None else default_blocklist()
    hits = bl.find(f"{clean_name} {clean_msg}", lang)
    if hits:
        reasons.append(f"{P_BANNED}: {hits}")
    mod = moderator or _default_moderator
    # Moderate the raw text (PII / abuse that sanitising hid is still a signal), minus the injection
    # category: injection sentences are already removed from what we air.
    verdict = mod.classify(raw)
    cats = {k: v for k, v in verdict.categories.items() if k not in LISTENER_IGNORED}
    flagged = [k for k, v in cats.items() if v >= 0.5]
    if flagged:
        reasons.append(f"{P_MODERATION}: {sorted(flagged)}")
    if store is not None:
        from guardrails.moderation import log_moderation
        log_moderation(store, "listener_request", ref_id, verdict, text=clean_msg)
    if not clean_msg.strip():
        reasons.append("nothing left after sanitising")
    ok = not reasons
    return ScreenResult(ok, "approved" if ok else "rejected", clean_name, clean_msg, reasons, verdict, None, injected)
