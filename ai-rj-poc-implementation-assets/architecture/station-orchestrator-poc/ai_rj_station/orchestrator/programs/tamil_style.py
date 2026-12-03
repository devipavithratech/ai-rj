"""Tamil / Tanglish writing for the AI RJ (AIRJ-132).

One place for everything language-specific on the writing side:
- `prompt_block(kind, style, max_words)`: the style guide + few-shot examples added to the script prompt
  (rj_poc.build_user_prompt) for program_intro / program_link / program_outro / program_talk;
- the speaking-time budget: Tamil words are long (agglutinative), so an English word count is a poor
  length limit. The budget is given in seconds and Tamil characters (TA_CHARS_PER_SEC, measured on the
  Edge ta-IN voices);
- `check(text, style)`: script problems for the guardrail check (guardrails/checker.check_script). A problem
  makes the writer try again with the reason, then the offline template airs instead.

Styles: "tamil" = spoken Chennai-radio Tamil (பேச்சுத் தமிழ்) in Tamil script; "tanglish" = Tamil in Tamil
script mixed with English words in Latin script; "english" = nothing here applies.
"""
from __future__ import annotations

import os
import re

TAMIL_STYLES = ("tamil", "tanglish")
PROGRAM_KINDS = ("program_intro", "program_link", "program_outro", "program_talk")

# Measured on edge-tts ta-IN-PallaviNeural / ta-IN-ValluvarNeural at rate 1.0 (5 radio-style samples each, see
# docs/runbooks/tamil-voice.md): Tamil-script characters (letters + vowel signs, no spaces) per second of speech.
# Pallavi 10.09, Valluvar 9.99 (range 9.2-11.2) on 2026-12-03.
TA_CHARS_PER_SEC = float(os.environ.get("TA_CHARS_PER_SEC", "10.0"))
EN_WORDS_PER_SEC = 2.6                          # rj_poc.WORDS_PER_SEC: how max_words maps to seconds

MIN_TAMIL_RATIO = {"tamil": 0.70, "tanglish": 0.40}

_TA = re.compile(r"[஀-௿]")
_LATIN = re.compile(r"[A-Za-z]")
_WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")
_TAG = re.compile(r"\[[^\]]*\]|\{[^}]*\}")

# Romanised Tamil the writer must not produce (the Tamil voice reads Latin letters as English).
ROMANISED = {
    "vanakkam", "vanakam", "nanba", "nanbargale", "nanbargalae", "ungal", "unga", "namma", "naan", "neenga",
    "paatu", "paattu", "pattu", "ippo", "ipo", "inniku", "innaiku", "indru", "romba", "rombha", "sollunga",
    "kelunga", "kellunga", "irukku", "iruku", "irukkom", "vaanga", "vanga", "nalla", "enna", "yenna", "kadhal",
    "kaadhal", "illa", "illai", "machan", "machi", "thalaiva", "semma", "sema", "sapteengala", "pogalam",
    "polam", "aarambikkalam", "nandri", "neram", "manasu", "manasula", "paadal", "paadalgal", "adutha",
    "aduthu", "kekkalam", "kelungal", "sandhosham", "santhosham", "veetla", "amma", "appa", "thambi",
    "akka", "anna", "vaazhthukkal", "magizhchi", "iniya", "kaalai", "maalai", "iravu", "madhiyam",
}
# Tamil grammar endings that English words rarely have (heuristic for words not in the list).
_ROMAN_SUFFIX = re.compile(r"^[a-z]{3,}(?:unga|aanga|inga|ukku|kkum|ttu|ppo|rukku|ruku|langa|laam|lam|chu|nga)$")
_ENGLISH_OK = {"thanks", "lam", "chu", "song", "songs", "bye", "stay", "tuned", "mood", "vibe"}

