"""Get-online kit + owner dashboard.

* Shop profile (name, photo, hours, WhatsApp number) stored in the `meta` table.
* Public storefront: profile + catalog + stock only. Never customers, orders or udhaar.
* Google Business Profile DRAFT: text the owner copies into Google's own form. Google requires the
  owner to create and verify the listing, so nothing is published automatically.
* Owner dashboard: one screen answering "what's my stock / what's overdue / am I making money?".
"""
from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import List
from urllib.parse import quote

from .config import SAMPLE_DIR
from .errors import ValidationError
from .ledger import balance
from .store import Store

PROFILE_KEY = "shop_profile"
MAX_PHOTO_CHARS = 400_000          # ~300 KB image; the browser resizes before upload
PHOTO_RE = re.compile(r"^data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+$")


def _costs() -> dict:
    return json.loads((SAMPLE_DIR / "costs.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- profile
def default_profile(store: Store) -> dict:
    return {
        "shop_name": store.ref.shop_name,
        "category": "Grocery store (kiryana)",
        "address": store.ref.mohalla,
        "whatsapp_number": "",
        "hours": "Daily 9:00 AM - 10:00 PM",
        "description": "Neighbourhood kiryana: atta, doodh, daal, chawal, anday and daily groceries. "
                       "Order on WhatsApp in Urdu, Roman Urdu or English; shared delivery saves money.",
        "photo": "",
        "synthetic": True,
        "updated_at": None,
    }


def get_profile(store: Store) -> dict:
    with store.read() as c:
        row = c.execute("SELECT value FROM meta WHERE key=?", (PROFILE_KEY,)).fetchone()
    profile = default_profile(store)
    if row:
        profile.update(json.loads(row["value"]))
    return profile


def save_profile(store: Store, data: dict) -> dict:
    p = get_profile(store)
    name = str(data.get("shop_name", p["shop_name"])).strip()
    if not 2 <= len(name) <= 80:
        raise ValidationError("Shop name must be 2-80 characters")
    number = re.sub(r"[^0-9]", "", str(data.get("whatsapp_number", p["whatsapp_number"]) or ""))
    if number and not 10 <= len(number) <= 15:
        raise ValidationError("WhatsApp number should be 10-15 digits with country code, e.g. 923001234567")
    photo = data.get("photo", p["photo"]) or ""
    if photo and (not isinstance(photo, str) or len(photo) > MAX_PHOTO_CHARS or not PHOTO_RE.fullmatch(photo)):
        raise ValidationError("Photo must be a JPEG/PNG/WebP image under about 300 KB")
    for field, limit in (("category", 80), ("address", 160), ("hours", 80), ("description", 700)):
        p[field] = str(data.get(field, p[field]) or "").strip()[:limit]
    p.update(shop_name=name, whatsapp_number=number, photo=photo, updated_at=store.stamp())
    with store.tx() as c:
        c.execute("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (PROFILE_KEY, json.dumps(p, ensure_ascii=False)))
    store.log_event("profile", f"Shop profile updated: {name}")
    return p


# --------------------------------------------------------------------------- storefront
def links(profile: dict, base_url: str) -> dict:
    order_text = f"Assalam o Alaikum {profile['shop_name']}, mujhe order karna hai: "
    wa = (f"https://wa.me/{profile['whatsapp_number']}?text={quote(order_text)}"
          if profile["whatsapp_number"] else None)
    maps_query = quote(f"{profile['shop_name']} {profile['address']}")
    return {
        "storefront_url": base_url.rstrip("/") + "/store",
        "whatsapp_order_url": wa,
        "maps_search_url": f"https://www.google.com/maps/search/?api=1&query={maps_query}",
        "google_business_create_url": "https://business.google.com/create",
    }


def storefront(store: Store, base_url: str = "") -> dict:
    """Public view: shop profile and catalog only."""
    p = get_profile(store)
    with store.read() as c:
        stock = {r["sku"]: float(r["quantity"]) for r in c.execute("SELECT sku, quantity FROM stock")}
    items = [{"name": i.name_roman, "name_en": i.name, "name_ur": i.name_ur, "unit": i.unit,
              "price_pkr": i.price_pkr, "in_stock": stock.get(i.sku, 0) >= i.step}
             for i in store.ref.catalog.values()]
    return {
        "label": "Demo storefront - synthetic shop data",
        "profile": {k: p[k] for k in ("shop_name", "category", "address", "hours", "description", "photo")},
        "has_whatsapp": bool(p["whatsapp_number"]),
        "zones": [z.name for z in store.ref.zones.values()],
        "delivery": {"private_fee_pkr": store.ref.pricing.private_trip_fee_pkr,
                     "shared_note": "Shared neighbourhood runs cost less per household"},
        "items": items,
        "links": links(p, base_url),
    }


def google_business_draft(store: Store, base_url: str = "") -> dict:
    p = get_profile(store)
    top = [i.name_roman for i in list(store.ref.catalog.values())[:8]]
    desc_en = (p["description"] or default_profile(store)["description"])[:750]
    desc_ur = (f"{p['shop_name']} - mohalle ki kiryana dukaan. Atta, doodh, daal, chawal aur rozana ka saman. "
               "WhatsApp par Urdu, Roman Urdu ya English mein order karein.")[:750]
    fields = [
        ("Business name", p["shop_name"]),
        ("Business category", "Grocery store"),
        ("Address", p["address"]),
        ("Service area", ", ".join(z.name for z in store.ref.zones.values())),
        ("Hours", p["hours"]),
        ("Phone / WhatsApp", ("+" + p["whatsapp_number"]) if p["whatsapp_number"] else "(add the shop's number)"),
        ("Website", links(p, base_url)["storefront_url"] + "  (only once the page is publicly hosted)"),
        ("Description (English)", desc_en),
        ("Description (Roman Urdu)", desc_ur),
        ("Products to list", ", ".join(top)),
    ]
    return {
        "label": "DRAFT for the owner. Google requires the owner to create and verify the listing.",
        "fields": [{"name": n, "value": v} for n, v in fields],
        "photo_checklist": ["Shop front with the sign visible", "Inside: shelves with stock",
                            "Counter / owner at work", "Logo or the WhatsApp QR poster"],
        "steps": ["Open Google Business Profile (button below) and sign in with the shop's Google account.",
                  "Paste each field from this draft.",
                  "Upload 3-4 photos from the checklist.",
                  "Complete the verification steps Google offers for your business.",
                  "Print the QR poster so walk-in customers can order on WhatsApp."],
        "create_url": links(p, base_url)["google_business_create_url"],
    }


# --------------------------------------------------------------------------- owner dashboard
def owner_dashboard(store: Store) -> dict:
    costs = _costs()
    now = store.now()
    today = now.date().isoformat()
    cost = costs["cost_pkr"]
    with store.read() as c:
        orders = c.execute("SELECT * FROM orders").fetchall()
        status_counts = {}
        for o in orders:
            status_counts[o["status"]] = status_counts.get(o["status"], 0) + 1
        chat_orders = sum(1 for o in orders if o["source_message_id"])
        today_orders = [o for o in orders if (o["created_at"] or "").startswith(today)]

        sold = [o for o in orders if o["status"] in ("confirmed", "assigned", "delivered")]
        revenue = gross = 0
        for o in sold:
            for l in c.execute("SELECT sku, quantity, line_total_pkr FROM order_lines WHERE order_id=?"
                               " AND line_total_pkr IS NOT NULL", (o["order_id"],)):
                revenue += l["line_total_pkr"]
                gross += l["line_total_pkr"] - round(l["quantity"] * cost.get(l["sku"], 0))
        delivered_value = sum(o["subtotal_pkr"] + (o["delivery_fee_pkr"] or 0) for o in orders
                              if o["status"] == "delivered")
        cash_pending = sum(o["subtotal_pkr"] + (o["delivery_fee_pkr"] or 0) for o in orders
                           if o["status"] == "assigned" and o["payment_pref"] == "cash")

        low: List[dict] = []
        for r in c.execute("SELECT sku, quantity FROM stock"):
            item = store.ref.catalog.get(r["sku"])
            if item and r["quantity"] <= item.initial_stock * costs["low_stock_fraction"]:
                low.append({"name": item.name_roman, "left": r["quantity"], "unit": item.unit})

        cutoff = (now - timedelta(days=costs["overdue_udhaar_days"])).isoformat(timespec="seconds")
        udhaar, overdue = 0, []
        for (cid,) in c.execute("SELECT DISTINCT customer_id FROM ledger_entries"):
            bal = balance(c, cid)
            if bal <= 0:
                continue
            udhaar += bal
            oldest = c.execute("SELECT MIN(created_at) FROM ledger_entries WHERE customer_id=? AND amount_pkr>0",
                               (cid,)).fetchone()[0]
            if oldest and oldest < cutoff:
                name = c.execute("SELECT display_name FROM customers WHERE customer_id=?", (cid,)).fetchone()
                overdue.append({"customer": name[0] if name else cid, "balance_pkr": bal, "since": oldest})

        savings = c.execute("SELECT COALESCE(SUM(savings_pkr),0) FROM runs").fetchone()[0]
        drafts = c.execute("SELECT COUNT(*) FROM drafts WHERE status='draft'").fetchone()[0]
        credit_waiting = c.execute("SELECT COUNT(*) FROM orders WHERE credit_status='requested'"
                                   " AND status IN ('needs_clarification','pending_review')").fetchone()[0]

    return {
        "label": "Owner dashboard - synthetic demo data. Margin uses sample cost prices (sample_data/costs.json).",
        "as_of": store.stamp(),
        "one_system": {
            "orders_captured_from_chat": chat_orders,
            "retyped_into_other_systems": 0,
            "note": "Each WhatsApp order flows into stock, delivery runs and the khata without being re-entered.",
        },
        "today": {"orders": len(today_orders), "by_status": status_counts},
        "money": {"sales_pkr": revenue, "estimated_gross_margin_pkr": gross,
                  "margin_pct": round(100 * gross / revenue, 1) if revenue else 0,
                  "delivered_value_pkr": delivered_value, "cash_with_riders_pkr": cash_pending,
                  "delivery_savings_for_customers_pkr": int(savings)},
        "stock": {"low_stock": low},
        "overdue_work": {
            "messages_awaiting_approval": drafts,
            "orders_needing_clarification": status_counts.get("needs_clarification", 0),
            "udhaar_requests_to_decide": credit_waiting,
            "confirmed_orders_without_a_run": status_counts.get("confirmed", 0),
        },
        "udhaar": {"outstanding_pkr": udhaar, "overdue_days": costs["overdue_udhaar_days"], "overdue": overdue},
    }


def routes(store: Store):
    """Route tuples appended to server.build_routes()."""
    def base(q):
        return (q.get("base") or [""])[0]
    return [
        ("GET", r"/api/profile", lambda m, q, b: get_profile(store)),
        ("POST", r"/api/profile", lambda m, q, b: save_profile(store, b)),
        ("GET", r"/api/public/storefront", lambda m, q, b: storefront(store, base(q))),
        ("GET", r"/api/profile/google-draft", lambda m, q, b: google_business_draft(store, base(q))),
        ("GET", r"/api/owner/dashboard", lambda m, q, b: owner_dashboard(store)),
    ] + _addon_routes(store)


def _addon_routes(store: Store):
    """Mohalla Pulse, khata book + reminders, receipts, suppliers, creators, payment screenshots, phone demo."""
    from . import creators, insights, khata, payproof, phone, receipts, suppliers
    return (insights.routes(store) + khata.routes(store) + receipts.routes(store) + suppliers.routes(store)
            + creators.routes(store) + payproof.routes(store) + phone.routes(store))
