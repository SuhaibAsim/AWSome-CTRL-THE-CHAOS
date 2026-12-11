import json
import unittest

import helpers  # noqa: F401  (adds repo root to sys.path)
from mohalla_run import demo, ledger, orders, outbound, runs, views
from mohalla_run.ai_parser import AIParser
from mohalla_run.config import get_settings
from mohalla_run.errors import Conflict, IntegrationError, ValidationError
from mohalla_run.intake import intake_message
from mohalla_run.manifest import S3ManifestPublisher
from mohalla_run.parser import DeterministicParser

from helpers import ACCEPTANCE_TEXT, TempStore

CREDIT_WORDS = ("udhaar", "credit", "khata", "ledger", "payment_pref", "balance")


def count(store, table):
    return store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


class AcceptanceDemo(unittest.TestCase):
    """The exact acceptance demo from the brief, end to end."""

    def setUp(self):
        self.t = TempStore()
        self.s = self.t.store

    def tearDown(self):
        self.t.close()

    def test_full_acceptance_demo(self):
        s = self.s
        # 1. Judge types a fresh order -> reviewable order at catalog prices
        r = intake_message(s, "wamid.judge-1", "demo:judge", ACCEPTANCE_TEXT)
        self.assertEqual(r["action"], "order_created")
        o = r["order"]
        self.assertEqual(o["status"], "pending_review")
        self.assertEqual([(l["sku"], l["quantity"], l["unit_price_pkr"], l["line_total_pkr"]) for l in o["lines"]],
                         [("ATTA", 2.0, 140, 280), ("DOODH", 1.0, 220, 220)])
        self.assertEqual(o["subtotal_pkr"], 500)
        self.assertEqual((o["area"], o["zone_id"], o["slot_start"]), ("Gali 4", "A", "2026-12-12T18:00"))
        self.assertEqual((o["payment_pref"], o["credit_status"]), ("udhaar", "requested"))
        oid = r["order_id"]

        # Outbound reply is a draft until a person approves it; it offers private vs shared
        drafts = outbound.pending_approval(s)
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0]["kind"], "options")
        self.assertIn("Private delivery - Rs 150", drafts[0]["body"])
        self.assertEqual(views.customer_thread(s, "demo:judge")["messages"][-1]["type"], "pending")
        outbound.approve_draft(s, drafts[0]["draft_id"])
        thread = views.customer_thread(s, "demo:judge")
        self.assertEqual(thread["messages"][-1]["type"], "out")
        self.assertEqual([q["text"] for q in thread["quick_replies"]], ["1", "2"])

        # Customer picks the shared slot; credit must be explicitly approved before confirming
        r2 = intake_message(s, "wamid.judge-2", "demo:judge", "2")
        self.assertEqual(r2["order"]["delivery_mode"], "shared")
        with self.assertRaises(Conflict):
            orders.confirm_order(s, oid)
        orders.set_credit_decision(s, oid, "approve")
        self.assertEqual(orders.confirm_order(s, oid)["order"]["status"], "confirmed")

        # 2. Two seeded neighbors join the same zone + slot (via the same intake function)
        seeded = demo.seed_neighbors(s, oid)
        self.assertEqual(len(seeded["added_order_ids"]), 2)
        self.assertEqual(demo.seed_neighbors(s, oid)["added_order_ids"], [], "seeding twice must not duplicate")

        # 3. Compare fees: separate-trip total, shared fee per household, total savings
        props = runs.list_proposals(s)
        self.assertEqual(len(props), 1)
        p = props[0]
        self.assertEqual((p["zone_id"], p["slot_start"], p["households"]), ("A", "2026-12-12T18:00", 3))
        self.assertEqual((p["pricing"]["separate_total_pkr"], p["pricing"]["fee_per_household_pkr"],
                          p["pricing"]["savings_pkr"]), (450, 70, 240))
        self.assertIn("SAMPLE PRICING RULE", p["pricing"]["rule_label"])

        # 4. Approve one rider run -> manifest published (local mode) and reopenable
        approved = runs.approve_run(s, p["order_ids"], "rider:imran")
        ref = approved["manifest_ref"]
        self.assertTrue(ref.startswith("local://manifests/run-"))
        manifest = runs.open_manifest(s, ref)
        self.assertEqual(len(manifest["stops"]), 3)
        self.assertTrue(runs.approve_run(s, p["order_ids"], "rider:imran")["already_approved"])
        self.assertEqual(count(s, "runs"), 1)

        # Rider view + manifest + group post carry no credit information
        rider_blob = json.dumps(views.rider_view(s, "rider:imran")).lower() + json.dumps(manifest).lower()
        for word in CREDIT_WORDS:
            self.assertNotIn(word, rider_blob, f"'{word}' leaked into a rider view")
        judge_stop = next(x for x in manifest["stops"] if x["order_id"] == oid)
        self.assertEqual(judge_stop["cash_to_collect_pkr"], 0)
        group = [d for d in outbound.pending_approval(s) if d["recipient_kind"] == "group"]
        self.assertEqual(len(group), 1)
        for word in CREDIT_WORDS + ("judge", "ayesha", "bilal"):
            self.assertNotIn(word, group[0]["body"].lower())

        # 5. Mark delivered -> exactly one udhaar entry (items 500 + shared fee 70)
        d1 = runs.mark_delivered(s, oid, "rider:imran")
        self.assertTrue(d1["ledger_entry_posted"])
        led = ledger.ledger_view(s)
        self.assertEqual(len(led["customers"]), 1)
        self.assertEqual([(e["kind"], e["amount_pkr"]) for e in led["customers"][0]["entries"]], [("credit_sale", 570)])

        # 6. Replay the inbound message and repeat the delivery: no duplicate order or charge
        orders_before = count(s, "orders")
        replay = intake_message(s, "wamid.judge-1", "demo:judge", ACCEPTANCE_TEXT)
        self.assertTrue(replay["duplicate"])
        self.assertEqual(count(s, "orders"), orders_before)
        d2 = runs.mark_delivered(s, oid, "rider:imran")
        self.assertTrue(d2["already_delivered"])
        self.assertFalse(d2["ledger_entry_posted"])
        self.assertEqual(count(s, "ledger_entries"), 1)

        # Partial repayment + running balance, idempotent on the form key
        rp = ledger.record_repayment(s, "demo:judge", 200, "cash at counter", "form-1")
        self.assertEqual(rp["balance_pkr"], 370)
        self.assertTrue(ledger.record_repayment(s, "demo:judge", 200, "again", "form-1")["duplicate"])
        entries = ledger.ledger_view(s)["customers"][0]["entries"]
        self.assertEqual([e["running_balance_pkr"] for e in entries], [570, 370])
        with self.assertRaises(ValidationError):
            ledger.record_repayment(s, "demo:judge", 1000, "too much", "form-2")


