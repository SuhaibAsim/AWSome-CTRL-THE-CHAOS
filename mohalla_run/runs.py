"""Delivery runs: group confirmed orders by zone + slot, approve a run, assign a rider, deliver.

Grouping rule (MVP): only CONFIRMED, UNASSIGNED orders with delivery_mode='shared' in the same zone and the
same one-hour slot are grouped. Private orders are proposed as single-stop runs.
"""
from __future__ import annotations

import json
import re
from typing import Dict, List, Optional

from . import MANIFEST_SCHEMA_VERSION, outbound, reply_language
from .errors import Conflict, NotFound, ValidationError
from .ledger import balance, post_delivery_credit
from .manifest import get_publisher
from .orders import fmt_qty, get_lines, get_order, rs
from .pricing import compare
from .slots import slot_label, slot_label_roman
from .store import Store


def _area_sort_key(area: Optional[str]):
    m = re.fullmatch(r"Gali (\d+)", area or "")
    return (0, int(m.group(1)), "") if m else (1, 0, area or "")


def _private_pricing(store: Store) -> dict:
    fee = store.ref.pricing.private_trip_fee_pkr
    return {"households": 1, "private_fee_per_household_pkr": fee, "separate_total_pkr": fee, "run_cost_pkr": fee,
            "fee_per_household_pkr": fee, "shared_total_pkr": fee, "savings_pkr": 0,
            "rule": store.ref.pricing.as_dict(), "rule_label": store.ref.pricing.label,
            "explanation": f"Private delivery: {rs(fee)} for one household."}


# --------------------------------------------------------------------------- proposals
def list_proposals(store: Store) -> List[dict]:
    now = store.now()
    with store.read() as c:
        rows = c.execute(
            "SELECT o.*, cu.display_name AS customer_name FROM orders o JOIN customers cu USING(customer_id)"
            " WHERE o.status='confirmed' AND o.run_id IS NULL ORDER BY o.slot_start, o.zone_id, o.order_id"
        ).fetchall()
    groups: Dict[tuple, List] = {}
    for r in rows:
        key = (r["zone_id"], r["slot_start"], "shared") if r["delivery_mode"] == "shared" else (
            r["zone_id"], r["slot_start"], f"private-{r['order_id']}")
        groups.setdefault(key, []).append(r)
    proposals = []
    for (zone_id, slot, kind), members in groups.items():
        mode = "shared" if kind == "shared" else "private"
        pricing = compare(store.ref.pricing, len(members)) if mode == "shared" else _private_pricing(store)
        members = sorted(members, key=lambda r: (_area_sort_key(r["area"]), r["order_id"]))
        proposals.append({
            "proposal_id": f"{zone_id}|{slot}|{kind}",
            "zone_id": zone_id,
            "zone_name": store.ref.zone_name(zone_id),
            "slot_start": slot,
            "slot_label": slot_label(slot, now),
            "mode": mode,
            "order_ids": [r["order_id"] for r in members],
            "households": len(members),
            "stops": [{"order_id": r["order_id"], "customer_name": r["customer_name"], "area": r["area"],
                       "house": r["house"]} for r in members],
            "pricing": pricing,
        })
    proposals.sort(key=lambda p: (p["slot_start"] or "", p["zone_id"] or "", p["mode"] != "shared"))
    return proposals


