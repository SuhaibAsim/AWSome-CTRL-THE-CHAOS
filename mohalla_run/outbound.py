"""OUTBOUND MESSAGE CONTRACT - every customer-facing message is a draft until a person approves it.

Lifecycle:  draft --(shopkeeper approves, may edit)--> approved --(sender)--> sent
            draft --(shopkeeper discards)--> discarded
            draft --(newer draft for the same order)--> superseded

OUTBOUND_MODE=demo      approval marks the draft `sent` (provider "demo-inbox"); it appears in the demo inbox.
OUTBOUND_MODE=whatsapp  approval marks it `approved`; the WhatsApp sender (Codex integration branch) polls
                        pending_sends() / GET /api/outbound/pending, sends via the Cloud API, then calls
                        mark_sent() / POST /api/outbound/<draft_id>/sent with the WhatsApp message id.

Group drafts (recipient "group:<zone>") are never auto-sent: the shopkeeper copies them into the mohalla
WhatsApp group by hand (demo-only path).
"""
from __future__ import annotations

import json

from typing import List, Optional

from .errors import Conflict, NotFound, ValidationError
from .store import Store

SUPERSEDABLE_KINDS = ("help", "clarification", "options", "summary", "confirmation")
# Replies that go out without the owner's tap when the customer is on the phone demo (see phone.py).
# Decisions stay with the owner: udhaar, confirming orders, reminders, purchase orders and creator deals.
AUTO_REPLY_KINDS = ("help", "clarification", "options", "summary", "confirmation", "receipt", "khata_update",
                    "payment_claim")
AUTO_REPLY_KEY = "auto_reply_customers"


def auto_reply_for(c, recipient: str) -> bool:
    row = c.execute("SELECT value FROM meta WHERE key=?", (AUTO_REPLY_KEY,)).fetchone()
    try:
        return bool(row) and recipient in json.loads(row["value"])
    except (TypeError, ValueError):
        return False


def create_draft(store: Store, c, *, recipient: str, recipient_kind: str, kind: str, body: str,
                 order_id: Optional[int] = None, run_id: Optional[int] = None, supersede: bool = True) -> int:
    if supersede and order_id is not None and kind in SUPERSEDABLE_KINDS:
        c.execute(
            "UPDATE drafts SET status='superseded', decided_at=? WHERE order_id=? AND status='draft' AND kind IN "
            f"({','.join('?' * len(SUPERSEDABLE_KINDS))})",
            (store.stamp(), order_id, *SUPERSEDABLE_KINDS),
        )
    cur = c.execute(
        "INSERT INTO drafts(recipient, recipient_kind, order_id, run_id, kind, body, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 'draft', ?)",
        (recipient, recipient_kind, order_id, run_id, kind, body, store.stamp()),
    )
    draft_id = int(cur.lastrowid)
    if (store.settings.outbound_mode == "demo" and recipient_kind == "customer"
            and kind in AUTO_REPLY_KINDS and auto_reply_for(c, recipient)):
        now = store.stamp()
        c.execute("UPDATE drafts SET status='sent', decided_at=?, sent_at=?, provider='demo-inbox' WHERE draft_id=?",
                  (now, now, draft_id))
        store.log_event("auto_reply", f"Simulated reply ({kind}) shown to {recipient}",
                        draft_id=draft_id)
    return draft_id


def _get(c, draft_id: int):
    row = c.execute("SELECT * FROM drafts WHERE draft_id=?", (draft_id,)).fetchone()
    if not row:
        raise NotFound(f"Draft {draft_id} not found")
    return row


