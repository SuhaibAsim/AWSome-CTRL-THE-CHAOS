"""Text normalisation shared by the parsers (English, Roman Urdu, Urdu script)."""
from __future__ import annotations

import re
import unicodedata

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_CHARS = {
    "ي": "ی",  # Arabic yeh -> Urdu yeh
    "ى": "ی",  # alef maksura -> yeh
    "ك": "ک",  # Arabic kaf -> keheh
    "ه": "ہ",  # Arabic heh -> heh goal
    "ة": "ہ",  # teh marbuta -> heh goal
    "ۃ": "ہ",
    "أ": "ا",
    "إ": "ا",
    "ٱ": "ا",
    "ـ": "",        # tatweel
    "‌": " ",
    "‍": "",
    "‎": "",
    "‏": "",
    "’": "'",
    "‘": "'",
    "“": '"',
    "”": '"',
    "،": ",",       # Urdu comma
    "؛": ",",       # Urdu semicolon
    "۔": ".",       # Urdu full stop
    "؟": "?",
    "–": "-",
    "—": "-",
}
_DIACRITICS = re.compile("[ً-ٰٟۖ-ۭ]")
_DIGIT_LETTER = re.compile(r"(\d)([^\W\d_])")
_LETTER_DIGIT = re.compile(r"([^\W\d_])(\d)")
_SPACES = re.compile(r"\s+")


def normalize(text: str) -> str:
    """Lower-case, unify Urdu letter forms and digits, split '2kg' -> '2 kg'."""
    t = unicodedata.normalize("NFC", text or "")
    t = t.translate(_DIGITS)
    t = "".join(_CHARS.get(ch, ch) for ch in t)
    t = _DIACRITICS.sub("", t)
    t = t.lower()
    t = _DIGIT_LETTER.sub(r"\1 \2", t)
    t = _LETTER_DIGIT.sub(r"\1 \2", t)
    return _SPACES.sub(" ", t).strip()


def word_pattern(phrase: str) -> str:
    """Regex for a normalised phrase with flexible inner spaces and word edges."""
    words = [re.escape(w) for w in phrase.split()]
    return r"(?<![\w])" + r"\s+".join(words) + r"(?![\w])"