STYLE_GUIDE = {
    "tamil": """LANGUAGE: spoken Tamil (பேச்சுத் தமிழ்) the way a friendly Chennai FM host talks. Not formal written Tamil.
- Write ONLY in Tamil script. The only Latin-script words allowed are song titles, artist names and program names
  exactly as they appear in CONTEXT (copy them character for character).
- Spoken forms, not written ones: "வர்றோம்" not "வருகிறோம்", "இருக்கு" not "இருக்கிறது", "பாட்டு" not "பாடல்" in
  casual talk, "இன்னைக்கு" not "இன்று", "சொல்லுங்க" not "சொல்லுங்கள்".
- Short sentences (5-12 words), one idea each, warm and direct ("நீங்க", "நம்ம"). Ask a small question now and then.
- Never write Tamil in English letters ("vanakkam" is wrong, "வணக்கம்" is right): the Tamil voice cannot read it.
- Write numbers and times as Tamil words ("இரவு ஒன்பது மணி"), never digits.
- Never invent facts about a song, film, artist, award or year that is not in CONTEXT.""",
    "tanglish": """LANGUAGE: Tanglish, the Tamil + English mix Chennai FM hosts use.
- Tamil words in Tamil script; English words in English (Latin) letters. Roughly half and half, natural, not forced:
  "இன்னைக்கு mood செம chill-ஆ இருக்கு".
- Never write Tamil words in English letters ("inniku", "romba", "vanakkam" are wrong): the voice reads Latin
  letters as English, so romanised Tamil sounds broken.
- Short, lively sentences. Song titles, artist and program names exactly as in CONTEXT.
- Write numbers and times as words, never digits.
- Never invent facts about a song, film, artist, award or year that is not in CONTEXT.""",
}

