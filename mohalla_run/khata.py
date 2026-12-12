"""Khata book: who owes how much, how old the debt is, and owner-approved payment reminders.

Reminders are DRAFTS (a person approves each one) and each customer can be reminded at most once per
REMINDER_COOLDOWN_HOURS, so the shop can never spam a neighbour.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List

from . import outbound
from .errors import Conflict, NotFound
from .orders import rs
from .store import Store

REMINDER_COOLDOWN_HOURS = 24
BUCKETS = [("0-7 days", 7), ("8-30 days", 30), ("31+ days", 10 ** 6)]


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _first_name(name: str) -> str:
    return (name or "").split(" (")[0].split(" ")[0] or "Sahib"


def _customer_book(store: Store, c, cid: str, now: datetime) -> dict:
    entries = [dict(e) for e in c.execute("SELECT * FROM ledger_entries WHERE customer_id=? ORDER BY created_at, entry_id", (cid,))]
    queue: List[list] = []          # FIFO of unpaid sales: [created_at, remaining]
    running, last_payment = 0, None
    for e in entries:
        running += e["amount_pkr"]
        e["running_balance_pkr"] = running
        if e["amount_pkr"] > 0:
            queue.append([e["created_at"], e["amount_pkr"]])
        else:
            last_payment = e["created_at"]
            pay = -e["amount_pkr"]
            while pay > 0 and queue:
                take = min(pay, queue[0][1])
                queue[0][1] -= take
                pay -= take
                if queue[0][1] == 0:
                    queue.pop(0)
    oldest = queue[0][0] if queue else None
    days = (now - _dt(oldest)).days if oldest else 0
    by_bucket = {b: 0 for b, _ in BUCKETS}
    for created, remaining in queue:
        age = (now - _dt(created)).days
        for b, limit in BUCKETS:
            if age <= limit:
                by_bucket[b] += remaining
                break
    pending = c.execute("SELECT 1 FROM drafts WHERE recipient=? AND kind='payment_reminder'"
                        " AND status='draft'", (cid,)).fetchone()
    rem = c.execute("SELECT MAX(COALESCE(sent_at, decided_at, created_at)) FROM drafts"
                    " WHERE recipient=? AND kind='payment_reminder' AND status IN ('approved','sent')",
                    (cid,)).fetchone()[0]
    next_ok = (_dt(rem) + timedelta(hours=REMINDER_COOLDOWN_HOURS)) if rem else None
    cust = c.execute("SELECT display_name FROM customers WHERE customer_id=?", (cid,)).fetchone()
    return {
        "customer_id": cid, "customer_name": cust["display_name"] if cust else cid, "balance_pkr": running,
        "oldest_unpaid_at": oldest, "days_outstanding": days, "aging": by_bucket,
        "last_payment_at": last_payment, "last_reminder_at": rem,
        "can_remind": running > 0 and not pending and (next_ok is None or now >= next_ok),
        "next_reminder_at": next_ok.isoformat(timespec="minutes") if next_ok and now < next_ok else None,
        "entries": entries[-8:],
    }


def khata_book(store: Store) -> dict:
    now = store.now()
    with store.read() as c:
        ids = [r[0] for r in c.execute("SELECT DISTINCT customer_id FROM ledger_entries")]
        book = [_customer_book(store, c, cid, now) for cid in ids]
    book.sort(key=lambda x: (-x["balance_pkr"], x["customer_name"]))
    totals = {b: sum(x["aging"][b] for x in book) for b, _ in BUCKETS}
    return {
        "label": "STAFF ONLY - synthetic demo data",
        "receivable_pkr": sum(max(x["balance_pkr"], 0) for x in book),
        "customers_owing": sum(1 for x in book if x["balance_pkr"] > 0),
        "aging_totals": totals, "cooldown_hours": REMINDER_COOLDOWN_HOURS, "customers": book,
    }


def reminder_text(store: Store, name: str, balance: int, oldest: str) -> str:
    since = _dt(oldest).strftime("%d %b") if oldest else ""
    return (f"Assalam o Alaikum {_first_name(name)}! {store.ref.shop_name} ki taraf se aik narm yaad-dehani 🙏\n"
            f"Aap ke khata mein {rs(balance)} baqi hain" + (f" (sab se purani entry {since})" if since else "") + ".\n"
            "Jab sahulat ho, dukaan par cash ya JazzCash/Easypaisa se ada kar dein.\n"
            "Agar pehle hi ada kar chuke hain to is message ko nazar-andaz kar dein. Shukriya!")


def send_reminder(store: Store, customer_id: str, actor: str = "shopkeeper") -> dict:
    now = store.now()
    with store.tx() as c:
        if not c.execute("SELECT 1 FROM customers WHERE customer_id=?", (customer_id,)).fetchone():
            raise NotFound(f"Customer {customer_id} not found")
        book = _customer_book(store, c, customer_id, now)
        if book["balance_pkr"] <= 0:
            raise Conflict("This customer owes nothing")
        if not book["can_remind"]:
            if book["next_reminder_at"] is None:
                raise Conflict("A payment reminder is already waiting for approval.")
            raise Conflict(f"Already reminded - next reminder allowed after {book['next_reminder_at']} "
                           f"(max 1 per {REMINDER_COOLDOWN_HOURS} h)")
        did = outbound.create_draft(store, c, recipient=customer_id, recipient_kind="customer", kind="payment_reminder",
                                    body=reminder_text(store, book["customer_name"], book["balance_pkr"],
                                                       book["oldest_unpaid_at"]), supersede=False)
        store.log_event("reminder", f"{actor} drafted a payment reminder to {book['customer_name']} "
                        f"({rs(book['balance_pkr'])}) - waiting for approval", customer_id=customer_id)
        return {"draft_id": did, "balance_pkr": book["balance_pkr"], "requires_approval": True}


def remind_overdue(store: Store, min_days: int = 7) -> dict:
    created, skipped = [], []
    for x in khata_book(store)["customers"]:
        if x["balance_pkr"] <= 0 or x["days_outstanding"] < min_days:
            continue
        if not x["can_remind"]:
            skipped.append({"customer": x["customer_name"], "why": "reminded in the last 24 h"})
            continue
        created.append(send_reminder(store, x["customer_id"])["draft_id"])
    return {"drafts_created": len(created), "draft_ids": created, "skipped": skipped}


def load_sample_history(store: Store) -> dict:
    """DEMO-ONLY: add older synthetic udhaar so ageing and reminders have something to show."""
    now = store.now()
    rows = [
        ("demo:nasreen", 12, 2350, "Monthly ration on udhaar (synthetic)"),
        ("demo:nasreen", 5, -500, "Part payment at counter (synthetic)"),
        ("demo:farhan", 35, 1200, "Udhaar sale (synthetic)"),
        ("demo:farhan", 20, 650, "Udhaar sale (synthetic)"),
        ("demo:farhan", 10, -300, "Part payment (synthetic)"),
        ("demo:ayesha", 3, 480, "Udhaar sale (synthetic)"),
    ]
    added = 0
    with store.tx() as c:
        for i, (cid, days_ago, amount, note) in enumerate(rows):
            cur = c.execute(
                "INSERT OR IGNORE INTO ledger_entries(customer_id, order_id, kind, amount_pkr, note, idempotency_key,"
                " created_at, created_by) VALUES (?, NULL, ?, ?, ?, ?, ?, 'demo-seed')",
                (cid, "credit_sale" if amount > 0 else "repayment", amount, note, f"demo-history:{i}",
                 (now - timedelta(days=days_ago)).isoformat(timespec="seconds")))
            added += cur.rowcount
    if added:
        store.log_event("demo_seed", f"Demo: loaded {added} older synthetic khata entries")
    return {"added": added}


def routes(store: Store):
    return [
        ("GET", r"/api/khata", lambda m, q, b: khata_book(store)),
        ("POST", r"/api/khata/remind", lambda m, q, b: send_reminder(store, str(b.get("customer_id", "")))),
        ("POST", r"/api/khata/remind-overdue", lambda m, q, b: remind_overdue(store, int(b.get("min_days", 7)))),
        ("POST", r"/api/demo/khata-history", lambda m, q, b: load_sample_history(store)),
    ]
