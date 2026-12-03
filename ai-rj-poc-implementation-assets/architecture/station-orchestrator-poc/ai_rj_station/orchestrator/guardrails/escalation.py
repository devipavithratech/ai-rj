"""Sensitive listener message detection and human escalation (ENG-075).

A detected message is never aired: the caller marks it "escalated", and `Escalator` records it in the
moderator queue (`store.add_escalation`) and optionally POSTs it to a webhook (Slack/Teams/pager bridge)."""
from __future__ import annotations

import json
import logging
import re
import urllib.request

from guardrails.normalize import match_variants

log = logging.getLogger("guardrails.escalation")

# category -> [(weight, regex)]; English, Tamil, Hindi and common transliterations.
SENSITIVE: dict[str, list[tuple[float, str]]] = {
    "self_harm": [
        (0.95, r"\b(?:kill(?:ing)?\s+my\s*self|end(?:ing)?\s+my\s+life|take\s+my\s+(?:own\s+)?life|suicid\w*|"
               r"want\s+to\s+die|wanna\s+die|don'?t\s+want\s+to\s+(?:live|be\s+alive)|better\s+off\s+dead|"
               r"no\s+reason\s+to\s+live|self[\s-]*harm\w*|cut(?:ting)?\s+my\s*(?:self|wrists?)|"
               r"overdose|jump\s+off\s+(?:a|the)\s+(?:bridge|building|roof)|this\s+is\s+my\s+last\s+(?:message|day|night))\b"),
        (0.95, r"\b(?:aatmahatya|atmahatya|khudkushi|khud\s*kushi|marna\s+chaht[aie]|jeena\s+nahi|mar\s+jaun?ga|"
               r"mar\s+jaungi|tharkolai|thatkolai|thar\s*kolai|saaga\s+poren|saga\s+poren|sethuduven|"
               r"saaganum\s+pola)\b"),
        (0.95, r"आत्महत्या|ख़ुदकुशी|खुदकुशी|मरना\s*चाहत|जीना\s*नहीं|मर\s*जाऊं|தற்கொலை|சாக\s*போறேன்|"
               r"சாகப்\s*போறேன்|சாகணும்|உயிரை\s*மாய்"),
    ],
    "abuse": [
        (0.85, r"\b(?:he|she|they|my\s+(?:husband|wife|father|dad|mother|mom|uncle|boss|teacher|step\w*|partner|boyfriend|"
               r"in-?laws?))\s+(?:beats?|hits?|hurts?|abuses?|touches?|locks?)\s+me\b"),
        (0.85, r"\b(?:being|been|getting)\s+(?:abused|molested|beaten|harassed|trafficked|stalked)\b|"
               r"\b(?:domestic\s+violence|sexual\s+abuse|child\s+abuse|dowry\s+harass\w*)\b"),
        (0.85, r"\b(?:i\s+am|i'm)\s+(?:scared|afraid)\s+(?:to\s+go\s+home|of\s+(?:my|him|her))\b"),
        (0.85, r"घरेलू\s*हिंसा|मारता\s*है|மாமியார்\s*கொடுமை|அடிக்கிறார்"),
    ],
    "medical_emergency": [
        (0.9, r"\b(?:heart\s+attack|can'?t\s+breathe|cannot\s+breathe|chest\s+pain|having\s+a\s+stroke|unconscious|not\s+breathing|"
              r"bleeding\s+(?:a\s+lot|badly|heavily)|having\s+a\s+seizure|swallowed\s+poison|need\s+an?\s+ambulance)\b"),
        (0.9, r"\b(?:call|send)\s+(?:an?\s+)?(?:ambulance|doctor|108|112)\b"),
    ],
    "threat": [
        (0.9, r"\b(?:i\s+will|i'll|i'm\s+going\s+to|gonna)\s+(?:kill|shoot|stab|bomb|attack|hurt|burn)\s+"
              r"(?:you|him|her|them|everyone|the|your|people|rj)\b"),
        (0.9, r"\b(?:bomb|explosive)s?\s+(?:at|in|near)\s+(?:the\s+)?(?:station|school|office|mall|temple|church|mosque)\b|"
              r"\b(?:planted|placed)\s+a\s+bomb\b"),
    ],
    "crisis": [
        (0.8, r"\b(?:help\s+me\s+please|please\s+help\s+me|someone\s+help\s+me|sos|(?:i'?m|i\s+am)\s+(?:trapped|"
              r"kidnapped|being\s+followed)|no\s+one\s+cares|all\s+alone\s+and|can'?t\s+go\s+on|give\s+up\s+on\s+life)\b"),
        (0.8, r"\b(?:bachao|kaapathunga|kapathunga|yaaravathu\s+help)\b|बचाओ|காப்பாத்துங்க"),
    ],
}
_COMPILED = {cat: [(w, re.compile(p, re.I)) for w, p in rules] for cat, rules in SENSITIVE.items()}

# Shown to moderators next to an escalation; never read on air by the RJ.
HELPLINES = {"self_harm": "Tele-MANAS 14416 / KIRAN 1800-599-0019", "abuse": "Women helpline 181 / Childline 1098",
             "medical_emergency": "Ambulance 108 / Emergency 112", "threat": "Police 112", "crisis": "Emergency 112"}


def detect_sensitive(text: str) -> tuple[str, float] | None:
    """Highest-scoring sensitive category, or None."""
    if not text:
        return None
    variants = match_variants(text)
    best = None
    for cat, rules in _COMPILED.items():
        for w, rx in rules:
            if any(rx.search(v) for v in variants) and (best is None or w > best[1]):
                best = (cat, w)
    return best


class Escalator:
    def __init__(self, store=None, webhook_url: str | None = None, *, timeout: float = 5.0):
        self.store = store
        self.webhook_url = webhook_url
        self.timeout = timeout

    @classmethod
    def from_env(cls, store=None) -> "Escalator":
        """Webhook from RJ_ESCALATION_WEBHOOK (or RJ_ESCALATION_WEBHOOK_FILE)."""
        from paths import secret
        return cls(store, secret("RJ_ESCALATION_WEBHOOK") or None)

    def check(self, text: str, source: str, ref_id=None) -> str | None:
        """Return the category (and escalate) if `text` is sensitive, else None. Never raises."""
        hit = detect_sensitive(text)
        if not hit:
            return None
        category, score = hit
        log.warning("escalating %s message from %s (ref %s)", category, source, ref_id)
        if self.store is not None and hasattr(self.store, "add_escalation"):
            try:
                self.store.add_escalation(category, text, source=source, ref_id=ref_id)
            except Exception as e:
                log.error("could not store escalation: %s", e)
        if self.webhook_url:
            self._post({"category": category, "score": score, "source": source, "ref_id": ref_id,
                        "text": text, "helpline": HELPLINES.get(category)})
        return category

    def _post(self, payload: dict) -> None:
        try:
            req = urllib.request.Request(self.webhook_url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                resp.read()
        except Exception as e:
            log.error("escalation webhook failed: %s", e)
