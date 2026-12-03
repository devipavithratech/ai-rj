"""Tamil text normaliser for TTS: digits, times, dates, symbols and a few abbreviations -> spoken Tamil.

The AI RJ's Tamil / Tanglish script goes to a Tamil neural voice (Edge ``ta-IN-PallaviNeural`` etc.).
Those voices read raw digits, clock times and Latin abbreviations badly ("98.3" as English, "9:00 PM"
as "nine colon zero zero"), so right before synthesis the script is rewritten into spoken Tamil words.

Pure functions, standard library only, no network.

Public API
----------
``normalize_ta(text, style="tamil")``  rewrite a script for TTS ("tamil" / "tanglish"; "english" = unchanged)
``number_to_tamil(n)``                 integer -> Tamil words
``decimal_to_tamil(s)``                "98.3" -> Tamil words (digits after the point read one by one)
``has_digits(text)``                   True if any ASCII digit survives outside [tags] / {placeholders}

Style choices (spoken Chennai-radio Tamil, written in Tamil script)
-------------------------------------------------------------------
* Tens + units use the separate combining form ending in "-த்தி" / "-ற்றி":
  21 -> "இருபத்தி ஒன்று", 98 -> "தொண்ணூற்றி எட்டு" (not the fused literary "இருபத்தொன்று").
* Hundreds: 100 "நூறு", 101 "நூற்றி ஒன்று", 200 "இருநூறு", 900 "தொள்ளாயிரம்", 950 "தொள்ளாயிரத்து ஐம்பது".
* Thousands: 1000 "ஆயிரம்", 1500 "ஆயிரத்து ஐநூறு", 2026 "இரண்டாயிரத்து இருபத்தி ஆறு",
  3000 "மூவாயிரம்", 5000 "ஐயாயிரம்", 21000 "இருபத்தி ஓராயிரம்".
* Indian grouping: 1,00,000 "ஒரு லட்சம்", 2,50,000 "இரண்டு லட்சத்து ஐம்பதாயிரம்",
  1,00,00,000 "ஒரு கோடி", remainder after crore joins with "கோடியே".
* Decimals: integer part + "புள்ளி" + each fractional digit (98.3 -> "தொண்ணூற்றி எட்டு புள்ளி மூன்று").
* Integers with a leading zero ("007") or 10+ digits (phone numbers) are read digit by digit.
* Times: day part + 12-hour hour + minutes. ":00" -> "மணி" (9:00 PM -> "இரவு ஒன்பது மணி");
  minutes 10-59 are read as a number after the hour (9:30 AM -> "காலை ஒன்பது முப்பது", not "ஒன்பதரை");
  minutes 01-09 -> "<hour> மணி <n> நிமிடம்" (9:05 AM -> "காலை ஒன்பது மணி ஐந்து நிமிடம்").
  Day parts by 24-hour clock: காலை 5:00-11:59, மதியம் 12:00-15:59, மாலை 16:00-18:59, இரவு 19:00-4:59.
* Dates are spoken month first with the "-ஆம் தேதி" day form:
  "3 Dec 2026" / "03/12/2026" (day/month/year) / "December 3, 2026"
  -> "டிசம்பர் மூன்றாம் தேதி, இரண்டாயிரத்து இருபத்தி ஆறு".
* Ordinals: 1st "முதல்", otherwise the "-ஆவது" form (2nd "இரண்டாவது", 21st "இருபத்தி ஒன்றாவது").
* Money: ₹500 / Rs. 500 / Rs 500 / INR 500 -> "ஐநூறு ரூபாய்"; ₹99.50 -> "தொண்ணூற்றி ஒன்பது ரூபாய் ஐம்பது பைசா".
* Temperature: 29°C -> "இருபத்தி ஒன்பது டிகிரி செல்சியஸ்" (°F -> "ஃபாரன்ஹீட்", bare ° -> "டிகிரி").

Never touched: ``[emotion / pause tags]``, ``{placeholders}``, existing Tamil text, and English words in
Tanglish. Abbreviations are converted only as whole uppercase tokens ("RJ" yes; "RJs", "FMCG" no).
The output contains no ASCII digits and none of the converted tokens, so the function is idempotent.
"""
from __future__ import annotations

import re

__all__ = ["normalize_ta", "number_to_tamil", "decimal_to_tamil", "has_digits"]

# --------------------------------------------------------------------------- #
# Numbers
# --------------------------------------------------------------------------- #

_U = "ு"  # Tamil vowel sign U (the final "-u" of து / று / டு / கு ...)

