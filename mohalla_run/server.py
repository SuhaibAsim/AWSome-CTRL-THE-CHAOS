"""HTTP API + static web app (standard library http.server)."""
from __future__ import annotations

import json
import mimetypes
import re
import socket
import sys
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from . import demo, extras, ledger, orders, outbound, payments, runs, views
from .config import STATIC_DIR, Settings
from .errors import MohallaError
from .intake import intake_message
from .store import Store

Route = Tuple[str, "re.Pattern[str]", Callable]
MAX_BODY = 256 * 1024
MAX_PROFILE_BODY = 640 * 1024


def build_routes(store: Store) -> List[Route]:
    def body_get(body: dict, key: str, default=None):
        return body.get(key, default) if isinstance(body, dict) else default

    routes = [
        ("GET", r"/api/health", lambda m, q, b: {"ok": True, "now": store.stamp()}),
        ("GET", r"/api/bootstrap", lambda m, q, b: views.bootstrap(store)),
        # INTAKE CONTRACT
        ("POST", r"/api/intake", lambda m, q, b: intake_message(
            store, body_get(b, "message_id"), body_get(b, "customer_id"), body_get(b, "text"),
            source=body_get(b, "source", "api") or "api")),
        ("GET", r"/api/inbox/(?P<cid>[^/]+)", lambda m, q, b: views.customer_thread(store, unquote(m["cid"]))),
        ("GET", r"/api/shop", lambda m, q, b: views.shop_dashboard(store)),
        ("GET", r"/api/payments", lambda m, q, b: payments.claim_queue(store)),
        ("POST", r"/api/payments/sample-claims", lambda m, q, b: payments.sample_claim(
            store, body_get(b, "order_id"), body_get(b, "provider"), body_get(b, "reference"))),
        ("POST", r"/api/payments/merchant-records", lambda m, q, b: payments.record_merchant_payment(
            store, body_get(b, "provider"), body_get(b, "reference"), body_get(b, "amount_pkr"),
            body_get(b, "source"))),
        ("POST", r"/api/payments/claims/(?P<id>[^/]+)/apply", lambda m, q, b: payments.apply_claim(
            store, unquote(m["id"]), body_get(b, "order_id"))),
        ("GET", r"/api/payments/claims/(?P<id>[^/]+)/image", lambda m, q, b: payments.receipt_image(
            store, unquote(m["id"]))),
        ("POST", r"/api/payments/claims/(?P<id>[^/]+)/read", lambda m, q, b: payments.save_receipt_read(
            store, unquote(m["id"]), body_get(b, "text"))),
        ("POST", r"/api/payments/claims/(?P<id>[^/]+)/accept-read", lambda m, q, b: payments.accept_receipt_read(
            store, unquote(m["id"]))),
        ("GET", r"/api/orders/(?P<id>\d+)", lambda m, q, b: _order(store, int(m["id"]))),
        ("POST", r"/api/orders/(?P<id>\d+)/credit", lambda m, q, b: orders.set_credit_decision(
            store, int(m["id"]), body_get(b, "decision", ""))),
        ("POST", r"/api/orders/(?P<id>\d+)/delivery-mode", lambda m, q, b: orders.set_delivery_mode(
            store, int(m["id"]), body_get(b, "mode", ""))),
        ("POST", r"/api/orders/(?P<id>\d+)/confirm", lambda m, q, b: orders.confirm_order(store, int(m["id"]))),
        ("POST", r"/api/orders/(?P<id>\d+)/cancel", lambda m, q, b: orders.cancel_order(store, int(m["id"]))),
        # OUTBOUND DRAFTS (human approval)
        ("POST", r"/api/drafts/(?P<id>\d+)/approve", lambda m, q, b: outbound.approve_draft(
            store, int(m["id"]), body_get(b, "body"))),
        ("POST", r"/api/drafts/(?P<id>\d+)/discard", lambda m, q, b: outbound.discard_draft(store, int(m["id"]))),
        ("GET", r"/api/outbound/pending", lambda m, q, b: {"drafts": outbound.pending_sends(store)}),
        ("POST", r"/api/outbound/(?P<id>\d+)/sent", lambda m, q, b: outbound.mark_sent(
            store, int(m["id"]), body_get(b, "provider_message_id", ""), body_get(b, "provider", "whatsapp"))),
        # RUNS + MANIFESTS
        ("GET", r"/api/runs/proposals", lambda m, q, b: {"proposals": runs.list_proposals(store)}),
        ("POST", r"/api/runs", lambda m, q, b: runs.approve_run(
            store, body_get(b, "order_ids", []), body_get(b, "rider_id", ""))),
        ("GET", r"/api/manifests/open", lambda m, q, b: runs.open_manifest(store, (q.get("ref") or [""])[0])),
        # RIDER (rider-safe projection)
        ("GET", r"/api/rider/(?P<rid>[^/]+)", lambda m, q, b: views.rider_view(store, unquote(m["rid"]))),
        ("POST", r"/api/rider/stops/(?P<id>\d+)/delivered", lambda m, q, b: _rider_safe_delivery(
            runs.mark_delivered(store, int(m["id"]), body_get(b, "rider_id")))),
        # UDHAAR LEDGER (staff only)
        ("GET", r"/api/ledger", lambda m, q, b: ledger.ledger_view(store)),
        ("POST", r"/api/ledger/repayments", lambda m, q, b: ledger.record_repayment(
            store, body_get(b, "customer_id", ""), body_get(b, "amount_pkr"), body_get(b, "note", ""),
            body_get(b, "idempotency_key", ""))),
        # DEMO-ONLY
        ("POST", r"/api/demo/seed-neighbors", lambda m, q, b: demo.seed_neighbors(store, int(body_get(b, "order_id", 0)))),
        ("POST", r"/api/demo/reset", lambda m, q, b: demo.reset_demo(store)),
    ]
    return [(method, re.compile("^" + pattern + "$"), fn)
            for method, pattern, fn in routes + extras.routes(store)]