# --------------------------------------------------------------------------- rider-safe projections
def rider_stop(store: Store, c, row, stop_no: int) -> dict:
    """Rider-safe: no credit status, no ledger, no payment preference - only whether to collect cash."""
    cust = c.execute("SELECT display_name FROM customers WHERE customer_id=?", (row["customer_id"],)).fetchone()
    items = []
    for l in get_lines(c, row["order_id"]):
        if l.get("line_total_pkr") is None or not l.get("sku"):
            continue
        item = store.ref.catalog[l["sku"]]
        items.append({"name": item.name_roman, "name_ur": item.name_ur, "quantity": l["quantity"], "unit": l["unit"],
                      "label": f"{fmt_qty(l['quantity'])} {l['unit']} {item.name_roman}"})
    collect = int(row["subtotal_pkr"]) + int(row["delivery_fee_pkr"] or 0) if row["payment_pref"] == "cash" else 0
    return {
        "stop_no": stop_no,
        "order_id": row["order_id"],
        "customer_name": cust["display_name"] if cust else "Customer",
        "area": row["area"],
        "house": row["house"],
        "items": items,
        "cash_to_collect_pkr": collect,
        "payment_note": f"Collect cash {rs(collect)}" if collect else "No cash to collect",
        "status": "delivered" if row["status"] == "delivered" else "pending",
        "delivered_at": row["delivered_at"],
    }


def build_manifest(store: Store, c, run_row) -> dict:
    orders = c.execute("SELECT * FROM orders WHERE run_id=?", (run_row["run_id"],)).fetchall()
    orders = sorted(orders, key=lambda r: (_area_sort_key(r["area"]), r["order_id"]))
    stops = [rider_stop(store, c, r, i + 1) for i, r in enumerate(orders)]
    rider = store.ref.riders.get(run_row["rider_id"], {})
    return {
        "schema": "mohalla-run/manifest",
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "label": "SYNTHETIC DEMO DATA - rider manifest: stops, items and cash to collect only",
        "run_id": run_row["run_id"],
        "shop": store.ref.shop_name,
        "zone_id": run_row["zone_id"],
        "zone_name": store.ref.zone_name(run_row["zone_id"]),
        "slot_start": run_row["slot_start"],
        "slot_label": slot_label(run_row["slot_start"], store.now()),
        "mode": run_row["mode"],
        "rider_id": run_row["rider_id"],
        "rider_name": rider.get("name", run_row["rider_id"]),
        "households": run_row["households"],
        "fee_per_household_pkr": run_row["fee_per_household_pkr"],
        "stops": stops,
        "cash_to_collect_total_pkr": sum(s["cash_to_collect_pkr"] for s in stops),
        "approved_at": run_row["approved_at"],
    }


def group_announcement(store: Store, run_row) -> str:
    """Customer-group view: no names, no addresses, no credit information."""
    slot = slot_label_roman(run_row["slot_start"], store.now())
    return (f"📢 {store.ref.shop_name}: shared delivery run - {store.ref.zone_name(run_row['zone_id'])}, {slot}.\n"
            f"{run_row['households']} ghar is run mein - delivery sirf {rs(run_row['fee_per_household_pkr'])}/ghar "
            f"(private {rs(store.ref.pricing.private_trip_fee_pkr)}).\n"
            "Agle shared slot ke liye order bhejein aur 'shared' likhein.")


def run_view(store: Store, c, run_row, audience: str = "shop") -> dict:
    orders = c.execute("SELECT * FROM orders WHERE run_id=?", (run_row["run_id"],)).fetchall()
    orders = sorted(orders, key=lambda r: (_area_sort_key(r["area"]), r["order_id"]))
    rider = store.ref.riders.get(run_row["rider_id"], {})
    base = {
        "run_id": run_row["run_id"],
        "zone_id": run_row["zone_id"],
        "zone_name": store.ref.zone_name(run_row["zone_id"]),
        "slot_start": run_row["slot_start"],
        "slot_label": slot_label(run_row["slot_start"], store.now()),
        "mode": run_row["mode"],
        "rider_id": run_row["rider_id"],
        "rider_name": rider.get("name", run_row["rider_id"]),
        "status": run_row["status"],
        "households": run_row["households"],
        "manifest_ref": run_row["manifest_ref"],
        "manifest_mode": run_row["manifest_mode"],
        "stops": [rider_stop(store, c, r, i + 1) for i, r in enumerate(orders)],
        "approved_at": run_row["approved_at"],
        "completed_at": run_row["completed_at"],
    }
    if audience == "rider":
        base["fee_per_household_pkr"] = run_row["fee_per_household_pkr"]
        return base
    base["pricing"] = json.loads(run_row["pricing_json"])
    base["order_ids"] = [r["order_id"] for r in orders]
    return base


