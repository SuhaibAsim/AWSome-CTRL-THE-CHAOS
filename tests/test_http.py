"""Starts the real HTTP server on a free port and drives the acceptance demo over the API."""
import json
import threading
import unittest
import urllib.error
import urllib.request
from urllib.parse import quote

import helpers  # noqa: F401  (adds repo root to sys.path)
from mohalla_run.server import make_server

from helpers import ACCEPTANCE_TEXT, TempStore


class HttpAcceptance(unittest.TestCase):
    def setUp(self):
        self.t = TempStore()
        self.server = make_server(self.t.store, "127.0.0.1", 0, quiet=True)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.t.close()

    def call(self, method, path, body=None, expect=200):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as err:
            status, raw = err.code, err.read()
        self.assertEqual(status, expect, raw[:300])
        ctype_json = raw[:1] in (b"{", b"[")
        return json.loads(raw) if ctype_json else raw.decode("utf-8")

    def test_web_app_is_served(self):
        html = self.call("GET", "/")
        self.assertIn("Mohalla Run", html)
        self.assertIn("synthetic", html.lower())
        self.assertIn("function", self.call("GET", "/static/app.js"))
        self.call("GET", "/static/../mohalla_run/config.py", expect=404)

    def test_acceptance_over_http(self):
        r = self.call("POST", "/api/intake", {"message_id": "wamid.H1", "customer_id": "demo:judge",
                                              "text": ACCEPTANCE_TEXT})
        oid = r["order_id"]
        self.assertEqual(r["order"]["subtotal_pkr"], 500)
        draft = self.call("GET", "/api/shop")["drafts"][0]
        self.call("POST", f"/api/drafts/{draft['draft_id']}/approve", {})
        self.call("POST", "/api/intake", {"message_id": "wamid.H2", "customer_id": "demo:judge", "text": "2"})
        self.call("POST", f"/api/orders/{oid}/confirm", {}, expect=409)       # credit not decided yet
        self.call("POST", f"/api/orders/{oid}/credit", {"decision": "approve"})
        self.call("POST", f"/api/orders/{oid}/confirm", {})
        self.call("POST", "/api/demo/seed-neighbors", {"order_id": oid})
        p = self.call("GET", "/api/runs/proposals")["proposals"][0]
        self.assertEqual((p["households"], p["pricing"]["savings_pkr"]), (3, 240))
        run = self.call("POST", "/api/runs", {"order_ids": p["order_ids"], "rider_id": "rider:imran"})
        manifest = self.call("GET", "/api/manifests/open?ref=" + quote(run["manifest_ref"]))
        self.assertEqual(len(manifest["stops"]), 3)
        rider = self.call("GET", "/api/rider/" + quote("rider:imran"))
        self.assertNotIn("udhaar", json.dumps(rider).lower())
        first = self.call("POST", f"/api/rider/stops/{oid}/delivered", {"rider_id": "rider:imran"})
        self.assertNotIn("ledger_entry_posted", first, "rider response must not reveal credit")
        again = self.call("POST", f"/api/rider/stops/{oid}/delivered", {"rider_id": "rider:imran"})
        self.assertTrue(again["already_delivered"])
        replay = self.call("POST", "/api/intake", {"message_id": "wamid.H1", "customer_id": "demo:judge",
                                                   "text": ACCEPTANCE_TEXT})
        self.assertTrue(replay["duplicate"])
        led = self.call("GET", "/api/ledger")
        self.assertEqual([e["amount_pkr"] for e in led["customers"][0]["entries"]], [570])
        rp = self.call("POST", "/api/ledger/repayments", {"customer_id": "demo:judge", "amount_pkr": 200,
                                                          "note": "partial", "idempotency_key": "k1"})
        self.assertEqual(rp["balance_pkr"], 370)
        thread = self.call("GET", "/api/inbox/" + quote("demo:judge"))
        self.assertTrue(any(m["type"] == "out" for m in thread["messages"]))

    def test_errors_are_json(self):
        err = self.call("POST", "/api/intake", {"customer_id": "x", "text": "hi"}, expect=400)
        self.assertIn("message_id", err["error"])
        self.call("GET", "/api/orders/999", expect=404)
        self.call("GET", "/api/nope", expect=404)


if __name__ == "__main__":
    unittest.main()


class TunnelGuardTests(unittest.TestCase):
    def setUp(self):
        self.t = TempStore()
        self.server = make_server(self.t.store, "127.0.0.1", 0, quiet=True)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.t.close()

    def post(self, path, headers=None):
        req = urllib.request.Request(self.base + path, data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status
        except urllib.error.HTTPError as err:
            return err.code

    def test_reset_works_on_the_laptop_but_not_through_a_public_tunnel(self):
        self.assertEqual(self.post("/api/demo/reset", {"Cf-Connecting-Ip": "203.0.113.7"}), 403)
        self.assertEqual(self.post("/api/demo/reset", {"X-Forwarded-For": "203.0.113.7"}), 403)
        self.assertEqual(self.post("/api/demo/reset"), 200)
