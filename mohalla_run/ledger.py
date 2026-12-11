"""Udhaar (credit) ledger. Staff-only data: never exposed to rider or customer-group views.

Entries are append-only. amount_pkr > 0 means the customer owes more; < 0 is a repayment.
Every entry has a UNIQUE idempotency_key, so a repeated delivery or a double-submitted repayment
cannot post twice:
  credit sale on delivery  -> "delivery:<order_id>"
  repayment                -> client-supplied key (the UI generates one per form)
"""
from __future__ import annotations

from typing import List, Optional

from . import outbound, reply_language
from .errors import NotFound, ValidationError
from .orders import rs
from .store import Store


def balance(c, customer_id: str) -> int:
    row = c.execute("SELECT COALESCE(SUM(amount_pkr), 0) FROM ledger_entries WHERE customer_id=?",
                    (customer_id,)).fetchone()
    return int(row[0])


def post_delivery_credit(store: Store, c, order_row) -> Optional[int]:
    """Post the credit sale for a delivered, udhaar-approved order exactly once. Returns entry id or None."""
    amount = int(order_row["subtotal_pkr"]) + int(order_row["delivery_fee_pkr"] or 0)
    cur = c.execute(
        "INSERT OR IGNORE INTO ledger_entries(customer_id, order_id, kind, amount_pkr, note, idempotency_key,"
        " created_at, created_by) VALUES (?, ?, 'credit_sale', ?, ?, ?, ?, 'system:delivery')",
        (order_row["customer_id"], order_row["order_id"], amount,
         f"Order #{order_row['order_id']} delivered on udhaar (items {rs(order_row['subtotal_pkr'])} + delivery "
         f"{rs(order_row['delivery_fee_pkr'] or 0)})",
         f"delivery:{order_row['order_id']}", store.stamp()),
    )
    return int(cur.lastrowid) if cur.rowcount == 1 else None


def record_repayment(store: Store, customer_id: str, amount_pkr, note: str, idempotency_key: str,
                     actor: str = "staff") -> dict:
    try:
        amount = int(amount_pkr)
    except (TypeError, ValueError):
        raise ValidationError("amount_pkr must be a whole number of rupees")
    if amount <= 0:
        raise ValidationError("Repayment amount must be more than zero")
    key = (idempotency_key or "").strip()
    if not key or len(key) > 100:
        raise ValidationError("idempotency_key is required (max 100 chars)")
    with store.tx() as c:
        cust = c.execute("SELECT * FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
        if not cust:
            raise NotFound(f"Customer {customer_id} not found")
        existing = c.execute("SELECT * FROM ledger_entries WHERE idempotency_key=?", (f"repay:{key}",)).fetchone()
        if existing:
            return {"duplicate": True, "entry_id": existing["entry_id"], "balance_pkr": balance(c, customer_id)}
        current = balance(c, customer_id)
        if current <= 0:
            raise ValidationError("This customer has no udhaar balance")
        if amount > current:
            raise ValidationError(f"Repayment {rs(amount)} is more than the balance {rs(current)}")
        cur = c.execute(
            "INSERT INTO ledger_entries(customer_id, order_id, kind, amount_pkr, note, idempotency_key, created_at,"
            " created_by) VALUES (?, NULL, 'repayment', ?, ?, ?, ?, ?)",
            (customer_id, -amount, (note or "").strip()[:200] or "Partial repayment", f"repay:{key}",
             store.stamp(), actor),
        )
        new_balance = balance(c, customer_id)
        if reply_language.prefers_english(c, customer_id):
            message = f"Thank you. We received {rs(amount)}. Your remaining balance is {rs(new_balance)}."
        else:
            message = f"Shukriya! {rs(amount)} wusool ho gaye. Aap ka khata balance ab {rs(new_balance)} hai."
        outbound.create_draft(
            store, c, recipient=customer_id, recipient_kind="customer", kind="khata_update",
            body=message,
            supersede=False,
        )
        store.log_event("repayment", f"{actor} recorded {rs(amount)} repayment from {cust['display_name']} "
                        f"- balance {rs(new_balance)}", customer_id=customer_id)
        return {"duplicate": False, "entry_id": int(cur.lastrowid), "balance_pkr": new_balance}


def ledger_view(store: Store) -> dict:
    with store.read() as c:
        customers: List[dict] = []
        ids = [r[0] for r in c.execute("SELECT DISTINCT customer_id FROM ledger_entries ORDER BY customer_id")]
        for cid in ids:
            cust = c.execute("SELECT display_name FROM customers WHERE customer_id=?", (cid,)).fetchone()
            running = 0
            entries = []
            for e in c.execute("SELECT * FROM ledger_entries WHERE customer_id=? ORDER BY entry_id", (cid,)):
                running += int(e["amount_pkr"])
                entries.append({
                    "entry_id": e["entry_id"], "kind": e["kind"], "amount_pkr": e["amount_pkr"],
                    "running_balance_pkr": running, "note": e["note"], "order_id": e["order_id"],
                    "created_at": e["created_at"], "created_by": e["created_by"],
                })
            customers.append({"customer_id": cid, "customer_name": cust["display_name"] if cust else cid,
                              "balance_pkr": running, "entries": entries})
        return {
            "label": "STAFF ONLY - synthetic demo data. Never shown to riders or customer groups.",
            "customers": customers,
            "total_outstanding_pkr": sum(x["balance_pkr"] for x in customers),
        }