class BehaviourTests(unittest.TestCase):
    def setUp(self):
        self.t = TempStore()
        self.s = self.t.store

    def tearDown(self):
        self.t.close()

    def test_clarification_then_reply_resolves(self):
        s = self.s
        r = intake_message(s, "m1", "demo:guest", "1 kilo daal aur doodh")
        codes = {c["code"] for c in r["clarifications"]}
        self.assertEqual(r["order_status"], "needs_clarification")
        self.assertTrue({"ambiguous_item", "missing_quantity", "missing_area", "missing_time",
                         "missing_payment"} <= codes)
        self.assertEqual(outbound.pending_approval(s)[0]["kind"], "clarification")
        r2 = intake_message(s, "m2", "demo:guest", "masoor, 2 litre doodh, Gali 9, shaam 7 baje, cash")
        self.assertEqual(r2["action"], "order_updated")
        self.assertEqual(r2["order_status"], "pending_review")
        lines = {l["sku"]: (l["quantity"], l["line_total_pkr"]) for l in r2["order"]["lines"]}
        self.assertEqual(lines, {"DAAL_MASOOR": (1.0, 320), "DOODH": (2.0, 440)})
        self.assertEqual(r2["order"]["zone_id"], "B")
        drafts = outbound.pending_approval(s)
        self.assertEqual(len(drafts), 1, "newer reply supersedes the unapproved clarification")
        self.assertEqual(drafts[0]["kind"], "options")

    def test_saved_area_is_used(self):
        r = intake_message(self.s, "m1", "demo:ayesha", "1 darjan anday, shaam 5 baje, cash")
        self.assertEqual(r["order"]["area"], "Gali 3")
        self.assertIn("saved address", " ".join(r["order"]["notes"]))

    def test_out_of_stock_and_outside_zone(self):
        r = intake_message(self.s, "m1", "demo:guest", "50 kilo cheeni, Gali 40, shaam 6 baje, cash")
        codes = {c["code"] for c in r["clarifications"]}
        self.assertIn("out_of_stock", codes)
        self.assertIn("unknown_area", codes)

    def test_unrecognised_message_gets_help_draft(self):
        r = intake_message(self.s, "m1", "demo:guest", "hello, kya haal hai?")
        self.assertEqual(r["action"], "not_understood")
        self.assertIsNone(r["order_id"])
        self.assertEqual(outbound.pending_approval(self.s)[0]["kind"], "help")

    def test_confirm_reserves_stock_and_cancel_restores(self):
        s = self.s
        r = intake_message(s, "m1", "demo:guest", "2 kilo atta, Gali 2, shaam 6 baje, cash, private")
        oid = r["order_id"]
        before = s.conn.execute("SELECT quantity FROM stock WHERE sku='ATTA'").fetchone()[0]
        orders.confirm_order(s, oid)
        self.assertEqual(s.conn.execute("SELECT quantity FROM stock WHERE sku='ATTA'").fetchone()[0], before - 2)
        self.assertTrue(orders.confirm_order(s, oid)["already_confirmed"])
        orders.cancel_order(s, oid)
        self.assertEqual(s.conn.execute("SELECT quantity FROM stock WHERE sku='ATTA'").fetchone()[0], before)

    def test_private_order_runs_alone_and_cash_is_collected(self):
        s = self.s
        r = intake_message(s, "m1", "demo:guest", "1 litre doodh, Gali 2, shaam 6 baje, cash, private")
        orders.confirm_order(s, r["order_id"])
        p = runs.list_proposals(s)[0]
        self.assertEqual((p["mode"], p["pricing"]["fee_per_household_pkr"], p["pricing"]["savings_pkr"]),
                         ("private", 150, 0))
        run = runs.approve_run(s, p["order_ids"], "rider:shahid")["run"]
        self.assertEqual(run["stops"][0]["cash_to_collect_pkr"], 220 + 150)
        runs.mark_delivered(s, r["order_id"], "rider:shahid")
        self.assertEqual(count(s, "ledger_entries"), 0, "cash orders never touch the khata")

    def test_declined_credit_becomes_cash(self):
        s = self.s
        r = intake_message(s, "m1", "demo:guest", "1 litre doodh, Gali 2, shaam 6 baje, udhaar, shared")
        orders.set_credit_decision(s, r["order_id"], "decline")
        o = orders.confirm_order(s, r["order_id"])["order"]
        self.assertEqual((o["payment_pref"], o["credit_status"]), ("cash", "declined"))

    def test_run_rules(self):
        s = self.s
        a = intake_message(s, "m1", "demo:a", "1 litre doodh, Gali 2, shaam 6 baje, cash, shared")["order_id"]
        b = intake_message(s, "m2", "demo:b", "1 litre doodh, Gali 8, shaam 6 baje, cash, shared")["order_id"]
        c = intake_message(s, "m3", "demo:c", "1 litre doodh, Gali 3, shaam 7 baje, cash, shared")["order_id"]
        for oid in (a, b, c):
            orders.confirm_order(s, oid)
        self.assertEqual(len(runs.list_proposals(s)), 3, "different zones / slots are never grouped")
        with self.assertRaises(Conflict):
            runs.approve_run(s, [a, b], "rider:imran")
        with self.assertRaises(ValidationError):
            runs.approve_run(s, [a], "rider:nobody")

    def test_delivery_requires_assignment(self):
        r = intake_message(self.s, "m1", "demo:guest", "1 litre doodh, Gali 2, shaam 6 baje, cash, shared")
        with self.assertRaises(Conflict):
            runs.mark_delivered(self.s, r["order_id"])

    def test_time_already_passed_rolls_to_tomorrow(self):
        self.t.now = self.t.now.replace(hour=20, minute=30)
        r = intake_message(self.s, "m1", "demo:guest", "1 litre doodh, Gali 2, shaam 6 baje, cash")
        self.assertEqual(r["order"]["slot_start"], "2026-12-13T18:00")