ZERO = "பூஜ்ஜியம்"
_UNITS = ["", "ஒன்று", "இரண்டு", "மூன்று", "நான்கு", "ஐந்து", "ஆறு", "ஏழு", "எட்டு", "ஒன்பது"]
_TEENS = ["பத்து", "பதினொன்று", "பன்னிரண்டு", "பதிமூன்று", "பதினான்கு", "பதினைந்து",
          "பதினாறு", "பதினேழு", "பதினெட்டு", "பத்தொன்பது"]
_TENS = ["", "", "இருபது", "முப்பது", "நாற்பது", "ஐம்பது", "அறுபது", "எழுபது", "எண்பது", "தொண்ணூறு"]
_TENS_COMB = ["", "", "இருபத்தி", "முப்பத்தி", "நாற்பத்தி", "ஐம்பத்தி", "அறுபத்தி", "எழுபத்தி",
              "எண்பத்தி", "தொண்ணூற்றி"]
_HUNDREDS = ["", "நூறு", "இருநூறு", "முந்நூறு", "நானூறு", "ஐநூறு", "அறுநூறு", "எழுநூறு", "எண்ணூறு",
             "தொள்ளாயிரம்"]
_HUNDREDS_COMB = ["", "நூற்றி", "இருநூற்றி", "முந்நூற்றி", "நானூற்றி", "ஐநூற்றி", "அறுநூற்றி",
                  "எழுநூற்றி", "எண்ணூற்றி", "தொள்ளாயிரத்து"]
# Last word of the thousands multiplier that has an irregular fused form with ஆயிரம்.
_THOUSAND_SPECIAL = {"ஒன்று": "ஓராயிரம்", "மூன்று": "மூவாயிரம்", "ஐந்து": "ஐயாயிரம்"}


def _fuse(word: str, tail: str) -> str:
    """Join a number word with a vowel-initial suffix written as its vowel sign + rest.

    ``tail`` starts with the vowel sign "ா" (e.g. "ாவது", "ாம்", "ாயிரம்"):
    "இரண்டு" + "ாவது" -> "இரண்டாவது"; "ஆயிரம்" + "ாவது" -> "ஆயிரமாவது"; "கோடி" + "ாவது" -> "கோடியாவது".
    """
    if word.endswith(_U):
        return word[:-1] + tail
    if word.endswith("்"):  # virama (ம் -> ம + ா)
        return word[:-1] + tail
    return word + "ய" + tail


def _under_100(n: int) -> str:
    if n < 10:
        return _UNITS[n]
    if n < 20:
        return _TEENS[n - 10]
    t, u = divmod(n, 10)
    return _TENS[t] if u == 0 else f"{_TENS_COMB[t]} {_UNITS[u]}"


def _under_1000(n: int) -> str:
    h, r = divmod(n, 100)
    if h == 0:
        return _under_100(r)
    return _HUNDREDS[h] if r == 0 else f"{_HUNDREDS_COMB[h]} {_under_100(r)}"


def _thousands(t: int) -> str:
    """1..99 thousand as one fused phrase: 1 ஆயிரம், 2 இரண்டாயிரம், 21 இருபத்தி ஓராயிரம்."""
    if t == 1:
        return "ஆயிரம்"
    words = _under_100(t).split(" ")
    last = words[-1]
    words[-1] = _THOUSAND_SPECIAL.get(last) or _fuse(last, "ாயிரம்")
    return " ".join(words)


def _join(head: str, joiner_from: str, joiner_to: str, rest: int, rest_fn) -> str:
    if rest == 0:
        return head
    assert head.endswith(joiner_from)
    return f"{head[: -len(joiner_from)]}{joiner_to} {rest_fn(rest)}"


def _under_lakh(n: int) -> str:
    t, r = divmod(n, 1000)
    if t == 0:
        return _under_1000(r)
    return _join(_thousands(t), "ம்", "த்து", r, _under_1000)