# Few-shot pairs per kind and style (made-up CONTEXT values: program "மாலை மெட்டுகள்", host "Nila",
# song "Nenjukkul Peidhidum" by "Harris Jayaraj").
EXAMPLES = {
    ("program_intro", "tamil"): [
        ("வணக்கம் வணக்கம்! இது மாலை மெட்டுகள், நான் உங்க Nila. இன்னைக்கு சாயங்காலம் ரொம்ப இதமா இருக்கு இல்ல? "
         "ஒரு கப் டீ எடுத்துக்கிட்டு உட்காருங்க. அடுத்த ஒரு மணி நேரம் நல்ல நல்ல பாட்டு மட்டும் தான். வாங்க, ஆரம்பிக்கலாம்!",
         "அனைவருக்கும் வணக்கம். இந்த நிகழ்ச்சிக்கு உங்களை அன்புடன் வரவேற்கிறோம். நாம் இப்போது பாடல்களைக் கேட்கப் போகிறோம்.",
         "formal written Tamil: sounds like a news reader, not a radio friend"),
        ("ஹலோ ஹலோ! மாலை மெட்டுகள் நேரம் வந்தாச்சு. வேலை முடிஞ்சு வீட்டுக்கு போயிட்டு இருக்கீங்களா? அப்போ இந்த ஒரு மணி நேரம் "
         "நம்ம கூடவே இருங்க. மனசுக்கு இதமான பாட்டுகளோட வர்றேன்!",
         "Vanakkam nanbargale! Inniku romba nalla paatu irukku.",
         "romanised Tamil: the Tamil voice reads English letters as English"),
    ],
    ("program_link", "tamil"): [
        ("இப்போ கேட்டது Nenjukkul Peidhidum, Harris Jayaraj இசையில. அந்த மெலடி அப்படியே மனசுல நிக்குது இல்ல? "
         "சரி, அடுத்து இன்னொரு அழகான பாட்டு வருது, கேளுங்க!",
         "இப்போ கேட்டது Nenjukkul Peidhidum. இந்த பாட்டு பத்து விருது வாங்கிச்சு, ரெக்கார்டிங் ஒரே நாள்ல முடிஞ்சது.",
         "invents facts (awards, recording story) that are not in CONTEXT"),
        ("என்ன ஒரு பாட்டு! Nenjukkul Peidhidum கேக்கும் போதெல்லாம் மழை பெய்யற மாதிரி ஒரு feel. நீங்க இந்த பாட்டை யாருக்கு "
         "dedicate பண்ணுவீங்க? யோசிச்சுட்டே இருங்க, அடுத்த பாட்டு ரெடி!",
         "அடுத்ததாக ஒலிக்கவிருக்கும் பாடலைக் கேட்டு மகிழுங்கள்.",
         "too formal and empty: no warmth, no back-announce"),
    ],
    ("program_outro", "tamil"): [
        ("இன்னைக்கு மாலை மெட்டுகள் இதோட முடியுது. கூடவே இருந்ததுக்கு ரொம்ப நன்றி! நாளைக்கு இதே நேரம் மறுபடியும் சந்திப்போம். "
         "அதுவரைக்கும் சந்தோஷமா இருங்க, பை பை!",
         "இத்துடன் இன்றைய நிகழ்ச்சி நிறைவடைகிறது. நன்றி, வணக்கம்.",
         "formal and flat: no thanks to the listeners, no 'see you tomorrow'"),
        ("ஒரு மணி நேரம் எப்படி போச்சுன்னே தெரியல இல்ல? உங்க மெசேஜ் எல்லாம் படிச்சேன், ரொம்ப சந்தோஷம். மாலை மெட்டுகள் "
         "மறுபடியும் நாளைக்கு. Take care!",
         "Inniku show mudinjuchu, nandri, naalaiku paakalam.",
         "romanised Tamil"),
    ],
    ("program_intro", "tanglish"): [
        ("Hello friends, வணக்கம்! இது மாலை மெட்டுகள், நான் உங்க Nila. இன்னைக்கு mood செம chill-ஆ இருக்கு, so playlist-உம் "
         "அதே மாதிரி தான். Volume-ஐ கொஞ்சம் ஏத்திக்கோங்க, first song ரெடி!",
         "Hello friends, welcome to the show. We have some great songs lined up for you today.",
         "all English: Tanglish needs Tamil in Tamil script too"),
        ("Hey hey! மாலை மெட்டுகள் is back. Office-ல இருந்து கிளம்பிட்டீங்களா? Traffic-ல மாட்டிக்கிட்டாலும் no tension, "
         "நான் இருக்கேன், நல்ல music இருக்கு!",
         "Hello friends, inniku mood semma chill-a irukku, volume yethikonga.",
         "romanised Tamil words (inniku, semma, irukku): write them in Tamil script"),
    ],
    ("program_link", "tanglish"): [
        ("Wow, Nenjukkul Peidhidum, Harris Jayaraj music-ல கேக்கும் போதே ஒரு feel வருது இல்ல? Next-ஆ இன்னொரு "
         "super track வருது, stay tuned!",
         "That was Nenjukkul Peidhidum, which won a National Award in 2009.",
         "all English, and an invented award not in CONTEXT"),
        ("இந்த song-ஐ repeat mode-ல வெச்சு கேக்கறவங்க எத்தனை பேர்? Comment பண்ணுங்க! சரி, அடுத்த song-க்கு போலாம்.",
         "Indha song-a repeat mode-la vechu kekkuravanga evlo per?",
         "romanised Tamil"),
    ],
    ("program_outro", "tanglish"): [
        ("Okay friends, இன்னைக்கு மாலை மெட்டுகள் இதோட wrap up. என் கூட இருந்ததுக்கு ரொம்ப thanks! நாளைக்கு same time, "
         "மறுபடியும் meet பண்ணலாம். அதுவரை சந்தோஷமா இருங்க, take care!",
         "That's all for today. Thank you for listening. Goodbye.",
         "all English and stiff"),
        ("Time எப்படி பறந்துச்சுன்னே தெரியல! உங்க love-க்கு thanks. நாளைக்கு மறுபடியும் இதே frequency-ல, miss பண்ணாதீங்க!",
         "Time eppadi paranduchu-nne theriyala, naalaiku meet pannalam.",
         "romanised Tamil"),
    ],
}


def is_tamil_style(style: str | None) -> bool:
    return (style or "").lower() in TAMIL_STYLES


def budget(max_words: int) -> tuple[int, int]:
    """(seconds, Tamil characters) for a max_words budget written for English speech."""
    seconds = max(3, round(max_words / EN_WORDS_PER_SEC))
    return seconds, int(seconds * TA_CHARS_PER_SEC)