class IntegrationStubTests(unittest.TestCase):
    def test_s3_publisher_is_an_explicit_stub(self):
        with self.assertRaises(IntegrationError):
            S3ManifestPublisher("bucket").publish({"run_id": 1})

    def test_s3_mode_rolls_back_run_approval(self):
        t = TempStore(manifest_publisher="s3")
        try:
            s = t.store
            r = intake_message(s, "m1", "demo:guest", "1 litre doodh, Gali 2, shaam 6 baje, cash, shared")
            orders.confirm_order(s, r["order_id"])
            with self.assertRaises(IntegrationError):
                runs.approve_run(s, [r["order_id"]], "rider:imran")
            self.assertEqual(count(s, "runs"), 0)
            self.assertEqual(orders.list_orders(s)[0]["status"], "confirmed")
        finally:
            t.close()

    def test_whatsapp_outbound_mode_waits_for_sender(self):
        t = TempStore(outbound_mode="whatsapp")
        try:
            s = t.store
            intake_message(s, "m1", "demo:guest", ACCEPTANCE_TEXT)
            did = outbound.pending_approval(s)[0]["draft_id"]
            self.assertEqual(outbound.approve_draft(s, did)["draft"]["status"], "approved")
            self.assertEqual([d["draft_id"] for d in outbound.pending_sends(s)], [did])
            outbound.mark_sent(s, did, "wamid.out-1")
            self.assertEqual(outbound.pending_sends(s), [])
            self.assertTrue(outbound.mark_sent(s, did, "wamid.out-1")["already_sent"])
        finally:
            t.close()

    def test_ai_parser_output_is_validated_against_catalog(self):
        t = TempStore()
        try:
            s = t.store
            settings = get_settings(ai_provider="anthropic", ai_model="test-model", anthropic_api_key="x",
                                    parser_mode="auto")
            fake = {"items": [{"sku": "ATTA", "raw": "2 kilo atta", "quantity": 2, "unit": "kg"},
                              {"sku": "CAVIAR", "raw": "caviar", "quantity": 1},
                              {"sku": None, "raw": "daal", "quantity": 1, "unit": "kg",
                               "candidates": ["DAAL_MASOOR", "DAAL_CHANA"]}],
                    "area": "gali 4", "day_offset": None, "hour24": 18, "minute": 0, "payment": "udhaar",
                    "delivery_mode": None}
            transport = lambda url, headers, body, timeout: {"content": [{"type": "text", "text": json.dumps(fake)}]}
            ai = AIParser(settings, s.ref, DeterministicParser(s.ref), transport=transport)
            self.assertTrue(ai.available())
            res = ai.parse("anything")
            self.assertEqual([(l.sku, l.quantity, l.issue) for l in res.lines],
                             [("ATTA", 2.0, None), (None, None, "unknown_item"), (None, None, "ambiguous")])
            self.assertEqual((res.area, res.hour, res.payment, res.parser), ("Gali 4", 18, "udhaar", "ai:anthropic"))
        finally:
            t.close()


if __name__ == "__main__":
    unittest.main()
