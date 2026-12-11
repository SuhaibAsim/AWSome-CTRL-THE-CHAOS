"""Orders: evaluation against catalog data, merging customer replies, shopkeeper actions.

All prices, stock checks and totals are computed here from catalog data - never from message text.
"""
from __future__ import annotations

import json
from datetime import timedelta
from typing import List, Optional, Tuple

from . import outbound, reply_language
from .errors import Conflict, NotFound, ValidationError
from .parser import ParseResult, convert_quantity
from .pricing import compare, round_rupees, shared_fee_per_household
from .slots import resolve_slot, slot_label, slot_label_roman
from .store import Store

OPEN_STATUSES = ("needs_clarification", "pending_review")
PAYMENT_LABEL = {"cash": "Cash on delivery", "digital": "JazzCash / Easypaisa", "udhaar": "Udhaar (credit)"}


def fmt_qty(q: Optional[float]) -> str:
    return "?" if q is None else ("%g" % round(float(q), 3))


def rs(amount: Optional[int]) -> str:
    return "Rs ?" if amount is None else f"Rs {int(amount):,}"


def _is_multiple(qty: float, step: float) -> bool:
    if step <= 0:
        return True
    ratio = qty / step
    return abs(ratio - round(ratio)) < 1e-6


def _c(code: str, field: str, message: str, ask: str, **extra) -> dict:
    d = {"code": code, "field": field, "message": message, "ask": ask}
    d.update(extra)
    return d


def new_meta() -> dict:
    return {
        "slot_request": {"day_offset": None, "hour": None, "minute": 0, "asap": False, "time_note": None},
        "slot_issue": "missing_time",
        "slot_notes": [],
        "payment_conflict": [],
        "area_source": None,
    }


# --------------------------------------------------------------------------- reads
def get_order(c, order_id: int):
    row = c.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
    if not row:
        raise NotFound(f"Order {order_id} not found")
    return row


def get_lines(c, order_id: int) -> List[dict]:
    rows = c.execute("SELECT * FROM order_lines WHERE order_id=? ORDER BY position", (order_id,)).fetchall()
    out = []
    for r in rows:
        out.append({
            "position": r["position"], "sku": r["sku"], "raw": r["raw"], "quantity": r["quantity"], "unit": r["unit"],
            "issue": r["issue"], "candidates": json.loads(r["candidates_json"] or "[]"),
            "said_quantity": r["said_quantity"], "said_unit": r["said_unit"],
            "unit_price_pkr": r["unit_price_pkr"], "line_total_pkr": r["line_total_pkr"],
        })
    return out


def open_order_for(store: Store, c, customer_id: str):
    cutoff = (store.now() - timedelta(hours=24)).isoformat(timespec="seconds")
    return c.execute(
        "SELECT * FROM orders WHERE customer_id=? AND status IN ('needs_clarification','pending_review')"
        " AND updated_at >= ? ORDER BY order_id DESC LIMIT 1",
        (customer_id, cutoff),
    ).fetchone()


