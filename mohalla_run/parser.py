"""Deterministic order parser for the demo catalog.

Understands English, Roman Urdu and Urdu script for the seeded catalog. It only
extracts what the customer *said* - items, quantities, area, requested slot,
payment preference and delivery preference. Prices, stock and totals are never
taken from the message; they are computed from catalog data in orders.py.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

from .reference import CatalogItem, Reference
from .textnorm import normalize, word_pattern


def _alt(words: Iterable[str]) -> str:
    """Non-capturing alternation of normalised phrases, longest first."""
    norm = sorted({normalize(w) for w in words if normalize(w)}, key=len, reverse=True)
    return "(?:" + "|".join(r"\s+".join(re.escape(p) for p in w.split()) for w in norm) + ")"


def _wb(inner: str) -> str:
    return r"(?<![\w])" + inner + r"(?![\w])"


# --------------------------------------------------------------------------- numbers
_NUM_WORDS_RAW: Dict[str, float] = {
    "aadha": 0.5, "adha": 0.5, "aadhi": 0.5, "adhi": 0.5, "aadhe": 0.5, "half": 0.5,
    "آدھا": 0.5, "آدھی": 0.5, "ادھا": 0.5, "ادھی": 0.5,
    "dedh": 1.5, "derh": 1.5, "dairh": 1.5, "ڈیڑھ": 1.5,
    "dhai": 2.5, "dhaai": 2.5, "arhai": 2.5, "adhai": 2.5, "ڈھائی": 2.5,
    "ek": 1, "aik": 1, "one": 1, "ایک": 1,
    "do": 2, "two": 2, "دو": 2,
    "teen": 3, "three": 3, "تین": 3,
    "char": 4, "chaar": 4, "four": 4, "چار": 4,
    "panch": 5, "paanch": 5, "five": 5, "پانچ": 5,
    "chay": 6, "chhe": 6, "che": 6, "chhay": 6, "chhey": 6, "six": 6, "چھ": 6, "چھے": 6,
    "saat": 7, "seven": 7, "سات": 7,
    "aath": 8, "eight": 8, "آٹھ": 8,
    "nau": 9, "nine": 9, "نو": 9,
    "das": 10, "ten": 10, "دس": 10,
    "gyarah": 11, "gyara": 11, "eleven": 11, "گیارہ": 11,
    "barah": 12, "baara": 12, "twelve": 12, "بارہ": 12,
}
NUM_WORDS: Dict[str, float] = {normalize(k): float(v) for k, v in _NUM_WORDS_RAW.items()}
HOUR_WORDS: Dict[str, int] = {k: int(v) for k, v in NUM_WORDS.items() if float(v).is_integer() and 1 <= v <= 12}

# --------------------------------------------------------------------------- units
# alias -> (family, factor to the family's base unit, is_piece)
_UNIT_GROUPS = [
    ("mass", 1.0, False, ["kg", "kgs", "kilo", "kilos", "killo", "kilogram", "kilograms", "کلو", "کلوگرام", "کیلو"]),
    ("mass", 0.001, False, ["g", "gm", "gms", "gram", "grams", "gr", "گرام"]),
    ("mass", 0.25, False, ["pao", "paao", "paav", "pau", "پاؤ", "پاو"]),
    ("volume", 1.0, False, ["litre", "litres", "liter", "liters", "ltr", "ltrs", "l", "لیٹر", "لٹر"]),
    ("volume", 0.001, False, ["ml"]),
    ("dozen", 1.0, False, ["dozen", "dozens", "darjan", "darjen", "darzan", "dz", "درجن"]),
    ("count", 1.0, False, ["pack", "packs", "packet", "packets", "pkt", "pkts", "pouch", "box", "پیکٹ", "پیکٹس", "ڈبہ"]),
    ("count", 1.0, True, ["piece", "pieces", "pc", "pcs", "adad", "dane", "dana", "bottle", "bottles", "عدد", "دانے", "پیس", "بوتل"]),
]
UNIT_ALIASES: Dict[str, Tuple[str, float, bool]] = {}
for _fam, _factor, _piece, _words in _UNIT_GROUPS:
    for _w in _words:
        UNIT_ALIASES[normalize(_w)] = (_fam, _factor, _piece)
_UNIT_ONLY = ["kilo", "kg", "litre", "liter", "ltr", "darjan", "dozen", "packet", "pao", "paao",
              "کلو", "لیٹر", "درجن", "پیکٹ", "پاؤ"]
UNIT_LABEL = {"kg": "kg", "litre": "litre", "dozen": "dozen", "pack": "pack", "piece": "piece"}

_NUM_RE = r"(?:\d+(?:\.\d+)?(?:/\d+)?|" + _alt(NUM_WORDS) + ")"
_UNIT_RE = _alt(UNIT_ALIASES)
RE_QTY = re.compile(r"(?<![\w./:])(?P<num>" + _NUM_RE + r")(?:\s*(?P<unit>" + _UNIT_RE + r"))?(?![\w])")
RE_UNIT_ONLY = re.compile(_wb("(?P<unit>" + _alt(_UNIT_ONLY) + ")"))

# --------------------------------------------------------------------------- payment
_DEFER_DAY = ["kal", "tomorrow", "tmrw", "parson", "کل", "پرسوں"]
_MONEY = ["pay", "payment", "paise", "pese", "paisay", "pesay", "paisa", "pesa", "rupay", "rupees",
          "raqam", "bill", "ada", "پیسے", "پے", "ادا", "رقم", "بل"]
_GIVE_FUT = ["de dunga", "de doonga", "de dun ga", "de doon ga", "de dungi", "de doongi", "dedunga",
             "dedoonga", "dunga", "doonga", "dun ga", "doon ga", "de dun gi", "de doon gi",
             "دے دوں گا", "دے دونگا", "دوں گا", "دونگا", "دے دوں گی"]
RE_PAY_DEFER = re.compile(
    _wb(_alt(_DEFER_DAY) + r"\s+(?:tak\s+)?(?:" + _alt(_MONEY) + "|" + _alt(_GIVE_FUT) + ")")
    + r"[^,.;|!?\n]*"
)
RE_PAY_EN_DEFER = re.compile(_wb(
    r"(?:(?:i'?ll|ill|i\s+will|will)\s+)?pay\s+(?:you\s+)?(?:tomorrow|later|next\s+week|at\s+month\s+end)"
))
RE_PAY_LATER = re.compile(_wb(
    "(?:" + _alt(_MONEY) + r"\s+(?:baad|bad)\s+(?:mein|me|main|mai)"
    + r"|(?:baad|bad)\s+(?:mein|me|main|mai)\s+" + _alt(_MONEY + _GIVE_FUT + ["de dena", "de dein"]) + ")"
))
RE_PAY_UDHAAR = re.compile(_wb(_alt([
    "udhaar", "udhar", "udhhar", "udaar", "credit", "on credit", "pay later", "khata", "khaata", "khate",
    "khaate", "khatay", "khaatay", "khaatey", "ادھار", "کھاتہ", "کھاتے", "کریڈٹ",
    "likh do", "likh lo", "likh dein", "likh den", "likh lein", "likh len", "likh dena", "likh lena",
    "لکھ دیں", "لکھ دو", "لکھ لیں", "لکھ لو",
])))
RE_PAY_DIGITAL = re.compile(_wb(_alt([
    "jazzcash", "jazz cash", "easypaisa", "easy paisa", "easy paise", "easypesa", "raast", "bank transfer",
    "online payment", "online transfer", "sadapay", "sada pay", "nayapay", "naya pay", "جاز کیش",
    "ایزی پیسہ", "ایزی پیسا",
])))
RE_PAY_CASH = re.compile(_wb(_alt([
    "cash on delivery", "cod", "c.o.d", "cash", "naqd", "naqad", "nakad", "nakd", "naqdi", "nakdi", "نقد", "کیش",
])))
PAYMENT_PATTERNS = [
    ("udhaar", RE_PAY_DEFER), ("udhaar", RE_PAY_EN_DEFER), ("udhaar", RE_PAY_LATER), ("udhaar", RE_PAY_UDHAAR),
    ("digital", RE_PAY_DIGITAL), ("cash", RE_PAY_CASH),
]

# --------------------------------------------------------------------------- area / house
_NUMBER_WORDS = ["no", "no.", "number", "nmbr", "num", "#", "نمبر"]
RE_GALI = re.compile(
    r"(?<![\w])" + _alt(["gali", "galli", "gully", "street", "st", "st.", "lane", "گلی"])
    + r"\s*(?:" + _alt(_NUMBER_WORDS) + r"\s*)?(?P<n>\d{1,3})(?![\w])"
)
RE_GALI_REV = re.compile(
    r"(?<![\w])(?P<n>\d{1,3})\s*" + _alt(["number", "no", "no.", "نمبر"]) + r"\s*"
    + _alt(["gali", "galli", "street", "گلی"]) + r"(?![\w])"
)
RE_HOUSE = re.compile(
    r"(?<![\w])" + _alt(["house", "house no", "h no", "h.no", "h #", "h#", "ghar", "makan", "makaan", "flat",
                         "مکان", "گھر"])
    + r"\s*(?:" + _alt(_NUMBER_WORDS) + r"\s*)?(?P<n>\d{1,4}[a-z]?)(?![\w])"
)

# --------------------------------------------------------------------------- time
_TIME_MARK = _alt(["baje", "bje", "bajay", "bajey", "bajy", "bajai", "baj", "o'clock", "oclock", "o clock", "بجے"])
_AMPM = r"(?:a\.?\s?m\.?|p\.?\s?m\.?)"
_MOD = _alt(["sawa", "saade", "sade", "sadhe", "sarhe", "saarhe", "saaray", "pone", "paune", "سوا", "ساڑھے", "پونے"])
_HOURW = _alt(HOUR_WORDS)
RE_T_COLON = re.compile(
    r"(?<![\w.:/])(?P<h>\d{1,2}):(?P<m>[0-5]\d)(?:\s*(?P<ap>" + _AMPM + r"))?(?:\s*" + _TIME_MARK + r")?(?![\w])"
)
RE_T_DOT = re.compile(
    r"(?<![\w.:/])(?P<h>\d{1,2})\.(?P<m>[0-5]\d)\s*(?:(?P<ap>" + _AMPM + r")|" + _TIME_MARK + r")(?![\w])"
)
RE_T_MARK = re.compile(
    r"(?<![\w])(?:(?P<mod>" + _MOD + r")\s+)?(?P<h>\d{1,2}|" + _HOURW + r")\s*(?:(?P<ap>" + _AMPM + r")|"
    + _TIME_MARK + r")(?![\w])"
)
RE_T_AT = re.compile(r"(?<![\w])(?:at|by|around|before)\s+(?P<h>\d{1,2})(?![\w:./])")
_PERIODS = {
    "morning": ["subah", "subha", "subh", "sobah", "morning", "صبح"],
    "afternoon": ["dopahar", "dopehar", "dupehar", "dopaher", "dupahar", "afternoon", "دوپہر"],
    "evening": ["shaam", "sham", "evening", "شام"],
    "night": ["raat", "rat", "night", "tonight", "رات"],
}
RE_PERIOD = {k: re.compile(_wb(_alt(v))) for k, v in _PERIODS.items()}
RE_NOON = re.compile(_wb(_alt(["noon", "midday"])))
_DAYS = {0: ["aaj", "aj", "today", "tonight", "آج"], 1: ["kal", "tomorrow", "tmrw", "tmr", "کل"],
         2: ["parson", "parsoon", "پرسوں"]}
RE_DAY = {k: re.compile(_wb(_alt(v))) for k, v in _DAYS.items()}
RE_ASAP = re.compile(_wb(_alt(["abhi", "now", "asap", "foran", "fauran", "jaldi", "turant", "right now",
                                "ابھی", "فوراً", "فورا", "جلدی"])))
_MOD_MINUTES = {normalize(w): m for ws, m in [(["sawa", "سوا"], 15),
                                               (["saade", "sade", "sadhe", "sarhe", "saarhe", "saaray", "ساڑھے"], 30),
                                               (["pone", "paune", "پونے"], -15)] for w in ws}

# --------------------------------------------------------------------------- delivery mode / replies
RE_SHARED = re.compile(_wb(_alt([
    "shared", "share", "sharing", "mil ke", "mil kar", "milke", "milkar", "ikatthi", "ikathi", "ikhatti", "ikathe",
    "group delivery", "pool", "shared run", "shared slot", "مل کے", "مل کر", "اکٹھی", "اکٹھے", "شیئر",
])))
RE_PRIVATE = re.compile(_wb(_alt([
    "private", "alag se", "alag", "separate", "separately", "akeli", "akela", "single", "express", "individual",
    "الگ", "پرائیویٹ",
])))
RE_CHOICE = re.compile(r"^(?:option\s*)?(?P<c>1|2|ek|do|one|two)\s*[.)!]*\s*$")
RE_AFFIRM = re.compile(
    r"^(?:" + _alt(["ok", "okay", "okk", "theek", "thik", "theek hai", "thik hai", "ji", "jee", "haan", "han",
                     "yes", "yup", "sure", "done", "confirm", "confirmed", "shukriya", "thanks", "thank you",
                     "جی", "ہاں", "ٹھیک ہے", "ٹھیک", "شکریہ"])
    + r")(?:\s+" + _alt(["hai", "he", "ji", "jee", "bhai", "sir"]) + r")*\s*[.!]*$"
)

_STOPWORDS = {normalize(w) for w in """
aur and or bhi ki ka ke ko mein me main se wala wali wale please plz pls bhej bhejo bhejna bhejdo dein de do dena
dedo chahiye chahye chaiye chahie mujhe mujhay hamein humain bhai bhaijan jee ji sahab sir assalam assalamualaikum
salam aoa o alaikum alikum the a an to at for my our of send deliver delivery order kindly thanks thank you
shukriya hai hain tha kar karo karna karein kardo also sath saath extra more add jaldi abhi ok okay
اور بھی کی کا کے کو میں سے بھیج بھیجیں دیں چاہیے مجھے بھائی السلام علیکم شکریہ ہے ہیں
""".split()}


# --------------------------------------------------------------------------- results
@dataclass
class ParsedLine:
    sku: Optional[str]
    raw: str
    quantity: Optional[float] = None      # in the SKU's catalog unit
    unit: Optional[str] = None            # the SKU's catalog unit
    issue: Optional[str] = None           # missing_quantity | ambiguous | unknown_item | unit_mismatch | bad_quantity
    candidates: List[str] = field(default_factory=list)
    said_quantity: Optional[float] = None
    said_unit: Optional[str] = None


@dataclass
class ParseResult:
    lines: List[ParsedLine] = field(default_factory=list)
    bare_quantities: List[Tuple[float, Optional[str]]] = field(default_factory=list)
    area: Optional[str] = None
    house: Optional[str] = None
    day_offset: Optional[int] = None
    hour: Optional[int] = None
    minute: int = 0
    time_note: Optional[str] = None
    asap: bool = False
    payment: Optional[str] = None
    payment_conflict: List[str] = field(default_factory=list)
    delivery_mode: Optional[str] = None
    choice_number: Optional[int] = None
    affirmation: bool = False
    parser: str = "deterministic"
    normalized_text: str = ""
    notes: List[str] = field(default_factory=list)

    def has_order_content(self) -> bool:
        return bool(self.lines)

    def has_any_field(self) -> bool:
        return bool(self.lines or self.bare_quantities or self.area or self.hour is not None or self.asap
                    or self.day_offset is not None or self.payment or self.payment_conflict
                    or self.delivery_mode or self.choice_number or self.house)

    def to_dict(self) -> dict:
        return asdict(self)


def parse_number(token: str) -> Optional[float]:
    token = token.strip()
    if token in NUM_WORDS:
        return NUM_WORDS[token]
    try:
        if "/" in token:
            a, b = token.split("/", 1)
            return float(a) / float(b) if float(b) else None
        return float(token)
    except ValueError:
        return None


def convert_quantity(value: Optional[float], said_unit: Optional[str], item: CatalogItem
                     ) -> Tuple[Optional[float], Optional[str]]:
    """Convert what the customer said into the SKU's catalog unit."""
    if value is None:
        return None, "missing_quantity"
    if value <= 0:
        return None, "bad_quantity"
    if said_unit is None:
        if item.bare_number_unit == "piece" and item.piece_per_unit:
            return value / item.piece_per_unit, None
        return value, None
    fam, factor, is_piece = UNIT_ALIASES.get(said_unit, (None, 1.0, False))
    if fam is None:
        return None, "unit_mismatch"
    target = item.unit_family
    if fam == target:
        return value * factor, None
    if target == "dozen" and is_piece and item.piece_per_unit:
        return value / item.piece_per_unit, None
    return None, "unit_mismatch"


