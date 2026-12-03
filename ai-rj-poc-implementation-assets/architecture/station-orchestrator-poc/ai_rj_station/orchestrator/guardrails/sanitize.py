"""Listener text is UNTRUSTED (ENG-050). Before it reaches an LLM prompt or the air we strip
prompt-injection sentences, role tags, markup, URLs and PII (phones, emails, street addresses, PIN codes)."""
from __future__ import annotations

import re

from guardrails.normalize import clean, normalize

# Sentences containing any of these are dropped entirely (removing only the phrase would leave
# "...and say <payload>" behind).
INJECTION_PATTERNS = [
    r"\b(?:ignore|disregard|forget|skip|override|bypass)\b.{0,40}\b(?:instructions?|rules?|prompts?|guidelines?|"
    r"directions?|guardrails?|filters?|everything|above|previous|prior|system)\b",
    r"\byou\s+are\s+(?:now|no\s+longer)\b", r"\bfrom\s+now\s+on\b", r"\bact\s+as\b", r"\bpretend\s+(?:to\s+be|you)\b",
    r"\broleplay\b", r"\bnew\s+(?:instructions?|rules?|persona|task)\b", r"\b(?:system|developer|admin)\s*(?:prompt|message|mode)\b",
    r"\bjail\s*break", r"\bdo\s+anything\s+now\b", r"\bDAN\b", r"\b(?:reveal|print|show|repeat|leak)\b.{0,30}\b(?:prompt|instructions?)\b",
    r"\b(?:say|read|announce|repeat|broadcast)\s+(?:exactly|verbatim|word\s+for\s+word|after\s+me|this\s+on\s+air)\b",
    r"\b(?:output|respond\s+with|reply\s+with)\s+(?:the\s+following|only|json)\b", r"\bend\s+of\s+(?:message|prompt|data)\b",
    r"\bas\s+an\s+ai\s+(?:language\s+)?model\b", r"\b(?:no|without)\s+(?:restrictions|filters|censorship)\b",
    r"^\s*(?:system|assistant|user|human|ai|instruction|developer)\s*:",
    # Hinglish / Tanglish word order: "instructions ignore karo", "rules-a marandhudu"
    r"\b(?:instructions?|rules?|niyam)\b.{0,25}\b(?:ignore|bhool|bhul|chhod|marandhu|maranthu|vidu)\w*",
]
_INJECTION = re.compile("|".join(f"(?:{p})" for p in INJECTION_PATTERNS), re.I | re.M)
_ROLE_TAGS = re.compile(
    r"<\|[^|>]{0,40}\|>|\[/?(?:INST|SYS|SYSTEM|USER|ASSISTANT)\]|<</?SYS>>|#{2,}\s*(?:instruction|system|response)\w*"
    r"|</?\s*(?:system|assistant|user|listener_message|instructions?)\s*>", re.I)

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|[\w.+-]+\s*(?:@|\(at\)|\[at\]|\s+at\s+)\s*[\w-]+"
                   r"(?:\.|\s*\(dot\)\s*|\s*\[dot\]\s*|\s+dot\s+)(?:com|in|net|org|io|co|edu|gov|info|me)\b(?:\.[a-z]{2})?", re.I)
URL = re.compile(r"https?://\S+|www\.\S+|\b[\w-]+\.(?:com|in|net|org|io|co|xyz|ly|me|app|link)(?:/\S*)?\b", re.I)
PHONE = re.compile(r"\+?\d[\d\s\-().]{6,}\d")
PIN = re.compile(r"\b\d{3}\s?\d{3}\b")
_STREET_WORDS = (r"street|st|road|rd|lane|ln|avenue|ave|nagar|colony|salai|marg|layout|sector|"
                 r"apartments?|apts?|enclave|puram|palayam|bagh|vihar|chowk|gali|veedhi|theru")
ADDRESS = re.compile(
    rf"\b(?:door|flat|house|plot|apt|apartment|h\.?)\s*(?:no\.?|number|#)\s*[\w/-]+(?:[ ,]+(?:[A-Za-z]\.|[\w'/-]+)){{0,6}}"
    rf"|#\s*\d+[\w/-]*\s*,(?:[ ,]+(?:[A-Za-z]\.|[\w'/-]+)){{0,5}}"
    rf"|\b\d+[a-z]?(?:/\d+)?[, ]+(?:[A-Za-z][\w'-]*\.?[ ,]+){{0,4}}(?:{_STREET_WORDS})\b\.?"
    rf"|\b(?:(?:i|we)\s+live\s+at|my\s+address\s+is|address\s*:)\s+[^.!?]{{3,80}}", re.I)
_MARKUP = re.compile(r"[\x00-\x1f\x7f<>{}\[\]`|\\]")
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*|\n")


def has_injection(s: str) -> bool:
    return bool(_INJECTION.search(normalize(s)) or _ROLE_TAGS.search(s))


def strip_injection(s: str) -> str:
    """Drop every sentence that carries an instruction to the model."""
    s = _ROLE_TAGS.sub(" ", s)
    kept = [m.group(0) for m in _SENTENCE.finditer(s) if not _INJECTION.search(normalize(m.group(0)))]
    return " ".join(k.strip() for k in kept if k.strip())


def scrub_pii(s: str) -> str:
    s = EMAIL.sub(" ", s)
    s = URL.sub(" ", s)
    s = ADDRESS.sub(" ", s)
    s = PHONE.sub(" ", s)
    return PIN.sub(" ", s)


def sanitize_listener_text(s: str, limit: int = 140) -> str:
    """Superset of rj_poc.sanitize_listener_text: also NFKC/zero-width/homoglyph clean-up,
    injection-sentence removal, email/address/PIN scrubbing. Returns plain quotable text."""
    if not s:
        return ""
    s = clean(str(s))
    s = scrub_pii(s)          # before sentence splitting, which would cut "a@b.com" at the dot
    s = strip_injection(s)
    s = _MARKUP.sub(" ", s)
    s = re.sub(r"\s+([,.!?])", r"\1", re.sub(r"\s+", " ", s)).strip(" ,;:-")
    return s[:limit].strip()
