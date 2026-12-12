"""Receipts for completed (delivered) orders: a printable page and a WhatsApp text receipt draft."""
from __future__ import annotations

import hashlib
from datetime import datetime

from . import outbound
from .errors import Conflict
from .ledger import balance
from .orders import fmt_qty, get_lines, get_order, rs
from .store import Store


def receipt(store: Store, order_id: int) -> dict:
    with store.read() as c:
        o = get_order(c, order_id)
        if o["status"] != "delivered":
            raise Conflict("Receipts are issued once the order is delivered")
        cust = c.execute("SELECT display_name FROM customers WHERE customer_id=?", (o["customer_id"],)).fetchone()
        lines = []
        for l in get_lines(c, order_id):
            if l.get("line_total_pkr") is None or not l.get("sku"):
                continue
            item = store.ref.catalog[l["sku"]]
            lines.append({"name": item.name_roman, "quantity": l["quantity"], "unit": l["unit"],
                          "unit_price_pkr": l["unit_price_pkr"], "total_pkr": l["line_total_pkr"],
                          "label": f"{fmt_qty(l['quantity'])} {l['unit']} {item.name_roman}"})
        fee = int(o["delivery_fee_pkr"] or 0)
        total = int(o["subtotal_pkr"]) + fee
        if o["payment_pref"] == "udhaar" and o["credit_status"] == "approved":
            pay = f"Udhaar - added to khata (balance {rs(balance(c, o['customer_id']))})"
        elif o["payment_pref"] == "digital":
            pay = "JazzCash / Easypaisa"
        else:
            pay = "Cash on delivery"
    when = datetime.fromisoformat(o["delivered_at"]) if o["delivered_at"] else store.now()
    code = hashlib.sha256(f"{order_id}|{total}|{o['delivered_at']}".encode()).hexdigest()[:8].upper()
    return {
        "receipt_no": f"MR-{order_id:06d}", "order_id": order_id, "shop": store.ref.shop_name, "mohalla": store.ref.mohalla,
        "customer": cust["display_name"] if cust else o["customer_id"], "delivered_at": o["delivered_at"],
        "date_label": when.strftime("%d %b %Y, %I:%M %p").replace(" 0", " "), "lines": lines,
        "items_total_pkr": int(o["subtotal_pkr"]), "delivery_mode": o["delivery_mode"], "delivery_fee_pkr": fee,
        "total_pkr": total, "payment": pay, "verify_code": f"{code[:4]}-{code[4:]}",
        "label": "SYNTHETIC DEMO DATA",
    }


def receipt_text(r: dict) -> str:
    w = 30
    row = lambda a, b: (a[: w - len(b) - 1]).ljust(w - len(b)) + b  # noqa: E731
    out = [f"🧾 RECEIPT {r['receipt_no']}", r["shop"], r["date_label"], "-" * w]
    out += [row(x["label"], rs(x["total_pkr"])) for x in r["lines"]]
    out += [row(f"Delivery ({r['delivery_mode']})", rs(r["delivery_fee_pkr"])), "-" * w, row("TOTAL", rs(r["total_pkr"])),
            f"Payment: {r['payment']}", f"Receipt code: {r['verify_code']}", "Shukriya! 🙏"]
    return "\n".join(out)


def send_receipt(store: Store, order_id: int, actor: str = "shopkeeper") -> dict:
    r = receipt(store, order_id)
    with store.tx() as c:
        o = get_order(c, order_id)
        dup = c.execute("SELECT draft_id FROM drafts WHERE order_id=? AND kind='receipt' AND status IN ('draft','approved','sent')",
                        (order_id,)).fetchone()
        if dup:
            return {"draft_id": dup[0], "already_created": True, "receipt": r}
        did = outbound.create_draft(store, c, recipient=o["customer_id"], recipient_kind="customer", kind="receipt",
                                    body=receipt_text(r), order_id=order_id, supersede=False)
        store.log_event("receipt", f"{actor} drafted receipt {r['receipt_no']} for order #{order_id}", order_id=order_id)
        return {"draft_id": did, "already_created": False, "receipt": r}


def routes(store: Store):
    return [
        ("GET", r"/api/receipts/(?P<id>\d+)", lambda m, q, b: receipt(store, int(m["id"]))),
        ("POST", r"/api/receipts/(?P<id>\d+)/send", lambda m, q, b: send_receipt(store, int(m["id"]))),
    ]