def ensure_customer(store: Store, c, customer_id: str):
    row = c.execute("SELECT * FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
    if row:
        return row
    if customer_id.startswith("demo:"):
        name = customer_id.split(":", 1)[1].replace("-", " ").title() + " (demo)"
    else:
        name = f"Customer ...{customer_id[-4:]}"
    c.execute("INSERT INTO customers(customer_id, display_name, saved_area, synthetic, created_at) VALUES (?,?,?,?,?)",
              (customer_id, name, None, 1 if customer_id.startswith("demo:") else 0, store.stamp()))
    return c.execute("SELECT * FROM customers WHERE customer_id=?", (customer_id,)).fetchone()


# --------------------------------------------------------------------------- merge parse into order
def _line_from_parsed(pl) -> dict:
    return {"position": 0, "sku": pl.sku, "raw": pl.raw, "quantity": pl.quantity, "unit": pl.unit,
            "issue": pl.issue, "candidates": list(pl.candidates), "said_quantity": pl.said_quantity,
            "said_unit": pl.said_unit, "unit_price_pkr": None, "line_total_pkr": None}


def apply_parse(store: Store, order: dict, lines: List[dict], meta: dict, parse: ParseResult, customer,
                is_new: bool) -> List[str]:
    """Merge a parse (new order or a reply) into order fields/lines/meta in place. Returns changed fields."""
    ref = store.ref
    changes: List[str] = []

    for pl in parse.lines:
        if pl.sku:
            amb = next((l for l in lines if l["issue"] == "ambiguous" and pl.sku in l["candidates"]), None)
            if amb:
                item = ref.catalog[pl.sku]
                if pl.quantity is None and amb["said_quantity"] is not None:
                    qty, issue = convert_quantity(amb["said_quantity"], amb["said_unit"], item)
                else:
                    qty, issue = pl.quantity, pl.issue
                amb.update(sku=pl.sku, quantity=qty, unit=item.unit, issue=issue, candidates=[],
                           raw=f"{amb['raw']} -> {item.name_roman}")
                changes.append("items")
                continue
            existing = next((l for l in lines if l["sku"] == pl.sku), None)
            if existing:
                if pl.issue != "missing_quantity":
                    existing.update(quantity=pl.quantity, issue=pl.issue, said_quantity=pl.said_quantity,
                                    said_unit=pl.said_unit, raw=pl.raw)
                    changes.append("items")
            else:
                lines.append(_line_from_parsed(pl))
                changes.append("items")
        elif pl.issue == "ambiguous":
            if not any(l["issue"] == "ambiguous" and l["candidates"] == list(pl.candidates) for l in lines):
                lines.append(_line_from_parsed(pl))
                changes.append("items")
        elif pl.issue == "unknown_item":
            if not any(l["raw"] == pl.raw for l in lines):
                lines.append(_line_from_parsed(pl))
                changes.append("items")

    for value, unit in parse.bare_quantities:
        target = next((l for l in lines if l["sku"] and l["issue"] in ("missing_quantity", "unit_mismatch",
                                                                        "bad_quantity")), None)
        if target:
            qty, issue = convert_quantity(value, unit, ref.catalog[target["sku"]])
            target.update(quantity=qty, issue=issue, said_quantity=value, said_unit=unit)
            changes.append("items")
            continue
        amb = next((l for l in lines if l["issue"] == "ambiguous" and l["said_quantity"] is None), None)
        if amb:
            amb.update(said_quantity=value, said_unit=unit)
            changes.append("items")

    for i, l in enumerate(lines):
        l["position"] = i

    if parse.area:
        order["area"] = parse.area
        order["zone_id"] = ref.zone_for_area(parse.area)
        meta["area_source"] = "message"
        changes.append("area")
    elif is_new and not order.get("area") and customer is not None and customer["saved_area"]:
        order["area"] = customer["saved_area"]
        order["zone_id"] = ref.zone_for_area(customer["saved_area"])
        meta["area_source"] = "saved"
    if parse.house:
        order["house"] = parse.house

    req = meta["slot_request"]
    touched = False
    if parse.hour is not None:
        req.update(hour=parse.hour, minute=parse.minute, asap=False, time_note=parse.time_note)
        touched = True
    elif parse.asap:
        req.update(hour=None, minute=0, asap=True, time_note=None)
        touched = True
    if parse.day_offset is not None:
        req["day_offset"] = parse.day_offset
        touched = True
    if touched:
        key, notes, issue = resolve_slot(ref, store.now(), req["day_offset"], req["hour"], req["minute"], req["asap"])
        order["slot_start"] = key
        meta["slot_issue"] = issue
        meta["slot_notes"] = notes + ([req["time_note"]] if req.get("time_note") else [])
        changes.append("slot")

    if parse.payment_conflict:
        meta["payment_conflict"] = list(parse.payment_conflict)
        order["payment_pref"] = None
        changes.append("payment")
    elif parse.payment:
        meta["payment_conflict"] = []
        order["payment_pref"] = parse.payment
        if parse.payment == "udhaar":
            if order.get("credit_status") in (None, "none", "declined"):
                order["credit_status"] = "requested"
        else:
            order["credit_status"] = "none"
        changes.append("payment")

    if parse.delivery_mode:
        order["delivery_mode"] = parse.delivery_mode
        changes.append("delivery_mode")
    elif parse.choice_number in (1, 2):
        order["delivery_mode"] = "private" if parse.choice_number == 1 else "shared"
        changes.append("delivery_mode")
    return changes


# --------------------------------------------------------------------------- evaluation
def evaluate(store: Store, c, order: dict, lines: List[dict], meta: dict, check_stock: bool = True
             ) -> Tuple[str, List[dict], List[str], int]:
    """Validate against catalog + stock, price every line from catalog data. Returns (status, clar, notes, subtotal)."""
    ref = store.ref
    clar: List[dict] = []
    notes: List[str] = []
    subtotal = 0
    for l in lines:
        l["unit_price_pkr"] = None
        l["line_total_pkr"] = None
        issue = l.get("issue")
        if issue == "unknown_item":
            notes.append(f"Not in catalog: '{l['raw']}' (skipped)")
            continue
        if issue == "ambiguous":
            names = [ref.catalog[s].name_roman for s in l["candidates"] if s in ref.catalog]
            clar.append(_c("ambiguous_item", "items", f"Which item for '{l['raw']}': {' or '.join(names)}?",
                           f"'{l['raw']}' se kaun si murad hai: {' ya '.join(names)}?", candidates=l["candidates"]))
            continue
        item = ref.catalog.get(l.get("sku") or "")
        if item is None:
            continue
        if issue in ("missing_quantity", "bad_quantity") or l.get("quantity") is None:
            clar.append(_c("missing_quantity", "quantity", f"How much {item.name}? (sold per {item.unit})",
                           f"{item.name_roman} kitna chahiye? ({item.unit} ke hisaab se)", sku=item.sku))
            continue
        if issue == "unit_mismatch":
            clar.append(_c("unit_mismatch", "quantity", f"{item.name} is sold per {item.unit} - how many?",
                           f"{item.name_roman} {item.unit} ke hisaab se milta hai - kitna chahiye?", sku=item.sku))
            continue
        qty = float(l["quantity"])
        if not _is_multiple(qty, item.step):
            clar.append(_c("bad_step", "quantity", f"{item.name} is sold in steps of {fmt_qty(item.step)} {item.unit}",
                           f"{item.name_roman} {fmt_qty(item.step)} {item.unit} ke hisaab se milta hai - kitna chahiye?",
                           sku=item.sku))
            continue
        if qty > 100:
            clar.append(_c("too_large", "quantity", f"{fmt_qty(qty)} {item.unit} {item.name} looks too large",
                           f"{fmt_qty(qty)} {item.unit} {item.name_roman}? Dobara confirm kar dein", sku=item.sku))
            continue
        if check_stock:
            st = c.execute("SELECT quantity FROM stock WHERE sku=?", (item.sku,)).fetchone()
            avail = float(st["quantity"]) if st else 0.0
            if qty > avail + 1e-9:
                clar.append(_c("out_of_stock", "stock", f"Only {fmt_qty(avail)} {item.unit} {item.name} in stock",
                               f"{item.name_roman} abhi sirf {fmt_qty(avail)} {item.unit} available hai - kitna bhej dein?",
                               sku=item.sku, available=avail))
                continue
        l["unit_price_pkr"] = item.price_pkr
        l["line_total_pkr"] = round_rupees(qty * item.price_pkr)
        subtotal += l["line_total_pkr"]

    if not any(l.get("issue") != "unknown_item" for l in lines):
        clar.insert(0, _c("no_items", "items", "No catalog items recognised",
                          "Order mein kya chahiye? Misal: 2 kilo atta, 1 litre doodh"))

    areas = ref.served_areas_text()
    if not order.get("area"):
        clar.append(_c("missing_area", "area", "Which gali / area?", f"Delivery kis gali mein karni hai? ({areas})"))
    elif not order.get("zone_id"):
        clar.append(_c("unknown_area", "area", f"{order['area']} is outside the delivery zones",
                       f"{order['area']} hamare delivery area mein nahi. Hum {areas} mein deliver karte hain."))

    slot_issue = meta.get("slot_issue")
    first, last = ref.first_slot_hour, ref.last_slot_hour
    hours = f"subah {first} se raat {(last + 1) % 12 or 12} baje tak"
    if slot_issue == "missing_time" or (slot_issue is None and not order.get("slot_start")):
        day = meta["slot_request"].get("day_offset")
        prefix = {1: "Kal ", 2: "Parson "}.get(day, "")
        clar.append(_c("missing_time", "slot", "What time should it be delivered?",
                       f"{prefix}kis waqt delivery chahiye? ({hours})"))
    elif slot_issue == "outside_hours":
        clar.append(_c("outside_hours", "slot", f"Requested time is outside delivery hours ({first}:00-{last + 1}:00)",
                       f"Delivery {hours} hoti hai - koi aur waqt bata dein"))
    elif slot_issue == "time_passed":
        clar.append(_c("time_passed", "slot", "Requested time has already passed",
                       "Yeh waqt guzar chuka hai - koi aur waqt bata dein"))
    notes.extend(meta.get("slot_notes", []))

    if meta.get("payment_conflict"):
        opts = " or ".join(PAYMENT_LABEL.get(p, p) for p in meta["payment_conflict"])
        clar.append(_c("payment_conflict", "payment", f"Payment unclear: {opts}?",
                       "Payment kaise karein ge - cash, JazzCash/Easypaisa ya udhaar?"))
    elif not order.get("payment_pref"):
        clar.append(_c("missing_payment", "payment", "How will they pay?",
                       "Payment kaise karein ge - cash, JazzCash/Easypaisa ya udhaar?"))
    if meta.get("area_source") == "saved":
        notes.append(f"Area taken from the customer's saved address: {order['area']}")

    status = "needs_clarification" if clar else "pending_review"
    return status, clar, notes, subtotal


def save_order(store: Store, c, order_id: int, order: dict, lines: List[dict], meta: dict, status: str,
               clar: List[dict], notes: List[str], subtotal: int, parser_name: Optional[str] = None) -> None:
    meta = dict(meta)
    meta["notes"] = notes
    c.execute(
        "UPDATE orders SET status=?, area=?, zone_id=?, house=?, slot_start=?, payment_pref=?, credit_status=?,"
        " delivery_mode=?, subtotal_pkr=?, clarifications_json=?, meta_json=?, parser=COALESCE(?, parser),"
        " updated_at=? WHERE order_id=?",
        (status, order.get("area"), order.get("zone_id"), order.get("house"), order.get("slot_start"),
         order.get("payment_pref"), order.get("credit_status") or "none", order.get("delivery_mode"), subtotal,
         json.dumps(clar, ensure_ascii=False), json.dumps(meta, ensure_ascii=False), parser_name, store.stamp(),
         order_id),
    )
    c.execute("DELETE FROM order_lines WHERE order_id=?", (order_id,))
    for i, l in enumerate(lines):
        c.execute(
            "INSERT INTO order_lines(order_id, position, sku, raw, quantity, unit, issue, candidates_json,"
            " said_quantity, said_unit, unit_price_pkr, line_total_pkr) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (order_id, i, l.get("sku"), l.get("raw"), l.get("quantity"), l.get("unit"), l.get("issue"),
             json.dumps(l.get("candidates") or []), l.get("said_quantity"), l.get("said_unit"),
             l.get("unit_price_pkr"), l.get("line_total_pkr")),
        )


