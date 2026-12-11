"""Optional AI parser. Used only when credentials are configured; otherwise the deterministic parser runs.

The model only extracts fields (SKU, quantity, area, time, payment, delivery preference). The app still
validates every SKU against the catalog and computes all prices, stock and totals in code.

Providers (stdlib HTTP, no SDK):
  AI_PARSER_PROVIDER=anthropic  ANTHROPIC_API_KEY, AI_PARSER_MODEL (e.g. claude-haiku-5-5)
  AI_PARSER_PROVIDER=openai     OPENAI_API_KEY, AI_PARSER_MODEL, OPENAI_BASE_URL (any OpenAI-compatible endpoint)
"""
from __future__ import annotations

import json
import re
import urllib.request
from typing import Callable, Optional

from .config import Settings
from .parser import DeterministicParser, ParsedLine, ParseResult, convert_quantity
from .reference import Reference
from .textnorm import normalize

Transport = Callable[[str, dict, dict, float], dict]

_SCHEMA_HINT = {
    "items": [{"sku": "ATTA or null", "raw": "text the customer used", "quantity": 2, "unit": "kg",
               "candidates": ["SKU", "SKU"]}],
    "unknown_items": ["item not in catalog"],
    "area": "Gali 4 or a landmark name, or null",
    "house": "house number or null",
    "day_offset": "0 today, 1 tomorrow, 2 day after, or null",
    "hour24": "0-23 or null",
    "minute": 0,
    "asap": False,
    "payment": "cash | digital | udhaar | null",
    "delivery_mode": "shared | private | null",
    "choice_number": "1 or 2 if the whole message is just a menu choice, else null",
    "is_affirmation": False,
}


def _http_post(url: str, headers: dict, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={**headers, "content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec - fixed provider URLs from config
        return json.loads(resp.read().decode("utf-8"))


class AIParser:
    def __init__(self, settings: Settings, ref: Reference, fallback: DeterministicParser,
                 transport: Optional[Transport] = None):
        self.settings = settings
        self.ref = ref
        self.fallback = fallback
        self.transport = transport or _http_post

    @property
    def name(self) -> str:
        return f"ai:{self.settings.ai_provider}"

    def available(self) -> bool:
        s = self.settings
        if s.parser_mode == "deterministic" or not s.ai_model:
            return False
        if s.ai_provider == "anthropic":
            return bool(s.anthropic_api_key)
        if s.ai_provider == "openai":
            return bool(s.openai_api_key)
        return False

    def system_prompt(self) -> str:
        catalog = [{"sku": i.sku, "name": i.name, "roman": i.name_roman, "urdu": i.name_ur, "unit": i.unit,
                    "step": i.step} for i in self.ref.catalog.values()]
        zones = [{"zone": z.name, "galis": list(z.galis), "landmarks": [lm for lm, _ in z.landmarks]}
                 for z in self.ref.zones.values()]
        return (
            "You extract grocery orders for a Pakistani kiryana shop. Messages may be English, Roman Urdu or Urdu.\n"
            "Return ONLY one JSON object, no prose. Never compute prices.\n"
            "Rules: use only SKUs from the catalog; express quantity in the SKU's catalog unit (12 eggs = 1 dozen, "
            "500 grams = 0.5 kg, 1 pao = 0.25 kg); if a word fits several SKUs (e.g. 'daal') set sku null and list "
            "candidates; 'kal pay karunga' / 'kal de doon ga' / 'udhaar' / 'khate mein likh do' mean payment=udhaar "
            "and do NOT change the delivery day; 'shaam' = evening; 'baje' = o'clock; areas are 'Gali N' or a "
            "landmark.\n"
            f"Catalog: {json.dumps(catalog, ensure_ascii=False)}\n"
            f"Delivery zones: {json.dumps(zones, ensure_ascii=False)}\n"
            f"JSON shape: {json.dumps(_SCHEMA_HINT)}"
        )

    def _call(self, text: str) -> dict:
        s = self.settings
        if s.ai_provider == "anthropic":
            resp = self.transport(
                "https://api.anthropic.com/v1/messages",
                {"x-api-key": s.anthropic_api_key, "anthropic-version": "2023-06-01"},
                {"model": s.ai_model, "max_tokens": 800, "system": self.system_prompt(),
                 "messages": [{"role": "user", "content": text}]},
                s.ai_timeout_s,
            )
            content = "".join(part.get("text", "") for part in resp.get("content", []) if isinstance(part, dict))
        else:
            resp = self.transport(
                s.openai_base_url.rstrip("/") + "/chat/completions",
                {"authorization": f"Bearer {s.openai_api_key}"},
                {"model": s.ai_model, "temperature": 0, "response_format": {"type": "json_object"},
                 "messages": [{"role": "system", "content": self.system_prompt()},
                              {"role": "user", "content": text}]},
                s.ai_timeout_s,
            )
            content = resp["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            raise ValueError("AI parser returned no JSON")
        return json.loads(m.group(0))

    def parse(self, text: str) -> ParseResult:
        data = self._call(text)
        return self.to_result(data, text)

    def to_result(self, data: dict, text: str) -> ParseResult:
        res = ParseResult(parser=self.name, normalized_text=normalize(text))
        for it in data.get("items") or []:
            sku = it.get("sku")
            raw = str(it.get("raw") or sku or "")
            qty = it.get("quantity")
            qty = float(qty) if isinstance(qty, (int, float)) else None
            unit = normalize(str(it.get("unit"))) if it.get("unit") else None
            if sku in self.ref.catalog:
                item = self.ref.catalog[sku]
                said_unit = None if unit in (None, normalize(item.unit)) else unit
                value, issue = convert_quantity(qty, said_unit, item) if said_unit else (
                    (qty, None) if qty is not None else (None, "missing_quantity"))
                if value is not None and value <= 0:
                    value, issue = None, "bad_quantity"
                res.lines.append(ParsedLine(sku=sku, raw=raw, quantity=value, unit=item.unit, issue=issue,
                                            said_quantity=qty, said_unit=unit))
            else:
                cands = [s for s in (it.get("candidates") or []) if s in self.ref.catalog]
                if len(cands) >= 2:
                    res.lines.append(ParsedLine(sku=None, raw=raw, issue="ambiguous", candidates=cands,
                                                said_quantity=qty, said_unit=unit))
                else:
                    res.lines.append(ParsedLine(sku=None, raw=raw, issue="unknown_item", said_quantity=qty))
        for name in data.get("unknown_items") or []:
            res.lines.append(ParsedLine(sku=None, raw=str(name), issue="unknown_item"))
        res.area = self.fallback.canonical_area(data.get("area")) if data.get("area") else None
        res.house = str(data["house"]) if data.get("house") else None
        day = data.get("day_offset")
        res.day_offset = int(day) if isinstance(day, int) and day in (0, 1, 2) else None
        hour = data.get("hour24")
        res.hour = int(hour) if isinstance(hour, int) and 0 <= hour <= 23 else None
        minute = data.get("minute")
        res.minute = int(minute) if isinstance(minute, int) and 0 <= minute <= 59 else 0
        res.asap = bool(data.get("asap"))
        pay = data.get("payment")
        res.payment = pay if pay in ("cash", "digital", "udhaar") else None
        mode = data.get("delivery_mode")
        res.delivery_mode = mode if mode in ("shared", "private") else None
        choice = data.get("choice_number")
        res.choice_number = choice if choice in (1, 2) else None
        res.affirmation = bool(data.get("is_affirmation"))
        return res
