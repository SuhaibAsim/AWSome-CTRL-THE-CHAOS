"""Mohalla Pulse: anonymous demand insights across many shops.

DEMO: the network history is SYNTHETIC. It is generated deterministically (fixed seed) for 24 demo
shops in 4 areas. Brand names are real products; the sales numbers are invented. This shop can opt in to add its own anonymous weekly totals.

Privacy rules (enforced in code):
* What leaves a shop: ISO week, area bucket, product code, units. Never customers, prices, order ids,
  udhaar, times finer than a week, or a shop identifier in the payload.
* An item is shown only when at least K_MIN shops sell it, and never per shop.
* Contributing is opt-in and the owner sees the exact payload before it is shared.
"""
from __future__ import annotations

import json
import random
from uuid import uuid4
from datetime import timedelta
from typing import Dict, List

from .config import SAMPLE_DIR
from .errors import Conflict, ValidationError
from .manifest import get_publisher
from .store import Store

K_MIN = 5
WEEKS = 8
AREAS = ["Gulshan Colony", "Model Town", "Saddar", "Satellite Town"]

# key, display name, category, base units / shop / week, weekly trend factor, est. margin per unit (Rs), our SKU
PRODUCTS = [
    ("COLA_NEXT_1_5L", "Cola Next 1.5 L", "Soft drinks", 28, 1.06, 22, None),
    ("COKE_1_5L", "Coca-Cola 1.5 L", "Soft drinks", 34, 1.012, 22, "COKE_1_5L"),
    ("SPRITE_1_5L", "Sprite 1.5 L", "Soft drinks", 24, 1.02, 22, "SPRITE_1_5L"),
    ("KURKURE", "Kurkure Chutney Chaska", "Snacks", 30, 1.03, 8, "KURKURE"),
    ("NOODLES", "Knorr Noodles", "Snacks", 20, 1.075, 12, None),
    ("CHIPS", "Lay's Classic (large)", "Snacks", 26, 1.02, 15, None),
    ("WATER_1_5L", "Nestle Pure Life 1.5 L", "Beverages", 30, 0.965, 18, None),
    ("TETRA_MILK", "Olper's Milk 1 L", "Dairy", 27, 1.03, 20, None),
    ("DETERGENT", "Surf Excel 1 kg", "Household", 12, 1.0, 45, None),
    ("BISCUITS", "Peek Freans Sooper (family pack)", "Snacks", 24, 1.04, 14, None),
    ("ENERGY", "Sting 500 ml", "Soft drinks", 9, 1.12, 25, None),
    ("MASALA", "Shan Biryani Masala", "Spices", 14, 1.05, 18, None),
    ("TEA_BAGS", "Lipton Yellow Label (100 bags)", "Beverages", 8, 1.01, 40, None),
    ("SHAMPOO", "Sunsilk sachets (strip)", "Personal care", 16, 1.0, 10, None),
    ("KETCHUP", "National Ketchup 800 g", "Pantry", 7, 1.06, 35, None),
    ("NIMCO", "Nimco mix 200 g", "Snacks", 13, 1.08, 16, None),
    ("ATTA", "Atta (kg)", "Staples", 40, 1.0, 15, "ATTA"),
    ("DOODH", "Doodh (litre)", "Dairy", 45, 1.0, 25, "DOODH"),
    ("CHEENI", "Cheeni (kg)", "Staples", 25, 0.99, 15, "CHEENI"),
    ("CHAWAL", "Chawal (kg)", "Staples", 18, 1.0, 40, "CHAWAL"),
    ("ANDAY", "Anday (dozen)", "Dairy", 16, 1.02, 40, "ANDAY"),
    ("BREAD", "Double roti", "Bakery", 21, 1.0, 20, "BREAD"),
    ("OIL", "Cooking oil (litre)", "Staples", 12, 0.98, 45, "OIL"),
    ("DAHI", "Dahi (kg)", "Dairy", 15, 1.01, 30, "DAHI"),
]


def _network(seed: int = 2026):
    """Synthetic, deterministic sales history: 24 shops x 8 weeks."""
    rng = random.Random(seed)
    shops = []
    for i in range(24):
        stock = set()
        for key, _n, _c, base, _t, _m, sku in PRODUCTS:
            p = 0.97 if sku else 0.45 if key == "ENERGY" else 0.9 if base >= 20 else 0.68
            if rng.random() < p:
                stock.add(key)
        shops.append({"id": f"S{i:02d}", "area": AREAS[i % 4], "size": rng.uniform(0.6, 1.5), "stock": stock})
    sales: Dict[tuple, List[int]] = {}
    for s in shops:
        for key, _n, _c, base, trend, _m, _sku in PRODUCTS:
            if key in s["stock"]:
                sales[(s["id"], key)] = [max(0, round(base * s["size"] * trend ** w * rng.uniform(0.85, 1.15)))
                                         for w in range(WEEKS)]
    return shops, sales


