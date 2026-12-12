"""10-minute edit window: a customer can add or change items shortly after confirmation.

If a confirmed order is not yet in a delivery run and was confirmed less than EDIT_MINUTES ago, a new
message with items re-opens it (stock reservation released). The customer's text then merges into the
order as usual, and the shopkeeper must confirm again. If the order is on udhaar, the credit goes back
to "requested" so the owner approves the new amount explicitly.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from .orders import get_lines
from .store import Store

EDIT_MINUTES = 10


def requests_edit(text: str) -> bool:
    return bool(re.match(r"^(?:aur|also\s+add|add|اور|مزید)(?:\s|$)", text.strip(), re.IGNORECASE))


def window_seconds_left(store: Store, row) -> int:
    if row["status"] != "confirmed" or row["run_id"] is not None or not row["confirmed_at"]:
        return 0
    ends = datetime.fromisoformat(row["confirmed_at"]) + timedelta(minutes=EDIT_MINUTES)
    return max(0, int((ends - store.now()).total_seconds()))


def reopen_for_edit(store: Store, c, customer_id: str):
    row = c.execute("SELECT * FROM orders WHERE customer_id=? AND status='confirmed' AND run_id IS NULL"
                    " ORDER BY order_id DESC LIMIT 1", (customer_id,)).fetchone()
    if row is None or window_seconds_left(store, row) <= 0:
        return None
    if c.execute("SELECT 1 FROM merchant_payment_records WHERE order_id=?", (row["order_id"],)).fetchone():
        return None
    for l in get_lines(c, row["order_id"]):
        if l.get("line_total_pkr") is not None:
            c.execute("UPDATE stock SET quantity = quantity + ? WHERE sku=?", (l["quantity"], l["sku"]))
    credit = "requested" if row["credit_status"] == "approved" else row["credit_status"]
    c.execute("UPDATE orders SET status='pending_review', credit_status=?, confirmed_at=NULL, delivery_fee_pkr=NULL,"
              " updated_at=? WHERE order_id=?", (credit, store.stamp(), row["order_id"]))
    c.execute("UPDATE drafts SET status='superseded', decided_at=? WHERE order_id=? AND status='draft' AND kind='confirmation'",
              (store.stamp(), row["order_id"]))
    store.log_event("order_edit", f"Customer edited order #{row['order_id']} inside the {EDIT_MINUTES}-minute window"
                    " - shopkeeper must confirm again", order_id=row["order_id"])
    return c.execute("SELECT * FROM orders WHERE order_id=?", (row["order_id"],)).fetchone()