def order_fields(row) -> dict:
    return {k: row[k] for k in ("area", "zone_id", "house", "slot_start", "payment_pref", "credit_status",
                                "delivery_mode")}


def create_order(store: Store, c, customer_id: str, message_id: str, parse: ParseResult, customer) -> int:
    now = store.stamp()
    cur = c.execute(
        "INSERT INTO orders(customer_id, status, source_message_id, created_at, updated_at, parser, meta_json)"
        " VALUES (?, 'needs_clarification', ?, ?, ?, ?, ?)",
        (customer_id, message_id, now, now, parse.parser, json.dumps(new_meta())),
    )
    order_id = int(cur.lastrowid)
    order = {"credit_status": "none"}
    lines: List[dict] = []
    meta = new_meta()
    apply_parse(store, order, lines, meta, parse, customer, is_new=True)
    status, clar, notes, subtotal = evaluate(store, c, order, lines, meta)
    save_order(store, c, order_id, order, lines, meta, status, clar, notes, subtotal, parse.parser)
    return order_id


def update_order_from_parse(store: Store, c, row, parse: ParseResult, customer) -> List[str]:
    order = order_fields(row)
    lines = get_lines(c, row["order_id"])
    meta = json.loads(row["meta_json"] or "{}") or new_meta()
    changes = apply_parse(store, order, lines, meta, parse, customer, is_new=False)
    status, clar, notes, subtotal = evaluate(store, c, order, lines, meta)
    save_order(store, c, row["order_id"], order, lines, meta, status, clar, notes, subtotal, parse.parser)
    return changes