def _meta_get(store: Store, key: str, default):
    with store.read() as c:
        row = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def _meta_set(store: Store, key: str, value) -> None:
    with store.tx() as c:
        c.execute("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value, ensure_ascii=False)))


def pulse(store: Store) -> dict:
    shops, sales = _network()
    our = set(store.ref.catalog)
    wishlist = set(_meta_get(store, "pulse_wishlist", []))
    items = []
    for key, name, cat, _b, _t, margin, sku in PRODUCTS:
        sellers = [s for s in shops if key in s["stock"]]
        if len(sellers) < K_MIN:
            continue
        weekly = [round(sum(sales[(s["id"], key)][w] for s in sellers) / len(sellers), 1) for w in range(WEEKS)]
        prev, last = sum(weekly[:4]), sum(weekly[4:])
        items.append({
            "key": key, "name": name, "category": cat,
            "shops_selling": len(sellers), "penetration_pct": round(100 * len(sellers) / len(shops)),
            "units_per_shop_week": weekly[-1], "trend_pct": round(100 * (last - prev) / prev) if prev else 0,
            "sparkline": weekly, "margin_per_unit_pkr": margin,
            "in_your_catalog": bool(sku and sku in our), "on_reorder_list": key in wishlist,
        })
    top = sorted(items, key=lambda x: -x["units_per_shop_week"])[:8]
    rising = sorted(items, key=lambda x: -x["trend_pct"])[:4]
    recs = []
    for x in items:
        if x["in_your_catalog"]:
            continue
        est_units = round(x["units_per_shop_week"])
        recs.append({**x, "est_units_week": est_units, "est_margin_week_pkr": est_units * x["margin_per_unit_pkr"],
                     "why": f"{x['penetration_pct']}% of shops in the network stock it · "
                            f"{x['trend_pct']:+d}% over the last 4 weeks"})
    recs.sort(key=lambda r: -(r["est_margin_week_pkr"] * (1 + max(r["trend_pct"], 0) / 100)))
    contributions = _meta_get(store, "pulse_contributions", [])
    return {
        "label": "Synthetic network data (24 demo shops, 8 weeks) - demo of Mohalla Pulse",
        "network": {"shops": len(shops), "areas": len(AREAS), "weeks": WEEKS, "products": len(items), "k_min": K_MIN},
        "top_items": top, "rising": rising, "recommendations": recs[:4],
        "you": {"opted_in": bool(_meta_get(store, "pulse_opt_in", False)), "contributions": contributions[-3:],
                "stocked_in_network": sum(1 for x in items if x["in_your_catalog"])},
        "privacy": [
            "Only weekly totals per product leave the shop: week, area, product code, units.",
            "No customer names, phone numbers, prices, order ids or udhaar - ever.",
            f"An item is shown only if at least {K_MIN} shops sell it; never per shop.",
            "Sharing is opt-in and the owner sees the exact payload first.",
        ],
    }


def contribution_preview(store: Store) -> dict:
    """Exactly what this shop would share for the current ISO week."""
    now = store.now()
    year, week, _ = now.isocalendar()
    start = (now - timedelta(days=now.weekday())).date().isoformat()
    units: Dict[str, float] = {}
    with store.read() as c:
        rows = c.execute(
            "SELECT l.sku, l.quantity FROM order_lines l JOIN orders o USING(order_id) WHERE o.status IN"
            " ('confirmed','assigned','delivered') AND l.line_total_pkr IS NOT NULL AND o.created_at >= ?",
            (start,)).fetchall()
    for r in rows:
        units[r["sku"]] = units.get(r["sku"], 0) + float(r["quantity"])
    return {
        "schema": "mohalla-pulse/contribution", "schema_version": "1.0",
        "week": f"{year}-W{week:02d}", "area_bucket": store.ref.mohalla,
        "items": [{"product": k, "units": round(v, 2)} for k, v in sorted(units.items())],
    }


def contribute(store: Store, opt_in: bool = True, preview=None) -> dict:
    if not opt_in:
        _meta_set(store, "pulse_opt_in", False)
        return {"opted_in": False}
    payload = contribution_preview(store)
    if preview != payload:
        raise Conflict("The weekly totals changed or were not reviewed. Refresh the preview and try again.")
    stored = "local"
    if store.settings.manifest_publisher == "s3":
        try:
            pub = get_publisher(store.settings)
            key = f"{pub.prefix}network/{payload['week']}/{uuid4().hex}.json"
            pub.client.put_object(Bucket=pub.bucket, Key=key, Body=json.dumps(payload).encode("utf-8"),
                                  ContentType="application/json", ServerSideEncryption="AES256")
            stored = f"s3://{pub.bucket}/{key}"
        except Exception as exc:  # keep the demo going; say what happened
            stored = f"local (S3 upload failed: {type(exc).__name__})"
    entry = {"week": payload["week"], "items": len(payload["items"]), "stored": stored, "at": store.stamp()}
    history = _meta_get(store, "pulse_contributions", [])
    history = [h for h in history if h["week"] != payload["week"]] + [entry]
    _meta_set(store, "pulse_last_contribution_payload", payload)
    _meta_set(store, "pulse_contributions", history[-12:])
    _meta_set(store, "pulse_opt_in", True)
    store.log_event("pulse", f"Shared anonymous weekly totals with Mohalla Pulse ({entry['items']} products) -> {stored}")
    return {"opted_in": True, "payload": payload, "stored": stored}


def toggle_reorder(store: Store, key: str) -> dict:
    if key not in {p[0] for p in PRODUCTS}:
        raise ValidationError("Unknown product")
    wl = set(_meta_get(store, "pulse_wishlist", []))
    wl.symmetric_difference_update({key})
    _meta_set(store, "pulse_wishlist", sorted(wl))
    return {"key": key, "on_reorder_list": key in wl}


def routes(store: Store):
    return [
        ("GET", r"/api/pulse", lambda m, q, b: pulse(store)),
        ("GET", r"/api/pulse/preview", lambda m, q, b: contribution_preview(store)),
        ("POST", r"/api/pulse/contribute", lambda m, q, b: contribute(store, b.get("opt_in") is True, b.get("preview"))),
        ("POST", r"/api/pulse/reorder", lambda m, q, b: toggle_reorder(store, str(b.get("key", "")))),
    ]
