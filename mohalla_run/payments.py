"""Receipt claims are reconciled against separately entered merchant-side records."""
from __future__ import annotations

import re
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from . import outbound, reply_language
from .errors import Conflict, NotFound, ValidationError
from .orders import ensure_customer

PROVIDERS = ("jazzcash", "easypaisa")
PROVIDER_PATTERN = re.compile(r"\b(jazz\s*cash|easy\s*paisa)\b", re.IGNORECASE)
REF_PATTERN = re.compile(
    r"\b(?:tid|(?:tx|txn|transaction|payment)\s*[. ]*id|reference(?:\s+(?:id|number|no\.))?)"
    r"\s*[:#=-]?\s*([a-z0-9][a-z0-9_-]{3,63})(?![a-z0-9_-])", re.IGNORECASE,
)
ELIGIBLE_ORDERS = """
SELECT order_id, subtotal_pkr + delivery_fee_pkr AS total_pkr FROM orders
WHERE customer_id=? AND payment_pref='digital' AND delivery_fee_pkr IS NOT NULL
  AND status IN ('confirmed', 'assigned', 'delivered')
"""


def _reference(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{3,63}", value.strip().upper()):
        raise ValidationError("Enter a 4–64 character payment reference.")
    return value.strip().upper()


def _provider(value):
    if value not in PROVIDERS:
        raise ValidationError("Choose JazzCash or Easypaisa.")
    return value


def _amount_paisa(value):
    try:
        raw = str(value).strip()
        if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", raw):
            raise InvalidOperation
        paisa = int(Decimal(raw) * 100)
    except InvalidOperation as exc:
        raise ValidationError("Enter a positive PKR amount with at most two decimals.") from exc
    if paisa <= 0:
        raise ValidationError("Payment amount must be positive.")
    return paisa


def claim_details(text):
    provider = PROVIDER_PATTERN.search(text)
    reference = REF_PATTERN.search(text)
    return (
        re.sub(r"\s+", "", provider.group(1).lower()) if provider else None,
        reference.group(1).upper() if reference else None,
    )


def receive_claim(store, message_id, customer_id, text="", media_id=None):
    if not isinstance(message_id, str) or not 0 < len(message_id) <= 200:
        raise ValidationError("Invalid message ID.")
    if not isinstance(customer_id, str) or not 0 < len(customer_id) <= 120:
        raise ValidationError("Invalid customer ID.")
    if media_id is not None and (not isinstance(media_id, str) or not 0 < len(media_id) <= 200):
        raise ValidationError("Invalid receipt media ID.")
    provider, reference = claim_details(text)
    with store.tx() as conn:
        if conn.execute("SELECT 1 FROM payment_claims WHERE message_id=?", (message_id,)).fetchone():
            return
        ensure_customer(store, conn, customer_id)
        if media_id is None and reference:
            incomplete = conn.execute(
                "SELECT * FROM payment_claims WHERE customer_id=? AND media_id IS NOT NULL "
                "AND (provider IS NULL OR reference IS NULL) AND superseded_by IS NULL AND received_at>=? "
                "ORDER BY received_at DESC, rowid DESC LIMIT 1",
                (customer_id, (store.now() - timedelta(minutes=15)).isoformat(timespec="seconds")),
            ).fetchone()
            if incomplete:
                media_id = incomplete["media_id"]
                provider = provider or incomplete["provider"]
                conn.execute("UPDATE payment_claims SET superseded_by=? WHERE message_id=?",
                             (message_id, incomplete["message_id"]))
        conn.execute(
            "INSERT INTO payment_claims(message_id, customer_id, media_id, provider, reference, received_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (message_id, customer_id, media_id, provider, reference, store.stamp()),
        )
        if reply_language.prefers_english(conn, customer_id):
            body = ("Thanks. The shop will check your reference against its payment records."
                    if provider and reference else
                    "Please send the provider and reference, for example: JazzCash TID 123456789.")
        else:
            body = ("Shukriya. Shop aap ka reference apne payment record se milaye gi."
                    if provider and reference else
                    "Provider aur reference bhej dein. Misal: JazzCash TID 123456789.")
        outbound.create_draft(store, conn, recipient=customer_id, recipient_kind="customer",
                              kind="payment_claim", body=body)


def record_merchant_payment(store, provider, reference, amount, source):
    provider, reference = _provider(provider), _reference(reference)
    paisa = _amount_paisa(amount)
    if source not in ("shop_record", "synthetic"):
        raise ValidationError("Select a merchant record source.")
    with store.tx() as conn:
        found = _record(conn, provider, reference)
        if found and (found["amount_paisa"], found["source"]) != (paisa, source):
            raise Conflict("This reference already has a different merchant record.")
        if not found:
            conn.execute(
                "INSERT INTO merchant_payment_records(provider, reference, amount_paisa, source) VALUES (?, ?, ?, ?)",
                (provider, reference, paisa, source),
            )
        return {"provider": provider, "reference": reference, "amount_paisa": paisa, "source": source}


def sample_claim(store, order_id, provider, reference):
    provider, reference = _provider(provider), _reference(reference)
    if type(order_id) is not int or order_id <= 0:
        raise ValidationError("Enter a demo order number.")
    with store.tx() as conn:
        order = conn.execute("SELECT customer_id FROM orders WHERE order_id=?", (order_id,)).fetchone()
        if not order or not order["customer_id"].startswith(("demo:", "seed:")):
            raise ValidationError("Select a synthetic demo order.")
        receive_claim(store, f"sample-{uuid.uuid4().hex}", order["customer_id"], f"{provider} TID {reference}")
    return {"sample": True}


def _record(conn, provider, reference):
    return conn.execute(
        "SELECT * FROM merchant_payment_records WHERE provider=? AND reference=?", (provider, reference)
    ).fetchone()


def _claims_status(claim, record):
    if not (claim["provider"] and claim["reference"]):
        return "missing_reference"
    if record is None:
        return "not_found"
    if record["claim_message_id"] == claim["message_id"]:
        return "matched"
    if record["order_id"] is not None:
        return "reference_used"
    return "record_found"


def claim_queue(store):
    with store.read() as conn:
        claims = conn.execute(
            "SELECT * FROM payment_claims WHERE superseded_by IS NULL ORDER BY received_at DESC, rowid DESC LIMIT 30"
        ).fetchall()
        result = []
        for claim in claims:
            record = _record(conn, claim["provider"], claim["reference"])
            orders = conn.execute(ELIGIBLE_ORDERS, (claim["customer_id"],)).fetchall()
            result.append({
                "message_id": claim["message_id"], "provider": claim["provider"],
                "reference": claim["reference"], "screenshot_received": bool(claim["media_id"]),
                "status": _claims_status(claim, record),
                "expected_orders": [dict(order) for order in orders],
                "source": record["source"] if record else None,
                "merchant_amount_paisa": record["amount_paisa"] if record else None,
                "order_id": record["order_id"] if record else None,
            })
        return {"claims": result}


def apply_claim(store, message_id, order_id):
    if type(order_id) is not int or order_id <= 0:
        raise ValidationError("Select an order with a finalized delivery fee.")
    with store.tx() as conn:
        claim = conn.execute("SELECT * FROM payment_claims WHERE message_id=?", (message_id,)).fetchone()
        if claim is None:
            raise NotFound("Receipt claim not found.")
        order = conn.execute(ELIGIBLE_ORDERS + " AND order_id=?", (claim["customer_id"], order_id)).fetchone()
        if order is None:
            raise ValidationError("The order must belong to the sender and have a finalized digital-payment total.")
        record = _record(conn, claim["provider"], claim["reference"])
        status = _claims_status(claim, record)
        if status == "matched" and record["order_id"] == order_id:
            return {"status": "matched", "order_id": order_id, "duplicate": True}
        if status in ("matched", "reference_used"):
            raise Conflict("This payment reference is already applied to an order.")
        if status != "record_found":
            raise Conflict("No matching merchant payment record. Leave this claim unverified.")
        if record["source"] == "synthetic" and not claim["customer_id"].startswith(("demo:", "seed:")):
            raise Conflict("A synthetic merchant record can only be matched to a demo order.")
        if record["amount_paisa"] != order["total_pkr"] * 100:
            raise Conflict("The recorded amount differs from the final order total.")
        if conn.execute("SELECT 1 FROM merchant_payment_records WHERE order_id=?", (order_id,)).fetchone():
            raise Conflict("An existing payment is already matched to this order.")
        conn.execute(
            "UPDATE merchant_payment_records SET claim_message_id=?, order_id=? WHERE provider=? AND reference=?",
            (message_id, order_id, claim["provider"], claim["reference"]),
        )
        return {"status": "matched", "order_id": order_id, "duplicate": False}