def reevaluate(store: Store, c, order_id: int) -> None:
    row = get_order(c, order_id)
    if row["status"] not in OPEN_STATUSES:
        return
    order = order_fields(row)
    lines = get_lines(c, order_id)
    meta = json.loads(row["meta_json"] or "{}") or new_meta()
    status, clar, notes, subtotal = evaluate(store, c, order, lines, meta)
    save_order(store, c, order_id, order, lines, meta, status, clar, notes, subtotal)


# --------------------------------------------------------------------------- views
def shared_estimate(store: Store, c, row) -> Optional[dict]:
    if not row["zone_id"] or not row["slot_start"]:
        return None
    others = c.execute(
        "SELECT COUNT(*) FROM orders WHERE zone_id=? AND slot_start=? AND delivery_mode='shared'"
        " AND status IN ('pending_review','confirmed') AND order_id != ?",
        (row["zone_id"], row["slot_start"], row["order_id"]),
    ).fetchone()[0]
    rule = store.ref.pricing
    n = others + 1
    return {
        "households_if_joined": n,
        "fee_now_pkr": shared_fee_per_household(rule, n),
        "fee_at_3_pkr": shared_fee_per_household(rule, max(3, n)),
        "private_fee_pkr": rule.private_trip_fee_pkr,
        "comparison": compare(rule, n),
    }