def number_to_tamil(n: int) -> str:
    """Spell an integer in spoken Tamil (see module docstring for the style).

    >>> number_to_tamil(21)
    'இருபத்தி ஒன்று'
    >>> number_to_tamil(2026)
    'இரண்டாயிரத்து இருபத்தி ஆறு'
    """
    n = int(n)
    if n < 0:
        return "மைனஸ் " + number_to_tamil(-n)
    if n == 0:
        return ZERO
    crore, rest = divmod(n, 10_000_000)
    lakh, rest = divmod(rest, 100_000)
    parts: list[str] = []
    if crore:
        head = "ஒரு கோடி" if crore == 1 else f"{number_to_tamil(crore)} கோடி"
        if lakh or rest:
            head += "யே"
        parts.append(head)
    if lakh:
        head = "ஒரு லட்சம்" if lakh == 1 else f"{_under_100(lakh)} லட்சம்"
        if rest:
            head = head[:-2] + "த்து"
        parts.append(head)
    if rest:
        parts.append(_under_lakh(rest))
    return " ".join(parts)


def _digits(s: str) -> str:
    """Read a digit string one digit at a time: "07" -> "பூஜ்ஜியம் ஏழு"."""
    return " ".join(ZERO if d == "0" else _UNITS[int(d)] for d in s)


def _int_words(s: str) -> str:
    """Integer token -> words; leading-zero or 10+ digit tokens are read digit by digit."""
    s = s.replace(",", "")
    if (len(s) > 1 and s[0] == "0") or len(s) >= 10:
        return _digits(s)
    return number_to_tamil(int(s))


def decimal_to_tamil(s: str) -> str:
    """Spell a decimal string: integer part as a number, "புள்ளி", then each fractional digit.

    >>> decimal_to_tamil("98.3")
    'தொண்ணூற்றி எட்டு புள்ளி மூன்று'
    """
    s = s.strip().replace(",", "")
    neg = s.startswith("-")
    if neg:
        s = s[1:]
    whole, _, frac = s.partition(".")
    out = number_to_tamil(int(whole)) if whole else ZERO
    if frac:
        out += " புள்ளி " + _digits(frac)
    return ("மைனஸ் " + out) if neg else out


def _ordinal(n: int) -> str:
    """1 -> முதல், else the "-ஆவது" form: 2 இரண்டாவது, 21 இருபத்தி ஒன்றாவது."""
    return "முதல்" if n == 1 else _fuse(number_to_tamil(n), "ாவது")


def _day(n: int) -> str:
    """Date day form: 3 -> மூன்றாம் தேதி."""
    return _fuse(number_to_tamil(n), "ாம்") + " தேதி"


# --------------------------------------------------------------------------- #
# Vocabulary
# --------------------------------------------------------------------------- #

_MONTHS_TA = ["ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்",
              "செப்டம்பர்", "அக்டோபர்", "நவம்பர்", "டிசம்பர்"]
_MONTH_KEYS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
    "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9,
    "sept": 9, "sep": 9, "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}
_WEEKDAYS = {
    "monday": "திங்கள்கிழமை", "tuesday": "செவ்வாய்க்கிழமை", "wednesday": "புதன்கிழமை",
    "thursday": "வியாழக்கிழமை", "friday": "வெள்ளிக்கிழமை", "saturday": "சனிக்கிழமை",
    "sunday": "ஞாயிற்றுக்கிழமை",
}
_ABBREVIATIONS = {"RJ": "ஆர்.ஜே", "FM": "எஃப்.எம்"}

# --------------------------------------------------------------------------- #
# Patterns (applied only to text outside [tags] and {placeholders})
# --------------------------------------------------------------------------- #

_PROTECTED = re.compile(r"(\[[^\[\]]*\]|\{[^{}]*\})")
_NB = r"(?<![A-Za-z0-9])"   # not glued to an ASCII letter/digit on the left
_NA = r"(?![A-Za-z0-9])"    # ... or on the right
_MONTH_RE = "|".join(sorted(_MONTH_KEYS, key=len, reverse=True))
_ORD_SUFFIX = r"(?:st|nd|rd|th)"
_NUM = r"\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?"   # Indian/Western commas, decimal

_DATE_NUMERIC = re.compile(r"(?<![\d/.-])(\d{1,2})([/-])(\d{1,2})\2(\d{4}|\d{2})(?![\d/.-])")
_DATE_DMY = re.compile(
    rf"{_NB}(\d{{1,2}}){_ORD_SUFFIX}?\s+(?:of\s+)?({_MONTH_RE})\.?(?:,?\s+(\d{{4}}))?{_NA}", re.I)
_DATE_MDY = re.compile(
    rf"{_NB}({_MONTH_RE})\.?\s+(\d{{1,2}}){_ORD_SUFFIX}?(?:,?\s+(\d{{4}}))?{_NA}", re.I)
_DATE_MY = re.compile(rf"{_NB}({_MONTH_RE})\.?,?\s+(\d{{4}}){_NA}", re.I)

