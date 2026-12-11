"""DEMO-ONLY helpers: add seeded neighbors to a slot, reset the demo database."""
from __future__ import annotations

import re
from typing import List

from .errors import Conflict
from .intake import intake_message
from .orders import confirm_order, get_order
from .slots import slot_to_roman_request
from .store import Store


def _neighbor_areas(store: Store, zone_id: str, target_area: str) -> List[str]:
    zone = store.ref.zones[zone_id]
    if zone.galis:
        m = re.fullmatch(r"Gali (\d+)", target_area or "")
        target = int(m.group(1)) if m else zone.galis[0]
        others = [g for g in zone.galis if g != target] or list(zone.galis)
        others.sort(key=lambda g: (abs(g - target), g))
        return [f"Gali {g}" for g in others[:2]] if len(others) >= 2 else [f"Gali {others[0]}"] * 2
    names = [canonical for canonical, _ in zone.landmarks]
    others = [n for n in names if n != target_area] or names
    return (others * 2)[:2]


def seed_neighbors(store: Store, order_id: int) -> dict:
    """Run two synthetic neighbor messages through the real intake function for the same zone + slot,
    then confirm them as shared, cash orders. Deterministic message ids make the button idempotent."""
    with store.read() as c:
        target = get_order(c, order_id)
    if not target["zone_id"] or not target["slot_start"]:
        raise Conflict("The order needs a known area and slot before neighbors can join it")
    slot_text = slot_to_roman_request(target["slot_start"], store.now())
    areas = _neighbor_areas(store, target["zone_id"], target["area"])
    added, duplicates, details = [], 0, []
    for i, tpl in enumerate(store.ref.neighbor_messages[:2]):
        text = tpl["text"].format(slot_text=slot_text, area=areas[i % len(areas)])
        message_id = f"seed-neighbor:{tpl['customer_id']}:{target['zone_id']}:{target['slot_start']}"
        result = intake_message(store, message_id, tpl["customer_id"], text, force_new_order=True,
                                source="demo-seed")
        if result.get("duplicate"):
            duplicates += 1
            continue
        nid = result["order_id"]
        with store.tx() as c:
            row = get_order(c, nid)
            if row["slot_start"] != target["slot_start"]:
                c.execute("UPDATE orders SET slot_start=? WHERE order_id=?", (target["slot_start"], nid))
            c.execute("UPDATE orders SET seeded=1 WHERE order_id=?", (nid,))
        if result["order_status"] == "pending_review":
            confirm_order(store, nid, actor="demo-seed", create_draft=False)
        with store.tx() as c:
            c.execute("UPDATE drafts SET status='discarded', decided_at=?, note=? WHERE order_id=? AND status='draft'",
                      (store.stamp(), "seeded neighbor - synthetic, no real recipient", nid))
            status = get_order(c, nid)["status"]
        added.append(nid)
        details.append({"order_id": nid, "customer_id": tpl["customer_id"], "text": text, "status": status})
    store.log_event("demo_seed", f"Demo: added {len(added)} seeded neighbor order(s) to {target['zone_id']} "
                    f"{target['slot_start']}" + (f" ({duplicates} already present)" if duplicates else ""),
                    order_id=order_id)
    return {"added_order_ids": added, "duplicates": duplicates, "details": details,
            "zone_id": target["zone_id"], "slot_start": target["slot_start"]}


def reset_demo(store: Store) -> dict:
    store.reset()
    if store.settings.manifest_publisher == "local":
        d = store.settings.manifest_local_dir
        if d.exists():
            for f in d.glob("run-*.json"):
                f.unlink()
    store.log_event("reset", "Demo data reset to the synthetic seed")
    return {"ok": True}