def order_view(store: Store, c, row) -> dict:
    """Shop (staff) view. Contains credit details - never send this to riders or customer groups."""
    ref = store.ref
    now = store.now()
    lines = get_lines(c, row["order_id"])
    meta = json.loads(row["meta_json"] or "{}")
    cust = c.execute("SELECT * FROM customers WHERE customer_id=?", (row["customer_id"],)).fetchone()
    est = shared_estimate(store, c, row)
    fee = row["delivery_fee_pkr"]
    fee_final = fee is not None
    if fee is None:
        if row["delivery_mode"] == "private":
            fee = ref.pricing.private_trip_fee_pkr
        elif row["delivery_mode"] == "shared" and est:
            fee = est["fee_now_pkr"]
    blockers = []
    if row["status"] == "needs_clarification":
        blockers.append("Waiting for the customer to clarify")
    if row["status"] == "pending_review":
        if not row["delivery_mode"]:
            blockers.append("Customer has not chosen private or shared delivery")
        if row["credit_status"] == "requested":
            blockers.append("Approve or decline the udhaar request first")
    out_lines = []
    for l in lines:
        item = ref.catalog.get(l["sku"] or "")
        out_lines.append({
            **l,
            "name": item.name if item else None,
            "name_roman": item.name_roman if item else None,
            "name_ur": item.name_ur if item else None,
            "candidate_names": [ref.catalog[s].name_roman for s in l["candidates"] if s in ref.catalog],
        })
    return {
        "order_id": row["order_id"],
        "customer_id": row["customer_id"],
        "customer_name": cust["display_name"] if cust else row["customer_id"],
        "status": row["status"],
        "source_message_id": row["source_message_id"],
        "parser": row["parser"],
        "lines": out_lines,
        "subtotal_pkr": row["subtotal_pkr"],
        "area": row["area"],
        "house": row["house"],
        "zone_id": row["zone_id"],
        "zone_name": ref.zone_name(row["zone_id"]),
        "slot_start": row["slot_start"],
        "slot_label": slot_label(row["slot_start"], now),
        "payment_pref": row["payment_pref"],
        "payment_label": PAYMENT_LABEL.get(row["payment_pref"] or "", None),
        "credit_status": row["credit_status"],
        "delivery_mode": row["delivery_mode"],
        "delivery_fee_pkr": fee,
        "delivery_fee_final": fee_final,
        "total_pkr": (row["subtotal_pkr"] + fee) if fee is not None else None,
        "shared_estimate": est,
        "clarifications": json.loads(row["clarifications_json"] or "[]"),
        "notes": meta.get("notes", []),
        "blockers": blockers,
        "ready_to_confirm": row["status"] == "pending_review" and not blockers,
        "run_id": row["run_id"],
        "seeded": bool(row["seeded"]),
        "created_at": row["created_at"],
        "confirmed_at": row["confirmed_at"],
        "delivered_at": row["delivered_at"],
    }


# --------------------------------------------------------------------------- customer-facing draft text
def _items_text(view: dict, english: bool = False) -> str:
    out = []
    for l in view["lines"]:
        if l.get("line_total_pkr") is not None:
            name = l["name"] if english else l["name_roman"]
            out.append(f"• {fmt_qty(l['quantity'])} {l['unit']} {name} - {rs(l['line_total_pkr'])}")
    return "\n".join(out)


def _udhaar_note(view: dict, english: bool = False) -> str:
    if view["credit_status"] == "requested":
        if english:
            return "\nThe shopkeeper will review your request to pay later."
        return "\nUdhaar ki request note kar li hai - shop owner approve karein ge."
    return ""