_AMPM = r"(?P<ap>[AaPp])(?:\.\s?[Mm]\.|[Mm])(?![A-Za-z])"
_TIME_HM_AP = re.compile(rf"(?<![\d.:])(?P<h>\d{{1,2}})[:.](?P<m>\d{{2}})\s*{_AMPM}")
_TIME_H_AP = re.compile(rf"(?<![\d.:])(?P<h>\d{{1,2}})\s*{_AMPM}")
_TIME_24 = re.compile(r"(?<![\d.:])(?P<h>[01]?\d|2[0-3]):(?P<m>[0-5]\d)(?![\d:])")

_CURRENCY = re.compile(rf"(?:₹|(?<![A-Za-z])(?:Rs|INR)\.?)\s*({_NUM}){_NA}")
_TEMPERATURE = re.compile(rf"(-?)({_NUM})\s*°\s*([CF](?![A-Za-z]))?")
_PERCENT = re.compile(rf"(?<![\d.]){_NB}({_NUM})\s*%")
_ORDINAL = re.compile(rf"(?<![\d.,]){_NB}(\d+)({_ORD_SUFFIX}){_NA}", re.I)
_GLUED_FM = re.compile(r"(\d)(FM)(?![A-Za-z])")
_NUMBER = re.compile(rf"(?<![\d.,]){_NB}({_NUM}){_NA}")
_ABBR = re.compile(rf"{_NB}({'|'.join(_ABBREVIATIONS)}){_NA}")
_WEEKDAY = re.compile(rf"(?<![A-Za-z])({'|'.join(_WEEKDAYS)})(?![A-Za-z])", re.I)
_AMP = re.compile(r"\s*&\s*")
_LONE_PERCENT = re.compile(r"\s*%")


def _is_tamil(ch: str) -> bool:
    return "஀" <= ch <= "௿"


def _pad(m: re.Match, words: str) -> str:
    """Add a space where the replacement would otherwise fuse with adjacent Tamil letters."""
    s, a, b = m.string, m.start(), m.end()
    if a > 0 and _is_tamil(s[a - 1]):
        words = " " + words
    if b < len(s) and _is_tamil(s[b]):
        words += " "
    return words


def _num_words(tok: str) -> str:
    return decimal_to_tamil(tok) if "." in tok else _int_words(tok)


def _year(y: str) -> str:
    return number_to_tamil(int(y) + 2000 if len(y) == 2 else int(y))


def _date_words(day: int, month: int, year: str | None) -> str:
    out = f"{_MONTHS_TA[month - 1]} {_day(day)}"
    return f"{out}, {_year(year)}" if year else out


def _sub_date_numeric(m: re.Match) -> str:
    d, mo, y = int(m.group(1)), int(m.group(3)), m.group(4)
    if not (1 <= d <= 31 and 1 <= mo <= 12):
        return m.group(0)
    return _pad(m, _date_words(d, mo, y))


def _month_ok(word: str) -> int | None:
    # Lower-case "may" is the English verb ("you may 5 times..."): only "May"/"MAY" is the month.
    if word == "may":
        return None
    return _MONTH_KEYS[word.lower()]


def _sub_date_dmy(m: re.Match) -> str:
    mo = _month_ok(m.group(2))
    d = int(m.group(1))
    if mo is None or not 1 <= d <= 31:
        return m.group(0)
    return _pad(m, _date_words(d, mo, m.group(3)))


def _sub_date_mdy(m: re.Match) -> str:
    mo = _month_ok(m.group(1))
    d = int(m.group(2))
    if mo is None or not 1 <= d <= 31:
        return m.group(0)
    return _pad(m, _date_words(d, mo, m.group(3)))


def _sub_date_my(m: re.Match) -> str:
    mo = _month_ok(m.group(1))
    if mo is None:
        return m.group(0)
    return _pad(m, f"{_MONTHS_TA[mo - 1]} {_year(m.group(2))}")


def _day_part(h24: int) -> str:
    if 5 <= h24 < 12:
        return "காலை"
    if 12 <= h24 < 16:
        return "மதியம்"
    if 16 <= h24 < 19:
        return "மாலை"
    return "இரவு"


def _time_words(h24: int, minute: int) -> str:
    h12 = h24 % 12 or 12
    hour = number_to_tamil(h12)
    if minute == 0:
        tail = f"{hour} மணி"
    elif minute < 10:
        tail = f"{hour} மணி {number_to_tamil(minute)} நிமிடம்"
    else:
        tail = f"{hour} {number_to_tamil(minute)}"
    return f"{_day_part(h24)} {tail}"