def list_runs(store: Store, audience: str = "shop", rider_id: Optional[str] = None) -> List[dict]:
    with store.read() as c:
        if rider_id:
            rows = c.execute("SELECT * FROM runs WHERE rider_id=? ORDER BY slot_start, run_id", (rider_id,)).fetchall()
        else:
            rows = c.execute("SELECT * FROM runs ORDER BY run_id DESC").fetchall()
        return [run_view(store, c, r, audience) for r in rows]


# --------------------------------------------------------------------------- approval
def approve_run(store: Store, order_ids: List[int], rider_id: str, actor: str = "shopkeeper") -> dict:
    ids = []
    for oid in order_ids or []:
        try:
            oid = int(oid)
        except (TypeError, ValueError):
            raise ValidationError("order_ids must be integers")
        if oid not in ids:
            ids.append(oid)
    if not ids:
        raise ValidationError("order_ids is required")
    if rider_id not in store.ref.riders:
        raise ValidationError(f"Unknown rider {rider_id!r}")
    publisher = get_publisher(store.settings)
    with store.tx() as c:
        rows = [get_order(c, oid) for oid in ids]
        assigned = [r for r in rows if r["run_id"] is not None]
        if assigned:
            run_ids = {r["run_id"] for r in rows}
            if len(assigned) == len(rows) and len(run_ids) == 1:
                run = c.execute("SELECT * FROM runs WHERE run_id=?", (assigned[0]["run_id"],)).fetchone()
                existing = c.execute("SELECT COUNT(*) FROM orders WHERE run_id=?", (run["run_id"],)).fetchone()[0]
                if existing == len(rows):
                    return {"run": run_view(store, c, run), "already_approved": True}
            raise Conflict("Some of these orders are already assigned to a run")
        bad = [r["order_id"] for r in rows if r["status"] != "confirmed"]
        if bad:
            raise Conflict(f"Only confirmed orders can join a run (not confirmed: {bad})")
        zones = {r["zone_id"] for r in rows}
        slots = {r["slot_start"] for r in rows}
        if len(zones) != 1 or len(slots) != 1 or None in zones or None in slots:
            raise Conflict("A run can only contain orders from one zone and one time slot")
        modes = {r["delivery_mode"] for r in rows}
        if modes == {"shared"}:
            mode, pricing = "shared", compare(store.ref.pricing, len(rows))
        elif modes == {"private"} and len(rows) == 1:
            mode, pricing = "private", _private_pricing(store)
        else:
            raise Conflict("Private orders go as their own single-stop run; only shared orders are grouped")
        zone_id, slot = zones.pop(), slots.pop()
        cur = c.execute(
            "INSERT INTO runs(zone_id, slot_start, mode, rider_id, status, households, separate_total_pkr,"
            " run_cost_pkr, fee_per_household_pkr, savings_pkr, pricing_json, approved_at)"
            " VALUES (?, ?, ?, ?, 'assigned', ?, ?, ?, ?, ?, ?, ?)",
            (zone_id, slot, mode, rider_id, len(rows), pricing["separate_total_pkr"], pricing["run_cost_pkr"],
             pricing["fee_per_household_pkr"], pricing["savings_pkr"], json.dumps(pricing), store.stamp()),
        )
        run_id = int(cur.lastrowid)
        for r in rows:
            c.execute("UPDATE orders SET status='assigned', run_id=?, delivery_fee_pkr=?, updated_at=? WHERE order_id=?",
                      (run_id, pricing["fee_per_household_pkr"], store.stamp(), r["order_id"]))
        run = c.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        manifest = build_manifest(store, c, run)
        manifest_ref = publisher.publish(manifest)          # raises -> whole approval rolls back
        c.execute("UPDATE runs SET manifest_ref=?, manifest_mode=? WHERE run_id=?",
                  (manifest_ref, publisher.mode, run_id))
        run = c.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if mode == "shared":
            outbound.create_draft(store, c, recipient=f"group:zone-{zone_id}", recipient_kind="group",
                                  kind="group_announcement", body=group_announcement(store, run), run_id=run_id,
                                  supersede=False)
        rider_name = store.ref.riders[rider_id]["name"]
        store.log_event("run_approved", f"{actor} approved run #{run_id} ({len(rows)} households, "
                        f"{rs(pricing['fee_per_household_pkr'])} each, saves {rs(pricing['savings_pkr'])}) "
                        f"-> {rider_name}; manifest {manifest_ref}", run_id=run_id)
        return {"run": run_view(store, c, run), "already_approved": False, "manifest_ref": manifest_ref}