def clarification_text(store: Store, view: dict, english: bool = False) -> str:
    if english:
        items = _items_text(view, english=True)
        parts = [f"Thanks for your message to {store.ref.shop_name}."]
        if items:
            parts.append("Your items so far:\n" + items)
        parts.append("Please clarify:\n" + "\n".join(f"• {c['message']}" for c in view["clarifications"]))
        parts.extend(note for note in view["notes"] if note.startswith("Not in catalog"))
        return "\n".join(parts)
    parts = [f"Assalam o Alaikum! {store.ref.shop_name} - aap ka message mil gaya."]
    items = _items_text(view)
    if items:
        parts.append("Ab tak note kiya:\n" + items)
    parts.append("Bas yeh bata dein:\n" + "\n".join(f"• {c['ask']}" for c in view["clarifications"]))
    for n in view["notes"]:
        if n.startswith("Not in catalog"):
            parts.append("Note: " + n.replace("Not in catalog:", "yeh item hamare paas nahi:").replace("(skipped)", ""))
    return "\n".join(parts)


def options_text(store: Store, view: dict, english: bool = False) -> str:
    est = view["shared_estimate"] or {}
    private = store.ref.pricing.private_trip_fee_pkr
    if english:
        return (
            f"Your order:\n{_items_text(view, english=True)}\nItems total: {rs(view['subtotal_pkr'])}\n\n"
            f"Delivery to {view['area']}, {view['slot_label']}:\n"
            f"1) Private delivery - {rs(private)}\n"
            f"2) Shared delivery - currently {rs(est.get('fee_now_pkr'))} per household, "
            f"or {rs(est.get('fee_at_3_pkr'))} with three households.\n"
            "Reply with 1 or 2." + _udhaar_note(view, english=True)
        )
    slot = slot_label_roman(view["slot_start"], store.now()) or ""
    return (
        f"Shukriya! Aap ka order:\n{_items_text(view)}\nItems total: {rs(view['subtotal_pkr'])}\n\n"
        f"Delivery {slot}, {view['area']}:\n"
        f"1) Private delivery - {rs(private)}\n"
        f"2) Shared run ({view['zone_name']}) - abhi {rs(est.get('fee_now_pkr'))}/ghar; "
        f"3 ghar hon to {rs(est.get('fee_at_3_pkr'))}/ghar. Private se kabhi mehenga nahi.\n"
        f"Jawab mein 1 ya 2 likhein." + _udhaar_note(view)
    )


def _delivery_text(store: Store, view: dict, english: bool = False) -> str:
    if english:
        slot = view["slot_label"] or ""
        if view["delivery_mode"] == "private":
            return f"Private delivery, {slot} - {rs(store.ref.pricing.private_trip_fee_pkr)}"
        if view["delivery_fee_final"]:
            return f"Shared delivery, {slot} - {rs(view['delivery_fee_pkr'])} per household"
        return f"Shared delivery, {slot} - estimated {rs(view['delivery_fee_pkr'])} per household"
    slot = slot_label_roman(view["slot_start"], store.now()) or ""
    if view["delivery_mode"] == "private":
        return f"Private delivery, {slot} - {rs(store.ref.pricing.private_trip_fee_pkr)}"
    if view["delivery_fee_final"]:
        return f"Shared run, {slot} - {rs(view['delivery_fee_pkr'])}/ghar"
    return (f"Shared run, {slot} - fee run approve hone par final hogi "
            f"(abhi {rs(view['delivery_fee_pkr'])}, max {rs(store.ref.pricing.private_trip_fee_pkr)})")


def summary_text(store: Store, view: dict, english: bool = False) -> str:
    if english:
        return (
            f"Thanks! Your order is awaiting confirmation:\n{_items_text(view, english=True)}\n"
            f"Items total: {rs(view['subtotal_pkr'])}\nDelivery: {_delivery_text(store, view, english=True)}"
            + _udhaar_note(view, english=True)
        )
    return (f"Shukriya! Order note ho gaya:\n{_items_text(view)}\nItems total: {rs(view['subtotal_pkr'])}\n"
            f"Delivery: {_delivery_text(store, view)}\nShop confirm kar ke batayega." + _udhaar_note(view))