def _to_24(h: int, ap: str) -> int:
    pm = ap.lower() == "p"
    return (h % 12) + (12 if pm else 0)


def _sub_time_ap(m: re.Match) -> str:
    h = int(m.group("h"))
    minute = int(m.groupdict().get("m") or 0)
    if not (1 <= h <= 12 and 0 <= minute <= 59):
        return m.group(0)
    return _pad(m, _time_words(_to_24(h, m.group("ap")), minute))


def _sub_time_24(m: re.Match) -> str:
    return _pad(m, _time_words(int(m.group("h")), int(m.group("m"))))


def _sub_currency(m: re.Match) -> str:
    tok = m.group(1).replace(",", "")
    whole, _, frac = tok.partition(".")
    if frac and len(frac) == 2:
        out = f"{number_to_tamil(int(whole))} ரூபாய்"
        if int(frac):
            out += f" {number_to_tamil(int(frac))} பைசா"
    else:
        out = f"{_num_words(tok)} ரூபாய்"
    return _pad(m, out)


def _sub_temperature(m: re.Match) -> str:
    words = _num_words(m.group(2))
    if m.group(1):
        words = "மைனஸ் " + words
    unit = {"C": " செல்சியஸ்", "F": " ஃபாரன்ஹீட்"}.get(m.group(3) or "", "")
    return _pad(m, f"{words} டிகிரி{unit}")


def _sub_percent(m: re.Match) -> str:
    return _pad(m, f"{_num_words(m.group(1))} சதவீதம்")


def _sub_ordinal(m: re.Match) -> str:
    return _pad(m, _ordinal(int(m.group(1))))


def _sub_number(m: re.Match) -> str:
    return _pad(m, _num_words(m.group(1)))


def _normalize_segment(seg: str) -> str:
    seg = _DATE_NUMERIC.sub(_sub_date_numeric, seg)
    seg = _DATE_DMY.sub(_sub_date_dmy, seg)
    seg = _DATE_MDY.sub(_sub_date_mdy, seg)
    seg = _DATE_MY.sub(_sub_date_my, seg)
    seg = _TIME_HM_AP.sub(_sub_time_ap, seg)
    seg = _TIME_H_AP.sub(_sub_time_ap, seg)
    seg = _TIME_24.sub(_sub_time_24, seg)
    seg = _CURRENCY.sub(_sub_currency, seg)
    seg = _TEMPERATURE.sub(_sub_temperature, seg)
    seg = _PERCENT.sub(_sub_percent, seg)
    seg = _LONE_PERCENT.sub(" சதவீதம்", seg)
    seg = _ORDINAL.sub(_sub_ordinal, seg)
    seg = _GLUED_FM.sub(r"\1 \2", seg)
    seg = _NUMBER.sub(_sub_number, seg)
    seg = _ABBR.sub(lambda m: _pad(m, _ABBREVIATIONS[m.group(1)]), seg)
    seg = _WEEKDAY.sub(lambda m: _pad(m, _WEEKDAYS[m.group(1).lower()]), seg)
    seg = _AMP.sub(" மற்றும் ", seg)
    return seg


def normalize_ta(text: str, style: str = "tamil") -> str:
    """Rewrite a Tamil / Tanglish RJ script so a Tamil TTS voice reads numbers and symbols naturally.

    ``style`` is "tamil" or "tanglish" (identical conversions); "english" returns ``text`` unchanged.
    Square-bracket tags (``[excited]``, ``[pause 500ms]``) and ``{placeholders}`` are copied verbatim.
    Idempotent: ``normalize_ta(normalize_ta(x)) == normalize_ta(x)``.

    >>> normalize_ta("[excited] 98.3 FM, 9:00 PM!")
    '[excited] தொண்ணூற்றி எட்டு புள்ளி மூன்று எஃப்.எம், இரவு ஒன்பது மணி!'
    """
    if not text or (style or "").strip().lower() == "english":
        return text
    parts = _PROTECTED.split(text)
    # re.split with one capture group: even indices are free text, odd indices are protected spans.
    return "".join(p if i % 2 else _normalize_segment(p) for i, p in enumerate(parts))


def has_digits(text: str) -> bool:
    """True if any ASCII digit 0-9 remains outside [tags] and {placeholders} (QA check after normalising)."""
    return any(re.search(r"[0-9]", p) for p in _PROTECTED.split(text or "")[::2])
