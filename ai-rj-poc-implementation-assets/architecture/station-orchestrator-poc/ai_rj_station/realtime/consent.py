"""Spoken consent capture before a caller can be aired (ENG-088).

State machine:   IDLE --start()--> AWAITING --yes--> GRANTED
                                        |--no---> DENIED
                                        |--unclear (x max_attempts)--> DENIED (fail closed)
Each answer is matched against yes/no phrases in English, Tamil and Hindi (native script and
romanised). On GRANTED the record (timestamp, transcript, audio reference) is stored through a
duck-typed `store.add_consent(subject, scope, *, document_ref, granted_by, expires=None)`
(models.store.Store). If storing fails, consent is treated as NOT granted: no stored record,
no airing.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass, field

log = logging.getLogger("realtime.consent")

PROMPTS = {
    "en": "Before we go on, this call may be aired on the radio. Is that okay with you? Please say yes or no.",
    "ta": "தொடங்குவதற்கு முன், இந்த அழைப்பு வானொலியில் ஒலிபரப்பப்படலாம். உங்களுக்கு சம்மதமா? ஆம் அல்லது இல்லை என்று சொல்லுங்கள்.",
    "hi": "शुरू करने से पहले, यह कॉल रेडियो पर प्रसारित हो सकती है। क्या आप सहमत हैं? कृपया हाँ या ना कहें।",
}
REPROMPT = {"en": "Sorry, I didn't catch that. Can we put this call on air? Yes or no?",
            "ta": "மன்னிக்கவும், புரியவில்லை. இந்த அழைப்பை ஒலிபரப்பலாமா? ஆம் அல்லது இல்லை?",
            "hi": "माफ़ कीजिए, समझ नहीं आया। क्या यह कॉल प्रसारित कर सकते हैं? हाँ या ना?"}
GRANTED_LINE = {"en": "Thank you! You're on air.", "ta": "நன்றி! நீங்கள் இப்போது ஒலிபரப்பில் இருக்கிறீர்கள்.",
                "hi": "धन्यवाद! आप अब ऑन एयर हैं।"}
DENIED_LINE = {"en": "No problem, this call will not be aired. Thanks for calling!",
               "ta": "பரவாயில்லை, இந்த அழைப்பு ஒலிபரப்பப்படாது. அழைத்ததற்கு நன்றி!",
               "hi": "कोई बात नहीं, यह कॉल प्रसारित नहीं होगी। कॉल करने के लिए धन्यवाद!"}

# \b does not work after Indic vowel signs (they are not \w), so native-script words use
# whitespace/punctuation boundaries instead.
def _words(latin: str, native: str) -> re.Pattern:
    return re.compile(rf"\b(?:{latin})\b|(?<![^\s,.!?।])(?:{native})(?![^\s,.!?।])", re.I)


_YES = _words(r"yes|yeah|yep|yup|sure|ok|okay|of course|go ahead|fine|agree|aama|aamaa|aam|seri|sari|"
              r"haan|han|ji haan|theek hai|thik hai",
              r"ஆம்|ஆமா|சரி|ஓகே|ஒகே|हाँ|हां|जी हाँ|ठीक है|ठीक")
_NO = _words(r"no|nope|nah|don'?t|do not|not okay|never|illa|illai|venam|vendam|nahi|nahin|mat",
             r"இல்லை|வேண்டாம்|வேணாம்|नहीं|ना|मत")


def parse_yes_no(text: str) -> bool | None:
    """True/False for a clear answer, None when unclear or both (e.g. "yes... no wait")."""
    yes, no = bool(_YES.search(text)), bool(_NO.search(text))
    return None if yes == no else yes


@dataclass
class ConsentRecord:
    subject: str
    granted: bool
    at: str
    transcript: str
    audio_ref: str | None
    language: str
    record_id: int | None = None
    attempts: list[str] = field(default_factory=list)


class ConsentFlow:
    IDLE, AWAITING, GRANTED, DENIED = "idle", "awaiting", "granted", "denied"

    def __init__(self, subject: str, *, language: str = "en", store=None, scope: str = "live_call_broadcast",
                 max_attempts: int = 2, granted_by: str = "caller (spoken)", now_fn=dt.datetime.now):
        self.subject, self.language, self.store, self.scope = subject, language, store, scope
        self.max_attempts, self.granted_by, self.now_fn = max_attempts, granted_by, now_fn
        self.state = self.IDLE
        self.attempts: list[str] = []
        self.record: ConsentRecord | None = None

    def _t(self, table: dict) -> str:
        return table.get(self.language, table["en"])

    @property
    def done(self) -> bool:
        return self.state in (self.GRANTED, self.DENIED)

    @property
    def granted(self) -> bool:
        return self.state == self.GRANTED

    def start(self) -> str:
        """Returns the prompt the agent must speak (to the caller only, never to air)."""
        self.state = self.AWAITING
        return self._t(PROMPTS)

    def on_answer(self, transcript: str, audio_ref: str | None = None) -> str:
        """Feed the caller's final transcript; returns the line the agent should say next."""
        if self.state != self.AWAITING:
            raise RuntimeError(f"consent flow is {self.state}, not awaiting an answer")
        self.attempts.append(transcript)
        answer = parse_yes_no(transcript)
        if answer is None and len(self.attempts) < self.max_attempts:
            return self._t(REPROMPT)
        if answer:
            return self._grant(transcript, audio_ref)
        self._finish(False, transcript, audio_ref)
        return self._t(DENIED_LINE)

    def _finish(self, granted: bool, transcript: str, audio_ref: str | None) -> ConsentRecord:
        self.state = self.GRANTED if granted else self.DENIED
        self.record = ConsentRecord(self.subject, granted, self.now_fn().isoformat(timespec="seconds"),
                                    transcript, audio_ref, self.language, attempts=list(self.attempts))
        return self.record

    def _grant(self, transcript: str, audio_ref: str | None) -> str:
        if self.store is not None:
            if not audio_ref:
                log.error("consent for %s has no audio recording -> not granted", self.subject)
                self._finish(False, transcript, None)
                return self._t(DENIED_LINE)
            try:
                rid = self.store.add_consent(self.subject, self.scope, document_ref=audio_ref,
                                             granted_by=self.granted_by)
            except Exception as e:
                log.error("could not store consent for %s (%s) -> not granted", self.subject, e)
                self._finish(False, transcript, audio_ref)
                return self._t(DENIED_LINE)
            self._finish(True, transcript, audio_ref).record_id = rid
        else:
            self._finish(True, transcript, audio_ref)
        log.info("consent granted by %s (audio %s)", self.subject, audio_ref)
        return self._t(GRANTED_LINE)