def confirmation_text(store: Store, view: dict, english: bool = False) -> str:
    if english:
        pay = {
            "udhaar": "Pay later. Your balance will update upon delivery."
            if view["credit_status"] == "approved" else "Pay-later request pending",
            "cash": "Cash on delivery",
            "digital": "JazzCash / Easypaisa",
        }.get(view["payment_pref"] or "", "-")
        return (f"Order #{view['order_id']} confirmed.\n{_items_text(view, english=True)}\n"
                f"Items total: {rs(view['subtotal_pkr'])}\n"
                f"Delivery: {_delivery_text(store, view, english=True)}\nPayment: {pay}")
    pay = {
        "udhaar": "Udhaar - delivery par aap ke khata mein likha jayega" if view["credit_status"] == "approved"
        else "Udhaar request pending",
        "cash": "Cash on delivery",
        "digital": "JazzCash / Easypaisa",
    }.get(view["payment_pref"] or "", "-")
    return (f"✅ Order #{view['order_id']} confirm ho gaya.\n{_items_text(view)}\nItems: {rs(view['subtotal_pkr'])}\n"
            f"Delivery: {_delivery_text(store, view)}\nPayment: {pay}")


def help_text(store: Store, english: bool = False) -> str:
    if english:
        return (f"Welcome to {store.ref.shop_name}. Send your groceries, quantities, street and delivery time. "
                'For example: "2 kg wheat flour and 1 litre of milk, Gali 4, 6 PM, cash."')
    return (f"Assalam o Alaikum! {store.ref.shop_name}. Order ke liye items, gali aur waqt likhein. "
            "Misal: \"2 kilo atta aur 1 litre doodh, Gali 4, shaam 6 baje, cash\"")


def refresh_customer_draft(store: Store, c, order_id: int, only_if_pending: bool = False) -> Optional[int]:
    """Create (and supersede) the next customer reply for an open order. Returns the draft id."""
    row = get_order(c, order_id)
    if only_if_pending:
        pending = c.execute("SELECT 1 FROM drafts WHERE order_id=? AND status='draft' AND kind IN "
                            "('clarification','options','summary')", (order_id,)).fetchone()
        if not pending:
            return None
    view = order_view(store, c, row)
    english = reply_language.prefers_english(c, row["customer_id"])
    if row["status"] == "needs_clarification":
        kind, body = "clarification", clarification_text(store, view, english=english)
    elif row["status"] == "pending_review":
        if not row["delivery_mode"]:
            kind, body = "options", options_text(store, view, english=english)
        else:
            kind, body = "summary", summary_text(store, view, english=english)
    else:
        return None
    return outbound.create_draft(store, c, recipient=row["customer_id"], recipient_kind="customer", kind=kind,
                                 body=body, order_id=order_id)


# --------------------------------------------------------------------------- shopkeeper actions
def set_credit_decision(store: Store, order_id: int, decision: str, actor: str = "shopkeeper") -> dict:
    if decision not in ("approve", "decline"):
        raise ValidationError("decision must be 'approve' or 'decline'")
    with store.tx() as c:
        row = get_order(c, order_id)
        if row["credit_status"] != "requested":
            raise Conflict(f"Order {order_id} has no pending udhaar request (credit status: {row['credit_status']})")
        if row["status"] not in OPEN_STATUSES:
            raise Conflict(f"Order {order_id} is {row['status']}")
        if decision == "approve":
            c.execute("UPDATE orders SET credit_status='approved', updated_at=? WHERE order_id=?",
                      (store.stamp(), order_id))
            summary = f"{actor} APPROVED udhaar for order #{order_id}"
        else:
            c.execute("UPDATE orders SET credit_status='declined', payment_pref='cash', updated_at=? WHERE order_id=?",
                      (store.stamp(), order_id))
            summary = f"{actor} declined udhaar for order #{order_id} - cash on delivery"
        reevaluate(store, c, order_id)
        refresh_customer_draft(store, c, order_id, only_if_pending=True)
        store.log_event("credit_decision", summary, order_id=order_id, decision=decision)
        return order_view(store, c, get_order(c, order_id))


def set_delivery_mode(store: Store, order_id: int, mode: str, actor: str = "shopkeeper") -> dict:
    if mode not in ("private", "shared"):
        raise ValidationError("mode must be 'private' or 'shared'")
    with store.tx() as c:
        row = get_order(c, order_id)
        if row["status"] not in OPEN_STATUSES:
            raise Conflict(f"Order {order_id} is {row['status']}; delivery mode is locked")
        c.execute("UPDATE orders SET delivery_mode=?, updated_at=? WHERE order_id=?", (mode, store.stamp(), order_id))
        reevaluate(store, c, order_id)
        refresh_customer_draft(store, c, order_id, only_if_pending=True)
        store.log_event("delivery_mode", f"{actor} set order #{order_id} to {mode} delivery", order_id=order_id)
        return order_view(store, c, get_order(c, order_id))


