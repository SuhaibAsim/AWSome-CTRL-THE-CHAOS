"""INTAKE CONTRACT - the single entry point for every inbound customer message.

    intake_message(store, message_id: str, customer_id: str, text: str) -> dict

* message_id  - globally unique id of the inbound message (WhatsApp: messages[].id, the "wamid").
* customer_id - stable customer id (WhatsApp: messages[].from, the wa_id). Unknown ids are auto-created.
* text        - message text (WhatsApp: messages[].text.body, or the title of an interactive reply).

Idempotent: a repeated message_id returns the originally stored result with "duplicate": true and changes
nothing (no new order, no new draft, no stock or ledger effect). Safe for WhatsApp webhook retries.

Behaviour: if the customer has an open order (needs_clarification / pending_review, updated in the last
24 h) the text is treated as a reply and merged into it (clarification answers, "1"/"2" delivery choice,
added items). Otherwise a new order is created when items are found. Every reply to the customer is
created as a DRAFT that a person must approve (see outbound.py).

HTTP: POST /api/intake  {"message_id": "...", "customer_id": "...", "text": "..."}
"""
from __future__ import annotations

import json
from typing import Optional

from . import INTAKE_CONTRACT_VERSION, edit_window, outbound, reply_language
from .ai_parser import AIParser
from .errors import ValidationError
from .orders import (create_order, ensure_customer, get_order, help_text, open_order_for, order_view,
                     refresh_customer_draft, update_order_from_parse)
from .parser import DeterministicParser, ParseResult
from .store import Store

MAX_TEXT = 2000


def _parsers(store: Store):
    cached = getattr(store, "_parsers", None)
    if cached is None:
        det = DeterministicParser(store.ref)
        cached = (det, AIParser(store.settings, store.ref, det))
        store._parsers = cached
    return cached


def parse_text(store: Store, text: str) -> ParseResult:
    """Configured parser: AI when credentials exist (PARSER_MODE=auto|ai), deterministic fallback always."""
    det, ai = _parsers(store)
    if store.settings.parser_mode in ("auto", "ai") and ai.available():
        try:
            return ai.parse(text)
        except Exception as exc:  # network, quota, bad JSON -> deterministic fallback
            res = det.parse(text)
            res.parser = f"deterministic (AI fallback: {type(exc).__name__})"
            return res
    return det.parse(text)