def _mask(text: str, spans: List[Tuple[int, int]]) -> str:
    for start, end in sorted(spans, reverse=True):
        text = text[:start] + " | " + text[end:]
    return text


class DeterministicParser:
    name = "deterministic"

    def __init__(self, ref: Reference):
        self.ref = ref
        entries = []
        for sku, item in ref.catalog.items():
            for alias in {item.name_roman, *item.aliases}:
                a = normalize(alias)
                if a:
                    entries.append((a, "sku", sku))
        for term, cands in ref.ambiguous_terms.items():
            a = normalize(term)
            if a:
                entries.append((a, "ambiguous", tuple(cands)))
        entries.sort(key=lambda e: len(e[0]), reverse=True)
        self._items = [(re.compile(word_pattern(a)), kind, payload) for a, kind, payload in entries]

        self._landmarks = []
        for zone in ref.zones.values():
            for canonical, aliases in zone.landmarks:
                for alias in {canonical, *aliases}:
                    a = normalize(alias)
                    if a:
                        self._landmarks.append((a, canonical))
        self._landmarks.sort(key=lambda e: len(e[0]), reverse=True)
        self._landmark_res = [(re.compile(word_pattern(a)), canonical) for a, canonical in self._landmarks]

    # ------------------------------------------------------------------ public
    def parse(self, text: str) -> ParseResult:
        t = normalize(text)
        res = ParseResult(normalized_text=t)
        stripped = t.strip(" .!|")
        m = RE_CHOICE.match(stripped)
        if m:
            res.choice_number = 1 if m.group("c") in ("1", "ek", "one") else 2
            return res
        if RE_AFFIRM.match(stripped):
            res.affirmation = True
            return res

        t = self._extract_payment(t, res)
        t = self._extract_area(t, res)
        t = self._extract_house(t, res)
        t = self._extract_time(t, res)
        t = self._extract_mode(t, res)
        self._extract_items(t, res)
        return res

    def canonical_area(self, text: Optional[str]) -> Optional[str]:
        if not text:
            return None
        probe = ParseResult()
        self._extract_area(normalize(text), probe)
        return probe.area

    # ------------------------------------------------------------------ steps
    def _extract_payment(self, t: str, res: ParseResult) -> str:
        found: List[str] = []
        for kind, pattern in PAYMENT_PATTERNS:
            spans = [(m.start(), m.end()) for m in pattern.finditer(t)]
            if spans:
                found.append(kind)
                t = _mask(t, spans)
        kinds = list(dict.fromkeys(found))
        if len(kinds) == 1:
            res.payment = kinds[0]
        elif len(kinds) > 1:
            res.payment_conflict = kinds
        return t

    def _extract_area(self, t: str, res: ParseResult) -> str:
        for pattern in (RE_GALI, RE_GALI_REV):
            m = pattern.search(t)
            if m:
                res.area = f"Gali {int(m.group('n'))}"
                return _mask(t, [(m.start(), m.end())])
        for pattern, canonical in self._landmark_res:
            m = pattern.search(t)
            if m:
                res.area = canonical
                return _mask(t, [(m.start(), m.end())])
        return t

    def _extract_house(self, t: str, res: ParseResult) -> str:
        m = RE_HOUSE.search(t)
        if m:
            res.house = m.group("n").upper()
            return _mask(t, [(m.start(), m.end())])
        return t

    def _extract_time(self, t: str, res: ParseResult) -> str:
        hour = minute = None
        ampm = None
        m = RE_T_COLON.search(t) or RE_T_DOT.search(t)
        if m:
            hour, minute = int(m.group("h")), int(m.group("m"))
            ampm = m.group("ap")
        else:
            m = RE_T_MARK.search(t)
            if m:
                h = m.group("h")
                hour = int(h) if h.isdigit() else HOUR_WORDS.get(h)
                minute = 0
                ampm = m.group("ap")
                mod = m.group("mod")
                if mod:
                    delta = _MOD_MINUTES.get(normalize(mod), 0)
                    if delta < 0:
                        hour, minute = hour - 1, 60 + delta
                    else:
                        minute = delta
            else:
                m = RE_T_AT.search(t)
                if m:
                    hour, minute = int(m.group("h")), 0
        if m:
            t = _mask(t, [(m.start(), m.end())])

        period = None
        for name, pattern in RE_PERIOD.items():
            pm = pattern.search(t)
            if pm:
                period = name
                if normalize(pm.group(0)) == "tonight":
                    res.day_offset = 0
                t = _mask(t, [(pm.start(), pm.end())])
                break
        nm = RE_NOON.search(t)
        if nm and hour is None:
            hour, minute, period = 12, 0, "afternoon"
            t = _mask(t, [(nm.start(), nm.end())])
        for offset, pattern in RE_DAY.items():
            dm = pattern.search(t)
            if dm:
                res.day_offset = offset
                t = _mask(t, [(dm.start(), dm.end())])
                break
        am = RE_ASAP.search(t)
        if am:
            res.asap = True
            t = _mask(t, [(am.start(), am.end())])

        if hour is None and period is not None:
            hour = {"morning": 10, "afternoon": 14, "evening": 18, "night": 20}[period]
            minute = 0
            res.time_note = f"customer said '{period}' without a time - assumed {_fmt_hour(hour)}"
        elif hour is not None:
            if hour > 23 or (minute or 0) > 59:
                hour = None
            else:
                ap = (ampm or "").replace(".", "").replace(" ", "")
                if ap == "pm" and hour < 12:
                    hour += 12
                elif ap == "am" and hour == 12:
                    hour = 0
                elif not ap and hour <= 12:
                    if period == "afternoon" and 1 <= hour <= 5:
                        hour += 12
                    elif period == "evening" and 1 <= hour <= 11:
                        hour += 12
                    elif period == "night" and 6 <= hour <= 11:
                        hour += 12
                    elif period == "night" and hour == 12:
                        hour = 0
                    elif period is None and 1 <= hour <= 8:
                        hour += 12
                        res.time_note = f"no am/pm given - assumed {_fmt_hour(hour)}"
        res.hour = hour
        res.minute = minute or 0
        return t

    def _extract_mode(self, t: str, res: ParseResult) -> str:
        sm = RE_SHARED.search(t)
        pm = RE_PRIVATE.search(t)
        if sm and not pm:
            res.delivery_mode = "shared"
        elif pm and not sm:
            res.delivery_mode = "private"
        spans = [(x.start(), x.end()) for x in (sm, pm) if x]
        return _mask(t, spans) if spans else t

    def _extract_items(self, t: str, res: ParseResult) -> None:
        taken = [False] * len(t)
        mentions = []
        for pattern, kind, payload in self._items:
            for m in pattern.finditer(t):
                if any(taken[m.start():m.end()]):
                    continue
                for i in range(m.start(), m.end()):
                    taken[i] = True
                mentions.append((m.start(), m.end(), kind, payload, m.group(0)))
        mentions.sort(key=lambda x: x[0])

        qtys = []
        for m in RE_QTY.finditer(t):
            if any(taken[m.start():m.end()]):
                continue
            num_tok = m.group("num")
            qtys.append({
                "start": m.start(), "end": m.end(), "value": parse_number(num_tok), "unit": m.group("unit"),
                "weak": m.group("unit") is None and not num_tok[0].isdigit(), "used": False, "text": m.group(0),
            })
        for m in RE_UNIT_ONLY.finditer(t):
            if any(taken[m.start():m.end()]) or any(q["start"] <= m.start() < q["end"] for q in qtys):
                continue
            qtys.append({"start": m.start(), "end": m.end(), "value": 1.0, "unit": m.group("unit"),
                         "weak": False, "used": False, "text": m.group(0)})
        qtys.sort(key=lambda q: q["start"])

        gap_before = re.compile(r"^\s*(?:(?:ka|ki|ke|of|wala|wali|wale|کا|کی|کے)\s*)?$")
        gap_after = re.compile(r"^\s*[:\-=x×]?\s*$")

        for start, end, kind, payload, raw in mentions:
            chosen = None
            before = [q for q in qtys if q["end"] <= start]
            if before:
                prev = before[-1]
                if not prev["used"] and gap_before.match(t[prev["end"]:start]):
                    chosen = prev
            if chosen is None:
                after = [q for q in qtys if q["start"] >= end]
                if after:
                    nxt = after[0]
                    if not nxt["used"] and not nxt["weak"] and gap_after.match(t[end:nxt["start"]]):
                        chosen = nxt
            if chosen:
                chosen["used"] = True
            said_value = chosen["value"] if chosen else None
            said_unit = normalize(chosen["unit"]) if chosen and chosen["unit"] else None
            raw_text = (chosen["text"] + " " + raw) if chosen and chosen["start"] < start else (
                raw + (" " + chosen["text"] if chosen else ""))
            if kind == "sku":
                item = self.ref.catalog[payload]
                qty, issue = convert_quantity(said_value, said_unit, item)
                res.lines.append(ParsedLine(sku=payload, raw=raw_text.strip(), quantity=qty, unit=item.unit,
                                            issue=issue, said_quantity=said_value, said_unit=said_unit))
            else:
                res.lines.append(ParsedLine(sku=None, raw=raw_text.strip(), issue="ambiguous",
                                            candidates=list(payload), said_quantity=said_value,
                                            said_unit=said_unit))

        # leftover quantities: unknown items ("2 kilo mutton") or bare answers ("2 kilo")
        for q in qtys:
            if q["used"] or q["weak"]:
                continue
            nxt = re.match(r"\s*([^\W\d_][\w']*)", t[q["end"]:])
            word = nxt.group(1) if nxt else None
            if word and word not in _STOPWORDS and word not in UNIT_ALIASES and word not in NUM_WORDS:
                res.lines.append(ParsedLine(sku=None, raw=f"{q['text']} {word}", issue="unknown_item",
                                            said_quantity=q["value"],
                                            said_unit=normalize(q["unit"]) if q["unit"] else None))
            else:
                res.bare_quantities.append((q["value"], normalize(q["unit"]) if q["unit"] else None))


def _fmt_hour(hour: int) -> str:
    suffix = "AM" if hour < 12 else "PM"
    h12 = hour % 12 or 12
    return f"{h12} {suffix}"
