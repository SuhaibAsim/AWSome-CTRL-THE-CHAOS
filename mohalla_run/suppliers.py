"""Suppliers and purchase orders (Track 01: stock + suppliers).

Reorder suggestions come from two places:
* low stock: catalog items at or below the reorder level (sample_data/costs.json low_stock_fraction);
* the Mohalla Pulse reorder list: new products the owner chose to try.

A purchase order spends money, so it is a DRAFT message to the supplier that a person must approve.
"Mark received" adds the quantities to stock. Suppliers and quantities are SYNTHETIC demo data.
"""
from __future__ import annotations

import json
import math
from typing import Dict, List

from . import insights, outbound
from .config import SAMPLE_DIR
from .errors import Conflict, NotFound
from .orders import fmt_qty, rs
from .store import Store

PO_KEY = "purchase_orders"
SUPPLIERS = [
    {"supplier_id": "supplier:staples", "name": "Al-Madina Wholesale", "lead_time": "aaj shaam tak",
     "items": ["ATTA", "CHEENI", "CHAWAL", "DAAL_MASOOR", "DAAL_CHANA", "OIL", "GHEE", "NAMAK", "CHAI"]},
    {"supplier_id": "supplier:dairy", "name": "Gulshan Dairy Supply", "lead_time": "kal subah",
     "items": ["DOODH", "DAHI", "ANDAY", "BREAD", "TETRA_MILK"]},
    {"supplier_id": "supplier:sabzi", "name": "Sabzi Mandi Agent", "lead_time": "kal subah",
     "items": ["PYAZ", "TAMATAR", "ALOO"]},
    {"supplier_id": "supplier:fmcg", "name": "City FMCG Distributor", "lead_time": "2 din mein",
     "items": ["SABUN", "COKE_1_5L", "SPRITE_1_5L", "KURKURE", "COLA_NEXT_1_5L", "NOODLES", "CHIPS", "ENERGY", "BISCUITS", "MASALA", "NIMCO", "KETCHUP",
               "TEA_BAGS", "SHAMPOO", "DETERGENT", "WATER_1_5L"]},
]
BUSY_WEEK_STOCK = {"ATTA": 9, "CHEENI": 5, "DOODH": 6, "ANDAY": 2, "TAMATAR": 4}


def _costs() -> dict:
    return json.loads((SAMPLE_DIR / "costs.json").read_text(encoding="utf-8"))


def supplier_for(key: str) -> dict:
    return next((s for s in SUPPLIERS if key in s["items"]), SUPPLIERS[-1])


def _pos(store: Store) -> List[dict]:
    pos = insights._meta_get(store, PO_KEY, [])
    with store.read() as c:
        for po in pos:
            row = c.execute("SELECT status FROM drafts WHERE draft_id=?", (po["draft_id"],)).fetchone()
            ds = row["status"] if row else "discarded"
            if po.get("received_at"):
                po["status"] = "received"
            elif ds in ("sent", "approved"):
                po["status"] = "sent"
            elif ds == "draft":
                po["status"] = "awaiting_approval"
            else:
                po["status"] = "cancelled"
    return pos


def suggestions(store: Store) -> dict:
    costs = _costs()
    frac = costs.get("low_stock_fraction", 0.25)
    on_order = {l["key"] for po in _pos(store) if po["status"] in ("awaiting_approval", "sent") for l in po["lines"]}
    with store.read() as c:
        stock = {r["sku"]: float(r["quantity"]) for r in c.execute("SELECT sku, quantity FROM stock")}
    lines: List[dict] = []
    for sku, item in store.ref.catalog.items():
        cur, level = stock.get(sku, 0.0), item.initial_stock * frac
        if cur <= level and sku not in on_order:
            qty = math.ceil((item.initial_stock - cur) / item.step) * item.step
            lines.append({"key": sku, "name": item.name_roman, "unit": item.unit, "qty": qty, "new_item": False,
                          "est_cost_pkr": round(qty * costs["cost_pkr"].get(sku, item.price_pkr)),
                          "reason": f"only {fmt_qty(cur)} {item.unit} left (reorder level {fmt_qty(level)})"})
    pulse = {x["key"]: x for x in insights.pulse(store)["recommendations"] + insights.pulse(store)["top_items"]}
    for key in insights._meta_get(store, "pulse_wishlist", []):
        x = pulse.get(key)
        if not x or key in on_order:
            continue
        qty = max(6, math.ceil(x["units_per_shop_week"] / 6) * 6)
        lines.append({"key": key, "name": x["name"], "unit": "pcs", "qty": qty, "new_item": True, "est_cost_pkr": None,
                      "reason": f"Mohalla Pulse: {x['penetration_pct']}% of shops stock it, {x['trend_pct']:+d}% trend"})
    groups: Dict[str, dict] = {}
    for l in lines:
        s = supplier_for(l["key"])
        g = groups.setdefault(s["supplier_id"], {"supplier": s, "lines": [], "est_total_pkr": 0})
        g["lines"].append(l)
        g["est_total_pkr"] += l["est_cost_pkr"] or 0
    return {"lines": lines, "by_supplier": list(groups.values())}