def confirm_order(store: Store, order_id: int, actor: str = "shopkeeper", create_draft: bool = True) -> dict:
    with store.tx() as c:
        row = get_order(c, order_id)
        if row["status"] in ("confirmed", "assigned", "delivered"):
            return {"order": order_view(store, c, row), "already_confirmed": True}
        if row["status"] != "pending_review":
            raise Conflict(f"Order {order_id} is {row['status']} - it cannot be confirmed yet")
        if not row["delivery_mode"]:
            raise Conflict("Customer has not chosen private or shared delivery yet")
        if row["credit_status"] == "requested":
            raise Conflict("Approve or decline the udhaar request before confirming")
        order = order_fields(row)
        lines = get_lines(c, order_id)
        meta = json.loads(row["meta_json"] or "{}") or new_meta()
        status, clar, notes, subtotal = evaluate(store, c, order, lines, meta, check_stock=True)
        if status != "pending_review":
            save_order(store, c, order_id, order, lines, meta, status, clar, notes, subtotal)
            raise Conflict("Order needs clarification: " + "; ".join(x["message"] for x in clar))
        for l in lines:
            if l.get("line_total_pkr") is None:
                continue
            cur = c.execute("UPDATE stock SET quantity = quantity - ? WHERE sku=? AND quantity >= ?",
                            (l["quantity"], l["sku"], l["quantity"] - 1e-9))
            if cur.rowcount != 1:
                raise Conflict(f"Not enough stock for {l['sku']}")
        save_order(store, c, order_id, order, lines, meta, "confirmed", [], notes, subtotal)
        fee = store.ref.pricing.private_trip_fee_pkr if row["delivery_mode"] == "private" else None
        c.execute("UPDATE orders SET confirmed_at=?, delivery_fee_pkr=? WHERE order_id=?",
                  (store.stamp(), fee, order_id))
        cust = c.execute("SELECT saved_area FROM customers WHERE customer_id=?", (row["customer_id"],)).fetchone()
        if cust is not None and not cust["saved_area"] and order.get("area"):
            c.execute("UPDATE customers SET saved_area=? WHERE customer_id=?", (order["area"], row["customer_id"]))
        view = order_view(store, c, get_order(c, order_id))
        if create_draft:
            english = reply_language.prefers_english(c, row["customer_id"])
            outbound.create_draft(store, c, recipient=row["customer_id"], recipient_kind="customer",
                                  kind="confirmation", body=confirmation_text(store, view, english=english),
                                  order_id=order_id)
        store.log_event("order_confirmed", f"{actor} confirmed order #{order_id} ({rs(subtotal)} items, "
                        f"{row['delivery_mode']} delivery)", order_id=order_id)
        return {"order": view, "already_confirmed": False}


def cancel_order(store: Store, order_id: int, actor: str = "shopkeeper") -> dict:
    with store.tx() as c:
        row = get_order(c, order_id)
        if row["status"] == "cancelled":
            return order_view(store, c, row)
        if row["status"] in ("assigned", "delivered"):
            raise Conflict(f"Order {order_id} is {row['status']} and cannot be cancelled here")
        if row["status"] == "confirmed":
            for l in get_lines(c, order_id):
                if l.get("line_total_pkr") is not None:
                    c.execute("UPDATE stock SET quantity = quantity + ? WHERE sku=?", (l["quantity"], l["sku"]))
        c.execute("UPDATE orders SET status='cancelled', cancelled_at=?, updated_at=? WHERE order_id=?",
                  (store.stamp(), store.stamp(), order_id))
        c.execute("UPDATE drafts SET status='superseded', decided_at=? WHERE order_id=? AND status='draft'",
                  (store.stamp(), order_id))
        store.log_event("order_cancelled", f"{actor} cancelled order #{order_id}", order_id=order_id)
        return order_view(store, c, get_order(c, order_id))


def list_orders(store: Store) -> List[dict]:
    with store.read() as c:
        rows = c.execute("SELECT * FROM orders ORDER BY order_id DESC").fetchall()
        return [order_view(store, c, r) for r in rows]