def _rider_safe_delivery(result: dict) -> dict:
    """The rider's phone must not learn whether a stop was on udhaar, so the ledger flag is dropped here."""
    return {k: result[k] for k in ("order_id", "already_delivered", "run_completed", "note") if k in result}


def _order(store: Store, order_id: int) -> dict:
    with store.read() as c:
        return orders.order_view(store, c, orders.get_order(c, order_id))


LAPTOP_ONLY = {"/api/demo/reset"}
FORWARDED_HEADERS = ("Cf-Connecting-Ip", "Cf-Ray", "X-Forwarded-For", "X-Forwarded-Host")


class Handler(BaseHTTPRequestHandler):
    server_version = "MohallaRun/0.1"
    routes: List[Route] = []
    quiet = False

    def log_message(self, fmt, *args):  # keep the console readable
        if not self.quiet:
            sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def _send(self, status: int, payload, content_type: str = "application/json; charset=utf-8") -> None:
        data = payload if isinstance(payload, bytes) else json.dumps(
            payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _body(self, limit: int = MAX_BODY) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise MohallaError("Invalid Content-Length") from exc
        if length < 0 or length > limit:
            raise MohallaError("Request body too large")
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise MohallaError("Body must be JSON")
        if not isinstance(data, dict):
            raise MohallaError("Body must be a JSON object")
        return data

    def _dispatch(self, method: str) -> None:
        url = urlparse(self.path)
        path = url.path
        if method == "GET" and not path.startswith("/api/"):
            return self._static(path)
        if path in LAPTOP_ONLY and method == "POST":
            if self.client_address[0] not in ("127.0.0.1", "::1") or any(
                self.headers.get(h) for h in FORWARDED_HEADERS
            ):
                return self._send(403, {"error": "Reset is available only in the laptop's local demo."})
        for m_, pattern, fn in self.routes:
            if m_ != method:
                continue
            match = pattern.match(path)
            if match:
                try:
                    limit = MAX_PROFILE_BODY if path in ("/api/profile", "/api/payproof") else MAX_BODY
                    body = self._body(limit) if method == "POST" else {}
                    result = fn(match.groupdict(), parse_qs(url.query), body)
                    if isinstance(result, tuple):
                        return self._send(200, result[0], result[1])
                    return self._send(200, result)
                except MohallaError as exc:
                    return self._send(getattr(exc, "status", 400), {"error": str(exc), "type": type(exc).__name__})
                except Exception as exc:  # pragma: no cover - surfaced to the UI
                    traceback.print_exc()
                    return self._send(500, {"error": f"{type(exc).__name__}: {exc}"})
        self._send(404, {"error": f"No route for {method} {path}"})

    def _static(self, path: str) -> None:
        if path in ("/", "/index.html", "/rider", "/shop", "/inbox", "/khata"):
            path = "/index.html"
        path = {"/online": "/online.html", "/store": "/store.html", "/owner": "/owner.html"}.get(path, path)
        if path.startswith("/static/"):
            path = path[len("/static"):]
        target = (STATIC_DIR / unquote(path).lstrip("/")).resolve()
        if STATIC_DIR.resolve() not in target.parents or not target.is_file():
            return self._send(404, {"error": "Not found"})
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, target.read_bytes(), ctype)

    def do_GET(self):  # noqa: N802
        self._dispatch("GET")

    def do_POST(self):  # noqa: N802
        self._dispatch("POST")


def make_server(store: Store, host: str, port: int, quiet: bool = False) -> ThreadingHTTPServer:
    handler = type("MohallaHandler", (Handler,), {"routes": build_routes(store), "quiet": quiet})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def _lan_ip() -> Optional[str]:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def serve(settings: Settings, reset: bool = False) -> None:
    mimetypes.add_type("application/javascript", ".js")
    store = Store(settings)
    if reset:
        demo.reset_demo(store)
    server = make_server(store, settings.host, settings.port)
    print("")
    print("  Mohalla Run is running  (SYNTHETIC DEMO DATA)")
    print(f"  Open:  http://localhost:{settings.port}/")
    if settings.host in ("0.0.0.0", "::"):
        ip = _lan_ip()
        if ip:
            print(f"  Rider phone on the same Wi-Fi:  http://{ip}:{settings.port}/#rider")
    print(f"  Parser: {settings.parser_mode} | Manifests: {settings.manifest_publisher} | "
          f"Outbound: {settings.outbound_mode} | DB: {settings.db_path}")
    print("  Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        store.close()
