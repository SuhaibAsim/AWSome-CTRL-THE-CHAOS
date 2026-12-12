"""WhatsApp Cloud API sender: delivers messages a person has APPROVED.

Run it beside the app and the webhook (see docs/WHATSAPP_SETUP.md):

    py -m mohalla_run.wa_sender

Environment (.env): OUTBOUND_MODE=whatsapp, WHATSAPP_ACCESS_TOKEN, WHATSAPP_PHONE_NUMBER_ID,
optional WHATSAPP_GRAPH_VERSION (default v23.0).

* Only drafts with status "approved" are sent, so a person has always approved the message.
* "Delivery options" go out as WhatsApp reply buttons with ids "1" / "2"; the signed webhook
  turns a tap back into the text "1" / "2" for intake.
* Recipients that are not WhatsApp numbers (demo:*, supplier:*, creator:*) are synthetic. They are
  delivered to the demo inbox instead, so the demo keeps working in whatsapp mode.
* Failures are logged with a readable reason and retried with backoff; the access token is never printed.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Callable, Dict, Optional, Tuple

from . import outbound
from .config import get_settings, load_dotenv
from .store import Store

WA_ID = re.compile(r"^\d{8,15}$")
DEFAULT_VERSION = "v23.0"
Transport = Callable[[str, dict, dict, float], dict]
REASONS = {
    131047: "outside WhatsApp's 24-hour reply window - the customer must message first (or use an approved template)",
    131030: "this number is not on the test number's recipient list (max 5 in Meta's API Setup)",
    190: "access token expired or invalid - generate a new one in Meta's API Setup",
    100: "bad request - check WHATSAPP_PHONE_NUMBER_ID",
}


class SendError(Exception):
    def __init__(self, status: int, code: Optional[int], message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _post(url: str, headers: dict, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={**headers, "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec - fixed Graph API host
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            err = json.loads(exc.read().decode("utf-8")).get("error", {})
        except Exception:
            err = {}
        raise SendError(exc.code, err.get("code"), err.get("message") or exc.reason)


def describe(exc: Exception) -> str:
    if isinstance(exc, SendError):
        return REASONS.get(exc.code or 0, f"HTTP {exc.status}: {exc.message}")
    return f"{type(exc).__name__}: {exc}"


def build_payload(draft: dict) -> dict:
    base = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": draft["recipient"]}
    if draft["kind"] == "options":
        return {**base, "type": "interactive", "interactive": {
            "type": "button", "body": {"text": draft["body"][:1024]},
            "action": {"buttons": [{"type": "reply", "reply": {"id": "1", "title": "1 · Private"}},
                                   {"type": "reply", "reply": {"id": "2", "title": "2 · Shared slot"}}]}}}
    return {**base, "type": "text", "text": {"preview_url": False, "body": draft["body"][:4096]}}


class Sender:
    def __init__(self, store: Store, token: str, phone_number_id: str, version: str = DEFAULT_VERSION,
                 transport: Optional[Transport] = None, timeout: float = 10.0):
        self.store, self.token, self.phone_id, self.version = store, token, phone_number_id, version
        self.transport = transport or _post
        self.timeout = timeout
        self.failures: Dict[int, Tuple[int, float]] = {}

    @property
    def url(self) -> str:
        return f"https://graph.facebook.com/{self.version}/{self.phone_id}/messages"

    def pending(self):
        with self.store.read() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM drafts WHERE status='approved' AND recipient_kind != 'group' ORDER BY draft_id")]

    def run_once(self, now: Optional[float] = None) -> dict:
        stats = {"sent": 0, "demo": 0, "failed": 0, "waiting": 0}
        t = time.time() if now is None else now
        for d in self.pending():
            if not WA_ID.match(d["recipient"]):
                outbound.mark_sent(self.store, d["draft_id"], f"demo-{d['draft_id']}", provider="demo-inbox")
                stats["demo"] += 1
                continue
            if not (self.token and self.phone_id):
                stats["waiting"] += 1
                continue
            fail = self.failures.get(d["draft_id"])
            if fail and t < fail[1]:
                continue
            try:
                resp = self.transport(self.url, {"Authorization": f"Bearer {self.token}"}, build_payload(d), self.timeout)
                wamid = ((resp.get("messages") or [{}])[0]).get("id") or f"sent-{d['draft_id']}"
                outbound.mark_sent(self.store, d["draft_id"], wamid, provider="whatsapp")
                self.failures.pop(d["draft_id"], None)
                stats["sent"] += 1
            except Exception as exc:  # keep running; tell the shop why
                n = (fail[0] if fail else 0) + 1
                self.failures[d["draft_id"]] = (n, t + min(300, 15 * 2 ** (n - 1)))
                reason = describe(exc)
                with self.store.tx() as c:
                    c.execute("UPDATE drafts SET note=? WHERE draft_id=?", (f"WhatsApp send failed ({n}x): {reason}", d["draft_id"]))
                self.store.log_event("send_failed", f"WhatsApp send failed for message #{d['draft_id']} to "
                                     f"...{d['recipient'][-4:]}: {reason} (will retry)", draft_id=d["draft_id"])
                stats["failed"] += 1
        return stats


def main() -> None:
    load_dotenv()
    settings = get_settings()
    token = os.environ.get("WHATSAPP_ACCESS_TOKEN", "")
    phone = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
    version = os.environ.get("WHATSAPP_GRAPH_VERSION", DEFAULT_VERSION) or DEFAULT_VERSION
    store = Store(settings)
    sender = Sender(store, token, phone, version)
    print("WhatsApp sender running - sends only messages a person approved. Ctrl+C to stop.", flush=True)
    if settings.outbound_mode != "whatsapp":
        print("  NOTE: OUTBOUND_MODE is not 'whatsapp'. Set OUTBOUND_MODE=whatsapp in .env and restart run.py,"
              " otherwise approved replies only go to the demo inbox.", flush=True)
    if not (token and phone):
        print("  NOTE: WHATSAPP_ACCESS_TOKEN / WHATSAPP_PHONE_NUMBER_ID missing - real numbers will wait.", flush=True)
    try:
        while True:
            stats = sender.run_once()
            if any(stats.values()):
                print(f"  sent={stats['sent']} demo={stats['demo']} failed={stats['failed']} waiting={stats['waiting']}", flush=True)
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        store.close()


if __name__ == "__main__":
    main()
