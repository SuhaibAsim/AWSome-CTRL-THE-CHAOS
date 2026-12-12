"""Phone demo: open the live page on a phone and order as a customer, with instant replies.

* A phone that opens /static/live.html becomes its own customer (demo:phone-xxxx) and is put on the
  auto-reply list. Replies to that customer (delivery options, questions, confirmations, receipts, khata
  updates) are sent without the owner's tap. See outbound.AUTO_REPLY_KINDS.
* Decisions still wait for the owner on the laptop: udhaar, confirming the order, payments, reminders.
* Phones reach the laptop only on the same network: start with  py run.py --host 0.0.0.0
"""
from __future__ import annotations

import json
import re
import socket

from .errors import ValidationError
from .intake import intake_message
from .outbound import AUTO_REPLY_KEY
from .store import Store

_ID = re.compile(r"^demo:phone-[a-z0-9]{4,12}$")


def _customer(body: dict) -> str:
    cid = str(body.get("customer_id") or "").strip().lower()
    if not _ID.match(cid):
        raise ValidationError("customer_id must look like demo:phone-ab12")
    return cid


def join(store: Store, body: dict) -> dict:
    if store.settings.outbound_mode != "demo":
        raise ValidationError("Automatic phone replies are available in the simulator only.")
    cid = _customer(body)
    with store.tx() as c:
        row = c.execute("SELECT value FROM meta WHERE key=?", (AUTO_REPLY_KEY,)).fetchone()
        ids = json.loads(row["value"]) if row else []
        if cid not in ids:
            ids.append(cid)
            c.execute("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (AUTO_REPLY_KEY, json.dumps(ids)))
            store.log_event("phone_joined", f"A phone joined the demo as {cid} - replies to it are automatic")
    return {"customer_id": cid, "auto_reply": True}


def message(store: Store, body: dict) -> dict:
    cid = _customer(body)
    join(store, {"customer_id": cid})
    return intake_message(store, str(body.get("message_id") or ""), cid, str(body.get("text") or ""), source="phone")


def _lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))          # no packet is sent; this only picks the outgoing interface
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def link(store: Store) -> dict:
    ip = _lan_ip()
    listening_on_lan = store.settings.host in ("0.0.0.0", "", "::")
    return {"url": f"http://{ip}:{store.settings.port}/static/live.html", "lan_ip": ip,
            "reachable": listening_on_lan and not ip.startswith("127."),
            "hint": None if listening_on_lan else "Restart with  py run.py --host 0.0.0.0  so phones on the same Wi-Fi can open it."}


def routes(store: Store):
    return [
        ("POST", r"/api/phone/join", lambda m, q, b: join(store, b)),
        ("POST", r"/api/phone/message", lambda m, q, b: message(store, b)),
        ("GET", r"/api/phone/link", lambda m, q, b: link(store)),
    ]
