"""Tamil TTS text normaliser: numbers, decimals, times, dates, money, temperature, ordinals,
abbreviations, protected [tags] / {placeholders}, Tanglish safety and idempotency. Pure, no network.
Run from the repo root:  python -m pytest -q tests/test_normalize_ta.py"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))

from tts.normalize_ta import decimal_to_tamil, has_digits, normalize_ta, number_to_tamil  # noqa: E402


class NumberToTamilTests(unittest.TestCase):
    CASES = {
        0: "பூஜ்ஜியம்",
        1: "ஒன்று",
        7: "ஏழு",
        10: "பத்து",
        11: "பதினொன்று",
        12: "பன்னிரண்டு",
        15: "பதினைந்து",
        19: "பத்தொன்பது",
        20: "இருபது",
        21: "இருபத்தி ஒன்று",
        29: "இருபத்தி ஒன்பது",
        45: "நாற்பத்தி ஐந்து",
        98: "தொண்ணூற்றி எட்டு",
        99: "தொண்ணூற்றி ஒன்பது",
        100: "நூறு",
        101: "நூற்றி ஒன்று",
        110: "நூற்றி பத்து",
        200: "இருநூறு",
        350: "முந்நூற்றி ஐம்பது",
        500: "ஐநூறு",
        900: "தொள்ளாயிரம்",
        999: "தொள்ளாயிரத்து தொண்ணூற்றி ஒன்பது",
        1000: "ஆயிரம்",
        1001: "ஆயிரத்து ஒன்று",
        1500: "ஆயிரத்து ஐநூறு",
        2000: "இரண்டாயிரம்",
        2026: "இரண்டாயிரத்து இருபத்தி ஆறு",
        3000: "மூவாயிரம்",
        5000: "ஐயாயிரம்",
        10000: "பத்தாயிரம்",
        21000: "இருபத்தி ஓராயிரம்",
        50000: "ஐம்பதாயிரம்",
        100000: "ஒரு லட்சம்",
        250000: "இரண்டு லட்சத்து ஐம்பதாயிரம்",
        10000000: "ஒரு கோடி",
        15000000: "ஒரு கோடியே ஐம்பது லட்சம்",
        250000000: "இருபத்தி ஐந்து கோடி",
    }

    def test_table(self):
        for n, want in self.CASES.items():
            with self.subTest(n=n):
                self.assertEqual(number_to_tamil(n), want)

    def test_negative(self):
        self.assertEqual(number_to_tamil(-5), "மைனஸ் ஐந்து")

    def test_never_returns_digits_up_to_ten_thousand(self):
        for n in range(0, 10001):
            self.assertFalse(has_digits(number_to_tamil(n)), n)
            self.assertNotIn("  ", number_to_tamil(n))


class DecimalTests(unittest.TestCase):
    def test_fm_frequency(self):
        self.assertEqual(decimal_to_tamil("98.3"), "தொண்ணூற்றி எட்டு புள்ளி மூன்று")

    def test_fraction_digits_read_one_by_one(self):
        self.assertEqual(decimal_to_tamil("91.15"), "தொண்ணூற்றி ஒன்று புள்ளி ஒன்று ஐந்து")

    def test_leading_point(self):
        self.assertEqual(decimal_to_tamil(".5"), "பூஜ்ஜியம் புள்ளி ஐந்து")

    def test_in_text(self):
        self.assertEqual(normalize_ta("நம்ம 98.3 FM"), "நம்ம தொண்ணூற்றி எட்டு புள்ளி மூன்று எஃப்.எம்")

    def test_glued_fm(self):
        self.assertEqual(normalize_ta("98.3FM"), "தொண்ணூற்றி எட்டு புள்ளி மூன்று எஃப்.எம்")


class TimeTests(unittest.TestCase):
    def test_pm_on_the_hour(self):
        self.assertEqual(normalize_ta("9:00 PM"), "இரவு ஒன்பது மணி")

    def test_pm_without_minutes(self):
        self.assertEqual(normalize_ta("9 PM"), "இரவு ஒன்பது மணி")

    def test_half_past_am(self):
        self.assertEqual(normalize_ta("9:30 AM"), "காலை ஒன்பது முப்பது")

    def test_dot_separator_lowercase(self):
        self.assertEqual(normalize_ta("9.30 pm"), "இரவு ஒன்பது முப்பது")

    def test_noon(self):
        self.assertEqual(normalize_ta("12:15 PM"), "மதியம் பன்னிரண்டு பதினைந்து")

    def test_24_hour(self):
        self.assertEqual(normalize_ta("21:15"), "இரவு ஒன்பது பதினைந்து")

    def test_evening(self):
        self.assertEqual(normalize_ta("5pm"), "மாலை ஐந்து மணி")

    def test_afternoon_boundary(self):
        self.assertEqual(normalize_ta("3:59 PM"), "மதியம் மூன்று ஐம்பத்தி ஒன்பது")
        self.assertEqual(normalize_ta("4 PM"), "மாலை நான்கு மணி")

    def test_early_morning_is_night(self):
        self.assertEqual(normalize_ta("4:30 AM"), "இரவு நான்கு முப்பது")
        self.assertEqual(normalize_ta("5 AM"), "காலை ஐந்து மணி")

    def test_midnight(self):
        self.assertEqual(normalize_ta("12 AM"), "இரவு பன்னிரண்டு மணி")

    def test_single_digit_minutes(self):
        self.assertEqual(normalize_ta("9:05 a.m."), "காலை ஒன்பது மணி ஐந்து நிமிடம்")

    def test_time_in_tanglish_sentence(self):
        self.assertEqual(normalize_ta("Show starts at 7 PM, don't miss!", "tanglish"),
                         "Show starts at இரவு ஏழு மணி, don't miss!")

    def test_am_inside_words_untouched(self):
        self.assertEqual(normalize_ta("5 amazing songs"), "ஐந்து amazing songs")


class DateTests(unittest.TestCase):
    def test_day_month_year(self):
        self.assertEqual(normalize_ta("3 Dec 2026"), "டிசம்பர் மூன்றாம் தேதி, இரண்டாயிரத்து இருபத்தி ஆறு")

    def test_numeric_indian_order(self):
        self.assertEqual(normalize_ta("03/12/2026"), "டிசம்பர் மூன்றாம் தேதி, இரண்டாயிரத்து இருபத்தி ஆறு")

    def test_month_day(self):
        self.assertEqual(normalize_ta("December 3"), "டிசம்பர் மூன்றாம் தேதி")

    def test_month_day_comma_year(self):
        self.assertEqual(normalize_ta("January 26, 2027"),
                         "ஜனவரி இருபத்தி ஆறாம் தேதி, இரண்டாயிரத்து இருபத்தி ஏழு")

    def test_ordinal_day_of_month(self):
        self.assertEqual(normalize_ta("15th of August"), "ஆகஸ்ட் பதினைந்தாம் தேதி")

    def test_invalid_numeric_date_falls_back_to_numbers(self):
        self.assertFalse(has_digits(normalize_ta("45/13/2026")))
        self.assertNotIn("தேதி", normalize_ta("45/13/2026"))

    def test_lowercase_may_is_a_verb(self):
        self.assertEqual(normalize_ta("you may 2 times"), "you may இரண்டு times")
        self.assertEqual(normalize_ta("May 1"), "மே ஒன்றாம் தேதி")

    def test_weekdays(self):
        self.assertEqual(normalize_ta("Monday"), "திங்கள்கிழமை")
        self.assertEqual(normalize_ta("this Sunday special"), "this ஞாயிற்றுக்கிழமை special")

    def test_weekday_plural_untouched(self):
        self.assertEqual(normalize_ta("Mondays are hard"), "Mondays are hard")


class SymbolTests(unittest.TestCase):
    def test_rupee_sign(self):
        self.assertEqual(normalize_ta("₹500"), "ஐநூறு ரூபாய்")

    def test_rs_dot(self):
        self.assertEqual(normalize_ta("Rs. 500"), "ஐநூறு ரூபாய்")

    def test_rs_space(self):
        self.assertEqual(normalize_ta("Rs 500"), "ஐநூறு ரூபாய்")

    def test_rupees_with_commas_and_paise(self):
        self.assertEqual(normalize_ta("₹1,500"), "ஆயிரத்து ஐநூறு ரூபாய்")
        self.assertEqual(normalize_ta("₹99.50"), "தொண்ணூற்றி ஒன்பது ரூபாய் ஐம்பது பைசா")

    def test_celsius(self):
        self.assertEqual(normalize_ta("29°C"), "இருபத்தி ஒன்பது டிகிரி செல்சியஸ்")
        self.assertEqual(normalize_ta("29 °C"), "இருபத்தி ஒன்பது டிகிரி செல்சியஸ்")

    def test_percent(self):
        self.assertEqual(normalize_ta("50% offer"), "ஐம்பது சதவீதம் offer")

    def test_ampersand(self):
        self.assertEqual(normalize_ta("பாட்டு & பேச்சு"), "பாட்டு மற்றும் பேச்சு")

    def test_rj_fm_whole_tokens(self):
        self.assertEqual(normalize_ta("RJ Devi on FM"), "ஆர்.ஜே Devi on எஃப்.எம்")

    def test_abbreviation_lookalikes_untouched(self):
        for s in ("RJs", "FMCG", "rj", "FMs"):
            with self.subTest(s=s):
                self.assertEqual(normalize_ta(s), s)


class OrdinalTests(unittest.TestCase):
    def test_ordinals(self):
        self.assertEqual(normalize_ta("1st song"), "முதல் song")
        self.assertEqual(normalize_ta("2nd"), "இரண்டாவது")
        self.assertEqual(normalize_ta("3rd"), "மூன்றாவது")
        self.assertEqual(normalize_ta("21st"), "இருபத்தி ஒன்றாவது")
        self.assertEqual(normalize_ta("100th"), "நூறாவது")


class IntegerInTextTests(unittest.TestCase):
    def test_number_glued_to_tamil_gets_a_space(self):
        self.assertEqual(normalize_ta("10மணிக்கு"), "பத்து மணிக்கு")

    def test_comma_grouping(self):
        self.assertEqual(normalize_ta("1,00,000 listeners"), "ஒரு லட்சம் listeners")
        self.assertEqual(normalize_ta("10,000"), "பத்தாயிரம்")

    def test_phone_and_leading_zero_read_digit_by_digit(self):
        self.assertEqual(normalize_ta("044"), "பூஜ்ஜியம் நான்கு நான்கு")
        self.assertEqual(normalize_ta("9876543210"),
                         "ஒன்பது எட்டு ஏழு ஆறு ஐந்து நான்கு மூன்று இரண்டு ஒன்று பூஜ்ஜியம்")

    def test_alphanumeric_tokens_left_alone(self):
        self.assertEqual(normalize_ta("5G and MP3"), "5G and MP3")


class ProtectionTests(unittest.TestCase):
    def test_tags_untouched(self):
        s = "[excited] வணக்கம்! [pause 500ms] 9 PM [calm]"
        self.assertEqual(normalize_ta(s), "[excited] வணக்கம்! [pause 500ms] இரவு ஒன்பது மணி [calm]")

    def test_placeholders_untouched(self):
        self.assertEqual(normalize_ta("{program_name} at {time_9pm} & 9 PM"),
                         "{program_name} at {time_9pm} மற்றும் இரவு ஒன்பது மணி")

    def test_pure_tamil_passes_through(self):
        s = "வணக்கம் சென்னை! இப்போ ஒரு அருமையான மெலடி பாட்டு கேட்கலாம்."
        self.assertEqual(normalize_ta(s), s)

    def test_english_style_unchanged(self):
        s = "RJ at 9 PM on 98.3 FM"
        self.assertEqual(normalize_ta(s, "english"), s)

    def test_tanglish_same_as_tamil(self):
        s = "Hey Chennai! 98.3 FM la 9:30 PM ku 50% offer"
        self.assertEqual(normalize_ta(s, "tanglish"), normalize_ta(s, "tamil"))

    def test_empty(self):
        self.assertEqual(normalize_ta(""), "")


class HasDigitsTests(unittest.TestCase):
    def test_detects_digits(self):
        self.assertTrue(has_digits("call 5G"))
        self.assertFalse(has_digits("வணக்கம்"))

    def test_ignores_tags_and_placeholders(self):
        self.assertFalse(has_digits("[pause 500ms] வணக்கம் {slot_2}"))
        self.assertTrue(has_digits("[pause 500ms] 9 PM"))


class IdempotencyTests(unittest.TestCase):
    SAMPLES = [
        "[excited] வணக்கம் சென்னை! 98.3 FM la RJ Devi, 9:00 PM ku 'Night Melodies'!",
        "Today 3 Dec 2026, Thursday — 29°C, 70% humidity. Tickets ₹500 / Rs. 1,500.",
        "{program_name} on 03/12/2026 at 21:15 & 1st prize Rs 10,000 [pause 500ms]",
        "December 3, 7.30 pm, 2nd round, 044 2345 6789, 1,00,000 listeners",
        "வணக்கம்! [calm] இது தமிழ் மட்டும்.",
    ]

    def test_idempotent(self):
        for s in self.SAMPLES:
            with self.subTest(s=s):
                once = normalize_ta(s)
                self.assertEqual(normalize_ta(once), once)
                self.assertEqual(normalize_ta(once, "tanglish"), once)

    def test_no_digits_left_in_realistic_script(self):
        for s in self.SAMPLES:
            with self.subTest(s=s):
                self.assertFalse(has_digits(normalize_ta(s)))


if __name__ == "__main__":
    unittest.main()
