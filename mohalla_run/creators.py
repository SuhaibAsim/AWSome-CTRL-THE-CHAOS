"""Mohalla Creators (Track 03: growth). Matches a shop with local micro-creators, credits promo-code orders
to the creator and shows the return on the fee.

* Creators, audiences, rate cards and codes are SYNTHETIC: invented creators, no real accounts or handles.
* Matching weighs LOCAL reach, not follower count. Only nearby viewers can order from a kiryana, so a
  9k-follower mohalla vlogger can beat a 118k cooking channel. Food stalls draw customers from across the
  city, so for them niche fit counts more and locality less.
* A collab proposal commits money. It is therefore a DRAFT message to the creator that a person must
  approve, and every proposal asks the creator to label the post as a paid partnership (#ad).
* Attribution: a WhatsApp message that contains the code (e.g. "VLOGDEAL") and arrives while the campaign
  is live is credited to the campaign. Codes use letters only, so they never clash with quantities, galis
  or times. The click-to-chat link pre-fills the code, so customers don't need to remember it.
* Return uses sample unit costs (sample_data/costs.json): gross margin of credited orders minus the fee and
  commission. Order-rate estimates are ASSUMPTIONS until a campaign has real results.
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from urllib.parse import quote

from . import insights, outbound
from .config import SAMPLE_DIR
from .errors import Conflict, NotFound, ValidationError
from .intake import intake_message
from .orders import confirm_order, get_order, rs
from .store import Store

CAMPAIGN_KEY = "creator_campaigns"
ORDER_RATE = 0.004          # ASSUMPTION: 0.4% of local viewers send an order after one post
WON = ("confirmed", "assigned", "delivered")
SHOP_TYPES: Dict[str, dict] = {
    "kiryana": {"label": "Kiryana / grocery", "local_w": 0.35, "fit_w": 0.30,
                "wants": {"staples": 1.0, "family": 1.0, "local": 1.0, "deals": 0.8, "dairy": 0.6},
                "why": "Grocery customers order from within about a kilometre, so local reach matters most."},
    "food_stall": {"label": "Food stall / dhaba", "local_w": 0.15, "fit_w": 0.50,
                   "wants": {"street_food": 1.0, "food_reviews": 1.0, "local": 1.0, "students": 0.8, "snacks": 0.6},
                   "why": "People travel across the city for good street food, so niche fit matters more than locality."},
    "bakery": {"label": "Bakery / sweets", "local_w": 0.25, "fit_w": 0.40,
               "wants": {"sweets": 1.0, "family": 0.8, "local": 1.0, "snacks": 0.8, "deals": 0.6},
               "why": "Sweets are bought locally and for occasions, so locality and niche both count."},
}
TAG_LABEL = {"staples": "daily staples", "family": "family kitchens", "local": "hyperlocal audience", "deals": "deals",
             "dairy": "dairy & eggs", "street_food": "street food", "food_reviews": "food reviews",
             "students": "students", "snacks": "snacks", "sweets": "sweets & mithai", "fresh": "fresh & healthy"}
CREATORS: List[dict] = [
    {"creator_id": "creator:vlogdeal", "name": "Gulshan Gali Vlogs", "code": "VLOGDEAL",
     "platforms": ["Instagram Reels", "TikTok"], "niche": "Mohalla vlogs & local deals", "tags": ["local", "deals"],
     "followers": 9200, "local_pct": 71, "avg_views": 6100, "engagement_pct": 9.3, "fee_pkr": 2500,
     "languages": "Roman Urdu, Punjabi", "avatar": "🎥"},
    {"creator_id": "creator:budgetbite", "name": "Budget Bite", "code": "BUDGETBITE",
     "platforms": ["TikTok"], "niche": "Budget meals for students", "tags": ["students", "deals", "snacks", "staples"],
     "followers": 34000, "local_pct": 38, "avg_views": 15000, "engagement_pct": 6.2, "fee_pkr": 3500,
     "languages": "Roman Urdu, English", "avatar": "🍜"},
    {"creator_id": "creator:meethamood", "name": "Meetha Mood", "code": "MEETHAMOOD",
     "platforms": ["Instagram Reels", "Facebook"], "niche": "Desserts, bakery & mithai", "tags": ["sweets", "family", "deals"],
     "followers": 27000, "local_pct": 33, "avg_views": 11000, "engagement_pct": 6.8, "fee_pkr": 4000,
     "languages": "Urdu", "avatar": "🍰"},
    {"creator_id": "creator:desifit", "name": "Desi Fit Ghar", "code": "DESIFIT",
     "platforms": ["Instagram Reels"], "niche": "Healthy desi eating", "tags": ["dairy", "family", "fresh"],
     "followers": 21000, "local_pct": 26, "avg_views": 8000, "engagement_pct": 5.6, "fee_pkr": 3000,
     "languages": "English, Urdu", "avatar": "🥚"},
    {"creator_id": "creator:ammiji", "name": "Ammi Ji Ki Rasoi", "code": "AMMIJI",
     "platforms": ["YouTube Shorts", "Facebook"], "niche": "Ghar ka khana recipes", "tags": ["staples", "family", "dairy"],
     "followers": 118000, "local_pct": 12, "avg_views": 26000, "engagement_pct": 4.1, "fee_pkr": 6000,
     "languages": "Urdu", "avatar": "🍲"},
    {"creator_id": "creator:khanapro", "name": "Khana Pro Reviews", "code": "KHANAPRO",
     "platforms": ["Instagram Reels", "YouTube Shorts"], "niche": "Street-food & stall reviews",
     "tags": ["food_reviews", "street_food", "snacks"],
     "followers": 52000, "local_pct": 30, "avg_views": 21000, "engagement_pct": 6.5, "fee_pkr": 6500,
     "languages": "Urdu, English", "avatar": "🌯"},
]
BY_ID = {c["creator_id"]: c for c in CREATORS}
# DEMO-ONLY: synthetic fans who saw the post. They go through the real intake in three languages.
FAN_MESSAGES = [
    "{code} ki video dekhi! 5 kilo atta aur 1 litre oil, Gali 8, kal dopahar 12 baje, cash, shared delivery theek hai",
    "Saw the reel, code {code}. 2 litre milk and 1 dozen eggs, Gali 10, tomorrow 12 pm, cash on delivery, shared",
    "{code} کوڈ۔ 2 کلو چینی اور 1 کلو چاول، سکول روڈ، کل شام 5 بجے، کیش",
]


def _costs() -> dict:
    return json.loads((SAMPLE_DIR / "costs.json").read_text(encoding="utf-8"))["cost_pkr"]


def _creator(creator_id: str) -> dict:
    cr = BY_ID.get(creator_id)
    if not cr:
        raise NotFound(f"Unknown creator {creator_id}")
    return cr


def shop_type_for(store: Store, override: Optional[str] = None) -> str:
    if override in SHOP_TYPES:
        return str(override)
    from .extras import get_profile
    cat = str(get_profile(store).get("category", "")).lower()
    if any(w in cat for w in ("food", "stall", "dhaba", "restaurant", "cafe", "kitchen")):
        return "food_stall"
    if any(w in cat for w in ("bakery", "sweet", "mithai", "dessert")):
        return "bakery"
    return "kiryana"


def estimate(cr: dict, fee: Optional[int] = None) -> dict:
    local_views = round(cr["avg_views"] * cr["local_pct"] / 100)
    orders = max(1, round(local_views * ORDER_RATE))
    fee = cr["fee_pkr"] if fee is None else fee
    return {"local_views": local_views, "est_orders": orders, "est_cost_per_order_pkr": round(fee / orders)}


def match(cr: dict, shop_type: str) -> dict:
    st = SHOP_TYPES[shop_type]
    wants = st["wants"]
    est = estimate(cr)
    overlap = [t for t in cr["tags"] if t in wants]
    best = sum(sorted(wants.values(), reverse=True)[:3])
    parts = {
        "local": min(1.0, cr["local_pct"] / 70),
        "fit": min(1.0, sum(wants[t] for t in overlap) / best),
        "engagement": min(1.0, cr["engagement_pct"] / 9),
        "cost": max(0.0, min(1.0, (450 - est["est_cost_per_order_pkr"]) / 330)),
    }
    score = round(100 * (st["local_w"] * parts["local"] + st["fit_w"] * parts["fit"]
                         + 0.15 * parts["engagement"] + 0.20 * parts["cost"]))
    reasons = [f"{cr['local_pct']}% of viewers live nearby, about {est['local_views']:,} local views per post"]
    reasons.append(f"Fits a {st['label'].lower()}: " + ", ".join(TAG_LABEL[t] for t in overlap) if overlap
                   else f"Weak fit for a {st['label'].lower()} ({cr['niche'].lower()})")
    reasons.append(f"Est. {rs(est['est_cost_per_order_pkr'])} per order ({rs(cr['fee_pkr'])} for ~{est['est_orders']} orders)")
    if cr["engagement_pct"] >= 7:
        reasons.append(f"High engagement ({cr['engagement_pct']}%)")
    verdict = "Best match" if score >= 75 else "Good fit" if score >= 55 else "Weak fit"
    return {**cr, **est, "score": score, "verdict": verdict, "reasons": reasons,
            "parts": {k: round(v * 100) for k, v in parts.items()}}


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def _campaigns(store: Store) -> List[dict]:
    raw = insights._meta_get(store, CAMPAIGN_KEY, [])
    now = store.now()
    with store.read() as c:
        for cp in raw:
            row = c.execute("SELECT status, decided_at, body FROM drafts WHERE draft_id=?", (cp["draft_id"],)).fetchone()
            ds = row["status"] if row else "discarded"
            cp["proposal"] = row["body"] if row else ""
            cp["live_at"], cp["ends_at"] = None, None
            if ds in ("approved", "sent") and row["decided_at"]:
                cp["live_at"] = row["decided_at"]
                cp["ends_at"] = (_parse(row["decided_at"]) + timedelta(days=cp["days"])).isoformat(timespec="seconds")
            if cp.get("ended_at"):
                cp["status"] = "ended"
            elif ds == "draft":
                cp["status"] = "awaiting_approval"
            elif cp["live_at"]:
                cp["status"] = "live" if now < _parse(cp["ends_at"]) else "ended"
            else:
                cp["status"] = "cancelled"
    return raw


def proposal_text(store: Store, cr: dict, fee: int, pct: float, days: int) -> str:
    commission = f" + {pct:g}% commission on delivered orders that use your code" if pct else ""
    return (f"Assalam o Alaikum {cr['name']}! {store.ref.shop_name} ({store.ref.mohalla}) "
            f"aap ke saath collab karna chahta hai.\n"
            f"• Offer: 1 post (Reel/Short) - {rs(fee)} fixed{commission}\n"
            f"• Aap ka code: {cr['code']} - customers WhatsApp order mein \"{cr['code']}\" likhein\n"
            f"• Campaign: {days} din\n"
            f"• Zaroori: post par \"Paid partnership\" ya #ad label lagayein\n"
            f"Payment post live hone ke baad. Shukriya!")


def propose(store: Store, creator_id: str, fee_pkr=None, commission_pct=None, days=None, actor: str = "shopkeeper") -> dict:
    cr = _creator(creator_id)
    busy = [cp for cp in _campaigns(store) if cp["creator_id"] == creator_id and cp["status"] in ("awaiting_approval", "live")]
    if busy:
        raise Conflict(f"{cr['name']} already has a campaign that is {busy[0]['status'].replace('_', ' ')}")
    try:
        fee = int(cr["fee_pkr"] if fee_pkr in (None, "") else fee_pkr)
        pct = float(commission_pct or 0)
        days = int(days or 14)
    except (TypeError, ValueError):
        raise ValidationError("fee_pkr, commission_pct and days must be numbers")
    if not (0 <= fee <= 500000 and 0 <= pct <= 20 and 1 <= days <= 60):
        raise ValidationError("Fee must be Rs 0-500,000, commission 0-20% and duration 1-60 days")
    raw = insights._meta_get(store, CAMPAIGN_KEY, [])
    cp_id = max([cp["campaign_id"] for cp in raw] + [0]) + 1
    with store.tx() as c:
        did = outbound.create_draft(store, c, recipient=creator_id, recipient_kind="creator", kind="creator_proposal",
                                    body=proposal_text(store, cr, fee, pct, days), supersede=False)
    raw.append({"campaign_id": cp_id, "creator_id": creator_id, "creator_name": cr["name"], "code": cr["code"],
                "fee_pkr": fee, "commission_pct": pct, "days": days, "draft_id": did, "created_at": store.stamp(),
                "ended_at": None})
    insights._meta_set(store, CAMPAIGN_KEY, raw)
    store.log_event("creator", f"{actor} drafted a collab proposal to {cr['name']} ({rs(fee)}"
                    + (f" + {pct:g}% commission" if pct else "") + f", code {cr['code']}) - needs approval before it is sent")
    return {"campaign_id": cp_id, "draft_id": did, "requires_approval": True}


def end_campaign(store: Store, campaign_id: int, actor: str = "shopkeeper") -> dict:
    cp = next((x for x in _campaigns(store) if x["campaign_id"] == campaign_id), None)
    if not cp:
        raise NotFound(f"Campaign #{campaign_id} not found")
    if cp["status"] in ("ended", "cancelled"):
        return {"campaign_id": campaign_id, "already_closed": True}
    if cp["status"] == "awaiting_approval":
        outbound.discard_draft(store, cp["draft_id"], actor=actor, note="collab proposal withdrawn")
    else:
        raw = insights._meta_get(store, CAMPAIGN_KEY, [])
        for x in raw:
            if x["campaign_id"] == campaign_id:
                x["ended_at"] = store.stamp()
        insights._meta_set(store, CAMPAIGN_KEY, raw)
    store.log_event("creator", f"{actor} closed campaign #{campaign_id} with {cp['creator_name']}")
    return {"campaign_id": campaign_id, "already_closed": False}


def results(store: Store, cp: dict) -> dict:
    """Orders credited to a campaign, read from the same inbound messages and orders the shop already has."""
    cr = BY_ID.get(cp["creator_id"], {})
    est = estimate(cr, cp["fee_pkr"]) if cr else {"est_orders": 0}
    out = {"messages": 0, "orders": [], "won": 0, "open": 0, "revenue_pkr": 0, "margin_pkr": 0,
           "new_customers": 0, "returning_customers": 0, "commission_owed_pkr": 0, "commission_pending_pkr": 0,
           "est_orders": est["est_orders"]}
    if cp.get("live_at"):
        start = _parse(cp["live_at"])
        stop = _parse(cp["ended_at"]) if cp.get("ended_at") else _parse(cp["ends_at"])
        pat = re.compile(r"(?<![A-Za-z])" + re.escape(cp["code"]) + r"(?![A-Za-z])", re.IGNORECASE)
        costs = _costs()
        delivered_rev = open_rev = 0
        with store.read() as c:
            msgs = [r for r in c.execute("SELECT customer_id, text, order_id, received_at FROM inbound_messages "
                                         "ORDER BY received_at, rowid")
                    if pat.search(r["text"]) and start <= _parse(r["received_at"]) <= stop]
            out["messages"] = len(msgs)
            for oid in sorted({r["order_id"] for r in msgs if r["order_id"]}):
                o = c.execute("SELECT * FROM orders WHERE order_id=?", (oid,)).fetchone()
                if not o or o["status"] == "cancelled":
                    continue
                first = c.execute("SELECT MIN(order_id) FROM orders WHERE customer_id=?", (o["customer_id"],)).fetchone()[0]
                cust = c.execute("SELECT display_name FROM customers WHERE customer_id=?", (o["customer_id"],)).fetchone()
                margin = 0.0
                for l in c.execute("SELECT sku, quantity, line_total_pkr FROM order_lines WHERE order_id=? "
                                   "AND line_total_pkr IS NOT NULL", (oid,)):
                    item = store.ref.catalog.get(l["sku"])
                    unit_cost = costs.get(l["sku"], round((item.price_pkr if item else 0) * 0.88))
                    margin += l["line_total_pkr"] - float(l["quantity"]) * unit_cost
                won = o["status"] in WON
                new = first == oid
                out["orders"].append({"order_id": oid, "customer": cust["display_name"] if cust else o["customer_id"],
                                      "status": o["status"], "subtotal_pkr": o["subtotal_pkr"], "new_customer": new,
                                      "margin_pkr": round(margin)})
                if won:
                    out["won"] += 1
                    out["revenue_pkr"] += o["subtotal_pkr"]
                    out["margin_pkr"] += round(margin)
                    if o["status"] == "delivered":
                        delivered_rev += o["subtotal_pkr"]
                    else:
                        open_rev += o["subtotal_pkr"]
                else:
                    out["open"] += 1
                out["new_customers" if new else "returning_customers"] += 1
        out["commission_owed_pkr"] = round(delivered_rev * cp["commission_pct"] / 100)
        out["commission_pending_pkr"] = round(open_rev * cp["commission_pct"] / 100)
    spend = (cp["fee_pkr"] if cp.get("live_at") else 0) + out["commission_owed_pkr"] + out["commission_pending_pkr"]
    out["spend_pkr"] = spend
    out["net_pkr"] = out["margin_pkr"] - spend
    out["payback_pct"] = round(100 * out["margin_pkr"] / spend) if spend else 0
    out["cost_per_new_customer_pkr"] = round(spend / out["new_customers"]) if out["new_customers"] else None
    avg_margin = out["margin_pkr"] / out["won"] if out["won"] else None
    out["avg_margin_per_order_pkr"] = round(avg_margin) if avg_margin else None
    out["break_even_orders"] = math.ceil(spend / avg_margin) if avg_margin and avg_margin > 0 else None
    return out


def wa_link(store: Store, code: str) -> Optional[str]:
    from .extras import get_profile
    digits = re.sub(r"\D", "", str(get_profile(store).get("whatsapp_number", "")))
    return f"https://wa.me/{digits}?text={quote(code + ' - mujhe order karna hai: ')}" if digits else None


def overview(store: Store, shop_type: Optional[str] = None) -> dict:
    st = shop_type_for(store, shop_type)
    camps = _campaigns(store)
    latest = {cp["creator_id"]: cp for cp in camps}
    matches = sorted((dict(match(cr, st), campaign_status=(latest.get(cr["creator_id"]) or {}).get("status"))
                      for cr in CREATORS), key=lambda m: -m["score"])
    for i, m in enumerate(matches, 1):
        m["rank"] = i
    campaigns = []
    for cp in reversed(camps):
        campaigns.append({**cp, "avatar": BY_ID.get(cp["creator_id"], {}).get("avatar", "🎬"),
                          "results": results(store, cp), "wa_link": wa_link(store, cp["code"])})
    live = [c for c in campaigns if c["status"] in ("live", "ended")]
    totals = {k: sum(c["results"][k] for c in live) for k in ("won", "open", "revenue_pkr", "margin_pkr", "spend_pkr", "new_customers")}
    return {"label": "Synthetic creator profiles: invented names, audiences and rate cards, no real accounts",
            "shop_type": st, "shop_types": {k: v["label"] for k, v in SHOP_TYPES.items()}, "why": SHOP_TYPES[st]["why"],
            "assumptions": {"order_rate_pct": ORDER_RATE * 100,
                            "note": "Order estimates assume 0.4% of local viewers order after one post. "
                                    "After the first campaign, compare against real results."},
            "matches": matches, "campaigns": campaigns, "totals": totals,
            "has_whatsapp_number": wa_link(store, "X") is not None}


def simulate_fans(store: Store, campaign_id: int) -> dict:
    """DEMO-ONLY: three synthetic fans order with the code through the real intake (Roman Urdu, English, Urdu).
    A fan who did not pick a delivery mode replies "2", like tapping the Shared button. The demo then confirms
    the orders, as the shop would after review. Deterministic message ids make the button idempotent."""
    cp = next((x for x in _campaigns(store) if x["campaign_id"] == campaign_id), None)
    if not cp:
        raise NotFound(f"Campaign #{campaign_id} not found")
    if cp["status"] != "live":
        raise Conflict("Approve the collab proposal first - only a live campaign gets traffic")
    short = cp["creator_name"]
    added, duplicates, review = [], 0, []
    for i, tpl in enumerate(FAN_MESSAGES, 1):
        cid, mid = f"demo:fan-{campaign_id}-{i}", f"creator-fan:{campaign_id}:{i}"
        res = intake_message(store, mid, cid, tpl.format(code=cp["code"]), force_new_order=True, source="demo-seed")
        if res.get("duplicate"):
            duplicates += 1
            continue
        oid = res.get("order_id")
        if not oid:
            continue
        with store.tx() as c:
            c.execute("UPDATE customers SET display_name=? WHERE customer_id=?", (f"{short} fan {i}", cid))
            row = get_order(c, oid)
        if row["status"] == "pending_review" and not row["delivery_mode"]:
            intake_message(store, mid + ":choice", cid, "2", source="demo-seed")
        with store.read() as c:
            row = get_order(c, oid)
        if row["status"] == "pending_review":
            try:
                confirm_order(store, oid, actor="demo-seed", create_draft=False)
            except Conflict:
                review.append(oid)
        else:
            review.append(oid)
        with store.tx() as c:
            c.execute("UPDATE orders SET seeded=1 WHERE order_id=?", (oid,))
            c.execute("UPDATE drafts SET status='discarded', decided_at=?, note=? WHERE order_id=? AND status='draft'",
                      (store.stamp(), "synthetic fan - no real recipient", oid))
        added.append(oid)
    store.log_event("creator", f"Demo: {len(added)} synthetic fan order(s) with code {cp['code']} credited to {short}"
                    + (f" ({duplicates} already in)" if duplicates else ""))
    return {"campaign_id": campaign_id, "added_order_ids": added, "duplicates": duplicates, "needs_review": review}


def routes(store: Store):
    return [
        ("GET", r"/api/creators", lambda m, q, b: overview(store, (q.get("shop_type") or [None])[0])),
        ("POST", r"/api/creators/propose", lambda m, q, b: propose(store, str(b.get("creator_id", "")), b.get("fee_pkr"),
                                                                    b.get("commission_pct"), b.get("days"))),
        ("POST", r"/api/creators/campaigns/(?P<id>\d+)/end", lambda m, q, b: end_campaign(store, int(m["id"]))),
        ("POST", r"/api/demo/creator-fans", lambda m, q, b: simulate_fans(store, int(b.get("campaign_id") or 0))),
    ]
