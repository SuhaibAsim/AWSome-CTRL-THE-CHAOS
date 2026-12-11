"""Role-scoped read models. The privacy boundary lives here:

* shop_dashboard  - staff view: everything, including udhaar requests and ledger.
* customer_thread - one customer's own chat: inbound messages + messages a person approved.
* rider_view      - rider-safe: stops, items, cash to collect. No credit, ledger or payment preference.
"""
from __future__ import annotations

from typing import Optional

from . import INTAKE_CONTRACT_VERSION, MANIFEST_SCHEMA_VERSION, outbound
from .errors import NotFound
from .intake import _parsers
from .orders import list_orders, open_order_for
from .runs import list_proposals, list_runs
from .store import Store


def bootstrap(store: Store) -> dict:
    ref = store.ref
    with store.read() as c:
        stock = {r["sku"]: r["quantity"] for r in c.execute("SELECT sku, quantity FROM stock")}
        customers = [dict(r) for r in c.execute(
            "SELECT customer_id, display_name, saved_area, synthetic FROM customers ORDER BY created_at, customer_id")]
    _, ai = _parsers(store)
    return {
        "shop_name": ref.shop_name,
        "mohalla": ref.mohalla,
        "data_label": "SYNTHETIC DEMO DATA - invented shop, customers, riders and prices.",
        "catalog": [{"sku": i.sku, "name": i.name, "name_roman": i.name_roman, "name_ur": i.name_ur, "unit": i.unit,
                     "step": i.step, "price_pkr": i.price_pkr, "stock": stock.get(i.sku)} for i in ref.catalog.values()],
        "zones": [{"zone_id": z.zone_id, "name": z.name} for z in ref.zones.values()],
        "riders": [{"rider_id": r["rider_id"], "name": r["name"]} for r in ref.riders.values()],
        "customers": customers,
        "pricing_rule": ref.pricing.as_dict(),
        "slots": {"first_hour": ref.first_slot_hour, "last_hour": ref.last_slot_hour},
        "modes": {
            "parser": ai.name if ai.available() and store.settings.parser_mode in ("auto", "ai") else "deterministic",
            "manifest_publisher": store.settings.manifest_publisher,
            "outbound": store.settings.outbound_mode,
        },
        "contracts": {"intake": INTAKE_CONTRACT_VERSION, "manifest": MANIFEST_SCHEMA_VERSION},
        "now": store.stamp(),
    }


def shop_dashboard(store: Store) -> dict:
    orders = list_orders(store)
    with store.read() as c:
        events = [dict(r) for r in c.execute("SELECT at, kind, summary FROM events ORDER BY event_id DESC LIMIT 25")]
        sent = [outbound.draft_view(store, c, r) for r in c.execute(
            "SELECT * FROM drafts WHERE status IN ('sent','approved') ORDER BY draft_id DESC LIMIT 15")]
    return {
        "drafts": outbound.pending_approval(store),
        "recent_messages": sent,
        "orders": orders,
        "proposals": list_proposals(store),
        "runs": list_runs(store, "shop"),
        "events": events,
        "now": store.stamp(),
    }


def customer_thread(store: Store, customer_id: str) -> dict:
    with store.read() as c:
        cust = c.execute("SELECT * FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
        if not cust:
            return {"customer_id": customer_id, "customer_name": None, "messages": [], "quick_replies": [],
                    "open_order_id": None}
        items = []
        for r in c.execute("SELECT rowid AS rid, * FROM inbound_messages WHERE customer_id=?", (customer_id,)):
            items.append(((r["received_at"], 0, r["rid"]),
                          {"type": "in", "text": r["text"], "at": r["received_at"], "message_id": r["message_id"],
                           "order_id": r["order_id"]}))
        for d in c.execute("SELECT * FROM drafts WHERE recipient=? AND recipient_kind='customer'"
                           " AND status IN ('draft','approved','sent')", (customer_id,)):
            if d["status"] == "sent":
                items.append(((d["sent_at"], 1, d["draft_id"]),
                              {"type": "out", "text": d["body"], "at": d["sent_at"], "kind": d["kind"],
                               "draft_id": d["draft_id"], "order_id": d["order_id"]}))
            else:
                items.append(((d["created_at"], 1, d["draft_id"]),
                              {"type": "pending", "at": d["created_at"], "kind": d["kind"],
                               "draft_id": d["draft_id"], "order_id": d["order_id"],
                               "status": d["status"]}))
        items.sort(key=lambda x: x[0])
        open_row = open_order_for(store, c, customer_id)
        quick = []
        if open_row is not None and open_row["status"] == "pending_review" and not open_row["delivery_mode"]:
            sent_options = c.execute("SELECT 1 FROM drafts WHERE order_id=? AND kind='options' AND status='sent'",
                                     (open_row["order_id"],)).fetchone()
            if sent_options:
                quick = [{"label": "1 · Private delivery", "text": "1"}, {"label": "2 · Shared slot", "text": "2"}]
        return {
            "customer_id": customer_id,
            "customer_name": cust["display_name"],
            "messages": [x[1] for x in items],
            "quick_replies": quick,
            "open_order_id": open_row["order_id"] if open_row is not None else None,
        }


def rider_view(store: Store, rider_id: str) -> dict:
    rider = store.ref.riders.get(rider_id)
    if not rider:
        raise NotFound(f"Unknown rider {rider_id}")
    runs = list_runs(store, "rider", rider_id=rider_id)
    return {
        "rider_id": rider_id,
        "rider_name": rider["name"],
        "label": "Rider view - stops, items and cash to collect only.",
        "runs": runs,
    }