def approve_draft(store: Store, draft_id: int, body: Optional[str] = None, actor: str = "shopkeeper") -> dict:
    with store.tx() as c:
        d = _get(c, draft_id)
        if d["status"] in ("approved", "sent"):
            return {"draft": draft_view(store, c, d), "already_approved": True}
        if d["status"] != "draft":
            raise Conflict(f"Draft {draft_id} is {d['status']} and can no longer be approved")
        if body is not None:
            body = body.strip()
            if not body:
                raise ValidationError("Message body cannot be empty")
            c.execute("UPDATE drafts SET body=? WHERE draft_id=?", (body, draft_id))
        now = store.stamp()
        if d["recipient_kind"] == "group":
            c.execute("UPDATE drafts SET status='sent', decided_at=?, sent_at=?, provider='manual-copy' WHERE draft_id=?",
                      (now, now, draft_id))
        elif store.settings.outbound_mode == "demo":
            c.execute("UPDATE drafts SET status='sent', decided_at=?, sent_at=?, provider='demo-inbox' WHERE draft_id=?",
                      (now, now, draft_id))
        else:
            c.execute("UPDATE drafts SET status='approved', decided_at=? WHERE draft_id=?", (now, draft_id))
        store.log_event("draft_approved", f"{actor} approved {d['kind']} message #{draft_id} to {d['recipient']}",
                        draft_id=draft_id)
        return {"draft": draft_view(store, c, _get(c, draft_id)), "already_approved": False}


def discard_draft(store: Store, draft_id: int, actor: str = "shopkeeper", note: str = "") -> dict:
    with store.tx() as c:
        d = _get(c, draft_id)
        if d["status"] != "draft":
            raise Conflict(f"Draft {draft_id} is {d['status']}")
        c.execute("UPDATE drafts SET status='discarded', decided_at=?, note=? WHERE draft_id=?",
                  (store.stamp(), note or f"discarded by {actor}", draft_id))
        store.log_event("draft_discarded", f"{actor} discarded {d['kind']} message #{draft_id}", draft_id=draft_id)
        return {"draft": draft_view(store, c, _get(c, draft_id))}


def pending_approval(store: Store) -> List[dict]:
    with store.read() as c:
        rows = c.execute("SELECT * FROM drafts WHERE status='draft' ORDER BY draft_id").fetchall()
        return [draft_view(store, c, r) for r in rows]


def pending_sends(store: Store) -> List[dict]:
    """INTEGRATION POINT (WhatsApp sender): approved customer drafts not yet sent."""
    with store.read() as c:
        rows = c.execute(
            "SELECT * FROM drafts WHERE status='approved' AND recipient_kind='customer' ORDER BY draft_id"
        ).fetchall()
        return [draft_view(store, c, r) for r in rows]


def mark_sent(store: Store, draft_id: int, provider_message_id: str, provider: str = "whatsapp") -> dict:
    """INTEGRATION POINT (WhatsApp sender): record a successful send. Idempotent."""
    if not provider_message_id:
        raise ValidationError("provider_message_id is required")
    with store.tx() as c:
        d = _get(c, draft_id)
        if d["status"] == "sent":
            return {"draft": draft_view(store, c, d), "already_sent": True}
        if d["status"] != "approved":
            raise Conflict(f"Draft {draft_id} is {d['status']}; only approved drafts can be marked sent")
        c.execute("UPDATE drafts SET status='sent', sent_at=?, provider=?, provider_message_id=? WHERE draft_id=?",
                  (store.stamp(), provider, provider_message_id, draft_id))
        return {"draft": draft_view(store, c, _get(c, draft_id)), "already_sent": False}


def draft_view(store: Store, c, row) -> dict:
    if row["recipient_kind"] == "group":
        recipient_name = f"Mohalla WhatsApp group ({row['recipient'].split(':', 1)[-1]})"
    else:
        cust = c.execute("SELECT display_name FROM customers WHERE customer_id=?", (row["recipient"],)).fetchone()
        recipient_name = cust["display_name"] if cust else row["recipient"]
    return {
        "draft_id": row["draft_id"],
        "recipient": row["recipient"],
        "recipient_kind": row["recipient_kind"],
        "recipient_name": recipient_name,
        "order_id": row["order_id"],
        "run_id": row["run_id"],
        "kind": row["kind"],
        "body": row["body"],
        "status": row["status"],
        "created_at": row["created_at"],
        "decided_at": row["decided_at"],
        "sent_at": row["sent_at"],
        "provider": row["provider"],
        "provider_message_id": row["provider_message_id"],
        "requires_approval": row["status"] == "draft",
    }