def po_text(store: Store, supplier: dict, po_id: int, lines: List[dict]) -> str:
    items = "\n".join(f"• {fmt_qty(l['qty'])} {l['unit']} {l['name']}" + (" (naya item - rate bata dein)" if l["new_item"] else "")
                      for l in lines)
    return (f"Assalam o Alaikum! {store.ref.shop_name} ki taraf se order (PO #{po_id}):\n{items}\n"
            f"Delivery: {supplier['lead_time']}. Bill dukaan par cash ya JazzCash. Shukriya!")


def create_po(store: Store, supplier_id: str, actor: str = "shopkeeper") -> dict:
    group = next((g for g in suggestions(store)["by_supplier"] if g["supplier"]["supplier_id"] == supplier_id), None)
    if not group:
        raise Conflict("Nothing to reorder from this supplier right now")
    pos = insights._meta_get(store, PO_KEY, [])
    po_id = max([p["po_id"] for p in pos] + [0]) + 1
    s = group["supplier"]
    with store.tx() as c:
        did = outbound.create_draft(store, c, recipient=supplier_id, recipient_kind="supplier", kind="purchase_order",
                                    body=po_text(store, s, po_id, group["lines"]), supersede=False)
    pos.append({"po_id": po_id, "supplier_id": supplier_id, "supplier_name": s["name"], "lines": group["lines"],
                "est_total_pkr": group["est_total_pkr"], "draft_id": did, "created_at": store.stamp(), "received_at": None})
    insights._meta_set(store, PO_KEY, pos)
    store.log_event("purchase_order", f"{actor} drafted PO #{po_id} to {s['name']} ({len(group['lines'])} items, "
                    f"est. {rs(group['est_total_pkr'])}) - needs approval before it is sent")
    return {"po_id": po_id, "draft_id": did, "requires_approval": True}


def receive_po(store: Store, po_id: int, actor: str = "shopkeeper") -> dict:
    pos = _pos(store)
    po = next((p for p in pos if p["po_id"] == po_id), None)
    if not po:
        raise NotFound(f"PO #{po_id} not found")
    if po["status"] == "received":
        return {"po_id": po_id, "already_received": True}
    if po["status"] != "sent":
        raise Conflict("Approve and send the purchase order before marking it received")
    added = []
    with store.tx() as c:
        for l in po["lines"]:
            if l["key"] in store.ref.catalog:
                c.execute("UPDATE stock SET quantity = quantity + ? WHERE sku=?", (l["qty"], l["key"]))
                added.append(f"+{fmt_qty(l['qty'])} {l['unit']} {l['name']}")
    raw = insights._meta_get(store, PO_KEY, [])
    for p in raw:
        if p["po_id"] == po_id:
            p["received_at"] = store.stamp()
    insights._meta_set(store, PO_KEY, raw)
    store.log_event("purchase_order", f"{actor} received PO #{po_id} - stock updated: {', '.join(added) or 'new items noted'}")
    return {"po_id": po_id, "already_received": False, "stock_added": added}


def overview(store: Store) -> dict:
    with store.read() as c:
        stock = {r["sku"]: float(r["quantity"]) for r in c.execute("SELECT sku, quantity FROM stock")}
    levels = [{"key": sku, "name": i.name_roman, "unit": i.unit, "stock": stock.get(sku, 0.0), "full": i.initial_stock,
               "pct": round(100 * stock.get(sku, 0.0) / i.initial_stock) if i.initial_stock else 0}
              for sku, i in store.ref.catalog.items()]
    return {"label": "Synthetic suppliers and quantities", "suppliers": SUPPLIERS, "stock": levels,
            "suggestions": suggestions(store), "purchase_orders": list(reversed(_pos(store)))}


def busy_week(store: Store) -> dict:
    """DEMO-ONLY: simulate a busy week so some items drop below their reorder level."""
    with store.tx() as c:
        for sku, qty in BUSY_WEEK_STOCK.items():
            c.execute("UPDATE stock SET quantity = MIN(quantity, ?) WHERE sku=?", (qty, sku))
    store.log_event("demo_seed", "Demo: simulated a busy week - some stock is now low")
    return {"ok": True}


def routes(store: Store):
    return [
        ("GET", r"/api/suppliers", lambda m, q, b: overview(store)),
        ("POST", r"/api/suppliers/po", lambda m, q, b: create_po(store, str(b.get("supplier_id", "")))),
        ("POST", r"/api/suppliers/po/(?P<id>\d+)/receive", lambda m, q, b: receive_po(store, int(m["id"]))),
        ("POST", r"/api/demo/busy-week", lambda m, q, b: busy_week(store)),
    ]