def intake_message(store: Store, message_id: str, customer_id: str, text: str, *,
                   force_new_order: bool = False, source: str = "api") -> dict:
    message_id = (message_id or "").strip()
    customer_id = (customer_id or "").strip()
    text = (text or "").strip()
    if not message_id:
        raise ValidationError("message_id is required")
    if not customer_id:
        raise ValidationError("customer_id is required")
    if not text:
        raise ValidationError("text is required")
    if len(text) > MAX_TEXT or len(message_id) > 200 or len(customer_id) > 120:
        raise ValidationError("message too long")

    with store.tx() as c:
        seen = c.execute("SELECT result_json FROM inbound_messages WHERE message_id=?", (message_id,)).fetchone()
        if seen:
            result = json.loads(seen["result_json"])
            result["duplicate"] = True
            result["note"] = "Duplicate message_id - ignored. No order, stock, draft or ledger change."
            store.log_event("intake_duplicate", f"Duplicate inbound {message_id} ignored (no new order)",
                            message_id=message_id)
            return result

        customer = ensure_customer(store, c, customer_id)
        language = reply_language.requested_language(text)
        repetition = reply_language.reports_repetition(text)
        parse = ParseResult(parser="conversation") if language or repetition else parse_text(store, text)
        open_row = None if force_new_order else open_order_for(store, c, customer_id)
        if (open_row is None and not force_new_order and parse.has_order_content()
                and edit_window.requests_edit(text)):
            open_row = edit_window.reopen_for_edit(store, c, customer_id)
        draft_ids = []
        order_id: Optional[int] = None

        if language:
            action = "language_changed"
            reply_language.save_language(c, customer_id, language)
            c.execute(
                "UPDATE drafts SET status='superseded', decided_at=? "
                "WHERE recipient=? AND status='draft' AND kind='help'",
                (store.stamp(), customer_id),
            )
            if open_row is not None:
                order_id = open_row["order_id"]
                did = refresh_customer_draft(store, c, order_id)
                if did:
                    draft_ids.append(did)
            else:
                body = (
                    "Of course, I’ll reply in English. What groceries would you like? "
                    "Please include the quantity, street and preferred delivery time."
                    if language == "en" else
                    "Theek hai, main Roman Urdu mein jawab doon ga. Aap ko kya chahiye?"
                )
                draft_ids.append(outbound.create_draft(
                    store, c, recipient=customer_id, recipient_kind="customer", kind="help", body=body,
                ))
        elif open_row is not None and (parse.has_any_field() or parse.affirmation):
            order_id = open_row["order_id"]
            if parse.affirmation and not parse.has_any_field():
                action = "acknowledged"
            else:
                changes = update_order_from_parse(store, c, open_row, parse, customer)
                action = "order_updated" if changes else "acknowledged"
                if changes:
                    did = refresh_customer_draft(store, c, order_id)
                    if did:
                        draft_ids.append(did)
        elif parse.has_order_content():
            order_id = create_order(store, c, customer_id, message_id, parse, customer)
            action = "order_created"
            did = refresh_customer_draft(store, c, order_id)
            if did:
                draft_ids.append(did)
        else:
            previous = c.execute(
                "SELECT result_json FROM inbound_messages WHERE customer_id=? ORDER BY rowid DESC LIMIT 1",
                (customer_id,),
            ).fetchone()
            last_action = json.loads(previous["result_json"]).get("action") if previous else None
            action = "support_requested" if repetition else "not_understood"
            if (repetition and last_action != "support_requested") or (
                not repetition and last_action not in {"not_understood", "support_requested", "language_changed"}
            ):
                english = reply_language.prefers_english(c, customer_id)
                if repetition:
                    body = ("I was repeating the ordering instructions. Tell me what you need help with "
                            "and the shopkeeper can review your message." if english else
                            "Main order ki hidayat dobara bhej raha tha. Bata dein kis cheez mein madad chahiye.")
                else:
                    body = help_text(store, english=english)
                draft_ids.append(outbound.create_draft(
                    store, c, recipient=customer_id, recipient_kind="customer", kind="help", body=body,
                ))

        view = order_view(store, c, get_order(c, order_id)) if order_id else None
        result = {
            "contract_version": INTAKE_CONTRACT_VERSION,
            "message_id": message_id,
            "customer_id": customer_id,
            "duplicate": False,
            "received_at": store.stamp(),
            "source": source,
            "action": action,
            "order_id": order_id,
            "order_status": view["status"] if view else None,
            "clarifications": view["clarifications"] if view else [],
            "draft_ids": draft_ids,
            "parser": parse.parser,
            "parsed": {
                "items": [{"sku": l.sku, "quantity": l.quantity, "unit": l.unit, "issue": l.issue,
                           "candidates": l.candidates, "raw": l.raw} for l in parse.lines],
                "area": parse.area, "house": parse.house, "day_offset": parse.day_offset, "hour": parse.hour,
                "minute": parse.minute, "asap": parse.asap, "payment": parse.payment,
                "delivery_mode": parse.delivery_mode, "choice_number": parse.choice_number,
            },
            "order": view,
        }
        c.execute(
            "INSERT INTO inbound_messages(message_id, customer_id, text, received_at, order_id, result_json)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (message_id, customer_id, text, result["received_at"], order_id,
             json.dumps(result, ensure_ascii=False, default=str)),
        )
        store.log_event("intake", f"Message {message_id} from {customer['display_name']}: {action}"
                        + (f" (order #{order_id}, {view['status']})" if view else ""),
                        message_id=message_id, order_id=order_id, action=action)
        return result