def prompt_block(kind: str, style: str | None, max_words: int) -> str | None:
    """Style guide + speaking-time budget + good/bad examples for a program talk in Tamil / Tanglish; None for
    English or other kinds."""
    style = (style or "").lower()
    if style not in TAMIL_STYLES or kind not in PROGRAM_KINDS:
        return None
    seconds, chars = budget(max_words)
    parts = [STYLE_GUIDE[style],
             f"LENGTH: about {seconds} seconds of speech = about {chars} Tamil-script characters (spaces not counted). "
             f"Tamil words are long, so do not count words; stay within this length."]
    ex = EXAMPLES.get((kind, style)) or EXAMPLES.get(("program_intro" if kind == "program_talk" else kind, style)) or []
    if ex:
        parts.append("EXAMPLES (made-up CONTEXT: program மாலை மெட்டுகள், host Nila, song Nenjukkul Peidhidum by "
                     "Harris Jayaraj). Copy the style, never the words:")
        for i, (good, bad, why) in enumerate(ex, 1):
            parts.append(f"GOOD {i}: {good}\nBAD {i}: {bad}\nWHY BAD: {why}")
    return "\n".join(parts)


# ---- checks ------------------------------------------------------------------------- #

def _letters(text: str) -> tuple[int, int]:
    t = _TAG.sub(" ", text or "")
    return len(_TA.findall(t)), len(_LATIN.findall(t))


def tamil_ratio(text: str, allowed: list[str] | None = None) -> float:
    """Share of letters in the Tamil Unicode block, ignoring [tags], {variables} and the `allowed` names (song
    titles, artists, program names copied from CONTEXT)."""
    t = text or ""
    for name in sorted(allowed or [], key=len, reverse=True):
        if name:
            t = re.sub(re.escape(name), " ", t, flags=re.I)
    ta, la = _letters(t)
    return 1.0 if ta + la == 0 else ta / (ta + la)


def tamil_chars(text: str) -> int:
    return _letters(text)[0]


def romanised_words(text: str, allowed: list[str] | None = None) -> list[str]:
    """Latin-script words that look like Tamil written in English letters (list + Tamil-ending heuristic)."""
    allow = {w.lower() for name in (allowed or []) for w in _WORD.findall(name or "")}
    found = []
    for w in _WORD.findall(_TAG.sub(" ", text or "")):
        lw = w.lower()
        if lw in allow or lw in _ENGLISH_OK:
            continue
        if lw in ROMANISED or _ROMAN_SUFFIX.match(lw):
            if lw not in found:
                found.append(lw)
    return found


def check(text: str, style: str | None, *, allowed: list[str] | None = None, max_words: int | None = None,
          normalizer=None) -> list[str]:
    """Problems with a Tamil / Tanglish script (empty list = fine). `allowed`: names copied from CONTEXT;
    `normalizer`: the TTS text normaliser (digits must not survive it)."""
    style = (style or "").lower()
    if style not in TAMIL_STYLES or not (text or "").strip():
        return []
    problems = []
    ratio = tamil_ratio(text, allowed)
    need = MIN_TAMIL_RATIO[style]
    if ratio < need:
        problems.append(f"tamil: only {ratio:.0%} of the letters are Tamil script, need at least {need:.0%} "
                        f"({'write in Tamil script' if style == 'tamil' else 'mix in Tamil written in Tamil script'})")
    roman = romanised_words(text, allowed)
    if roman:
        problems.append(f"tamil: romanised Tamil {roman[:6]} - write these words in Tamil script")
    if normalizer is not None:
        spoken = normalizer(_TAG.sub(" ", text), style)
        if re.search(r"\d", spoken):
            problems.append("tamil: digits left after normalisation - write numbers as Tamil words")
    if max_words:
        _, chars = budget(max_words)
        n = tamil_chars(text)
        if n > chars * 1.3:
            problems.append(f"tamil: too long ({n} Tamil characters, about {chars} fit the slot)")
    return problems
