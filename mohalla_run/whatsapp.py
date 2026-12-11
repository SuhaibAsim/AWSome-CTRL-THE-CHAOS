"""Run only the Meta webhook on a separate port from the demo UI."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import payments
from .config import get_settings, load_dotenv
from .errors import ValidationError
from .intake import intake_message
from .server import Handler, MAX_BODY
from .store import Store


def accept_messages(store: Store, payload: dict, phone_id: str) -> int:
    if payload.get("object") != "whatsapp_business_account":
        return 0
    count = 0
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            if (change.get("field") != "messages" or
                    value.get("metadata", {}).get("phone_number_id") != phone_id):
                continue
            for message in value.get("messages", []):
                kind = message.get("type")
                text = ""
                media_id = None
                if kind == "text":
                    text = message.get("text", {}).get("body") or ""
                elif kind == "image":
                    image = message.get("image", {})
                    media_id = image.get("id")
                    text = image.get("caption") or ""
                elif kind == "interactive":
                    interaction = message.get("interactive", {})
                    reply = interaction.get(interaction.get("type"), {})
                    text = reply.get("id") or reply.get("title")
                if not text and not media_id:
                    continue
                try:
                    if media_id or payments.claim_details(text)[1]:
                        payments.receive_claim(store, message.get("id"), message.get("from"), text, media_id)
                    else:
                        intake_message(store, message_id=message.get("id"), customer_id=message.get("from"),
                                       text=text, source="whatsapp")
                except ValidationError:
                    continue
                count += 1
    return count


def make_webhook(store: Store, port: int, verify_token: str, app_secret: str, phone_id: str):
    if not all((verify_token, app_secret, phone_id)):
        raise ValueError("Set WHATSAPP_VERIFY_TOKEN, WHATSAPP_APP_SECRET and WHATSAPP_PHONE_NUMBER_ID.")

    class WhatsAppHandler(Handler):
        quiet = True

        def do_GET(self):
            url = urlparse(self.path)
            if url.path != "/webhook/whatsapp":
                return self._send(404, {"error": "Not found"})
            query = parse_qs(url.query)
            mode = query.get("hub.mode", [""])[0]
            token = query.get("hub.verify_token", [""])[0]
            challenge = query.get("hub.challenge", [""])[0]
            if mode != "subscribe" or not challenge or not hmac.compare_digest(
                token.encode("utf-8"), verify_token.encode("utf-8")
            ):
                return self._send(403, {"error": "Verification failed"})
            self._send(200, challenge.encode("utf-8"), "text/plain; charset=utf-8")

        def do_POST(self):
            if urlparse(self.path).path != "/webhook/whatsapp":
                return self._send(404, {"error": "Not found"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if not 0 < length <= MAX_BODY:
                return self._send(400, {"error": "Invalid body length"})
            body = self.rfile.read(length)
            expected = "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
            provided = self.headers.get("X-Hub-Signature-256", "")
            if not hmac.compare_digest(provided.encode("utf-8"), expected.encode("ascii")):
                return self._send(403, {"error": "Invalid signature"})
            try:
                payload = json.loads(body)
                if not isinstance(payload, dict):
                    raise ValueError("Expected an object")
            except (UnicodeError, ValueError):
                return self._send(400, {"error": "Invalid webhook JSON"})
            try:
                count = accept_messages(store, payload, phone_id)
            except Exception:
                return self._send(500, {"error": "Webhook processing failed"})
            self._send(200, {"accepted": count})

    return ThreadingHTTPServer(("127.0.0.1", port), WhatsAppHandler)


if __name__ == "__main__":
    load_dotenv()
    port = int(os.getenv("WHATSAPP_WEBHOOK_PORT", "8001"))
    store = Store(get_settings())
    try:
        with make_webhook(
            store, port, os.getenv("WHATSAPP_VERIFY_TOKEN", ""),
            os.getenv("WHATSAPP_APP_SECRET", ""), os.getenv("WHATSAPP_PHONE_NUMBER_ID", ""),
        ) as server:
            print(f"WhatsApp webhook: http://127.0.0.1:{port}/webhook/whatsapp", flush=True)
            server.serve_forever()
    finally:
        store.close()