def open_manifest(store: Store, manifest_ref: str) -> dict:
    if not manifest_ref:
        raise ValidationError("ref is required")
    with store.read() as c:
        known = c.execute("SELECT 1 FROM runs WHERE manifest_ref=?", (manifest_ref,)).fetchone()
    if not known:
        raise NotFound("Unknown manifest reference")
    return get_publisher(store.settings).open(manifest_ref)


# --------------------------------------------------------------------------- delivery
def mark_delivered(store: Store, order_id: int, rider_id: Optional[str] = None) -> dict:
    with store.tx() as c:
        row = get_order(c, order_id)
        if row["status"] == "delivered":
            store.log_event("delivery_duplicate", f"Repeated 'delivered' for order #{order_id} ignored "
                            "(no new ledger entry)", order_id=order_id)
            return {"order_id": order_id, "already_delivered": True, "ledger_entry_posted": False,
                    "note": "Already delivered - nothing changed, no duplicate charge."}
        if row["status"] != "assigned" or row["run_id"] is None:
            raise Conflict(f"Order {order_id} is {row['status']}, not out for delivery")
        run = c.execute("SELECT * FROM runs WHERE run_id=?", (row["run_id"],)).fetchone()
        if rider_id and run["rider_id"] != rider_id:
            raise Conflict("This stop belongs to another rider's run")
        c.execute("UPDATE orders SET status='delivered', delivered_at=?, updated_at=? WHERE order_id=?",
                  (store.stamp(), store.stamp(), order_id))
        posted_id = None
        if row["credit_status"] == "approved" and row["payment_pref"] == "udhaar":
            posted_id = post_delivery_credit(store, c, get_order(c, order_id))
            if posted_id:
                bal = balance(c, row["customer_id"])
                amount = int(row["subtotal_pkr"]) + int(row["delivery_fee_pkr"] or 0)
                if reply_language.prefers_english(c, row["customer_id"]):
                    message = (f"Order #{order_id} was delivered. We added {rs(amount)} to your balance. "
                               f"Your balance is {rs(bal)}. Thank you!")
                else:
                    message = (f"Order #{order_id} deliver ho gaya. {rs(amount)} aap ke khata mein likh diye. "
                               f"Khata balance: {rs(bal)}. Shukriya!")
                outbound.create_draft(
                    store, c, recipient=row["customer_id"], recipient_kind="customer", kind="khata_update",
                    body=message,
                    order_id=order_id, supersede=False,
                )
        remaining = c.execute("SELECT COUNT(*) FROM orders WHERE run_id=? AND status != 'delivered'",
                              (row["run_id"],)).fetchone()[0]
        if remaining == 0:
            c.execute("UPDATE runs SET status='completed', completed_at=? WHERE run_id=?",
                      (store.stamp(), row["run_id"]))
        store.log_event("delivered", f"Order #{order_id} delivered" + (" - udhaar entry posted to khata"
                                                                       if posted_id else ""), order_id=order_id)
        return {"order_id": order_id, "already_delivered": False, "ledger_entry_posted": bool(posted_id),
                "run_completed": remaining == 0}
