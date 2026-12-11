import json
import unittest

import helpers  # noqa: F401  (adds repo root to sys.path)
from mohalla_run import demo, extras, orders, outbound, runs
from mohalla_run.errors import ValidationError
from mohalla_run.intake import intake_message

from helpers import ACCEPTANCE_TEXT, TempStore


class ExtrasTests(unittest.TestCase):
    def setUp(self):
        self.t = TempStore()
        self.s = self.t.store

    def tearDown(self):
        self.t.close()

    def test_profile_validation_and_links(self):
        p = extras.save_profile(self.s, {"shop_name": "Bismillah Kiryana (demo)", "whatsapp_number": "+92 300 0000000"})
        self.assertEqual(p["whatsapp_number"], "923000000000")
        links = extras.storefront(self.s, "http://x")["links"]
        self.assertTrue(links["whatsapp_order_url"].startswith("https://wa.me/923000000000?text="))
        with self.assertRaises(ValidationError):
            extras.save_profile(self.s, {"shop_name": "A"})
        with self.assertRaises(ValidationError):
            extras.save_profile(self.s, {"photo": "data:text/html;base64,PHNjcmlwdD4="})

    def test_storefront_is_public_safe_and_google_draft_is_a_draft(self):
        intake_message(self.s, "m1", "demo:judge", ACCEPTANCE_TEXT)
        blob = json.dumps(extras.storefront(self.s)).lower()
        for word in ("udhaar", "judge", "ledger", "balance", "customer_id"):
            self.assertNotIn(word, blob)
        g = extras.google_business_draft(self.s)
        self.assertIn("verify", g["label"].lower())
        self.assertIn("Grocery store", [f["value"] for f in g["fields"]])

    def test_owner_dashboard_after_acceptance_demo(self):
        s = self.s
        oid = intake_message(s, "m1", "demo:judge", ACCEPTANCE_TEXT)["order_id"]
        outbound.approve_draft(s, outbound.pending_approval(s)[0]["draft_id"])
        intake_message(s, "m2", "demo:judge", "2")
        d = extras.owner_dashboard(s)
        self.assertEqual(d["overdue_work"]["udhaar_requests_to_decide"], 1)
        orders.set_credit_decision(s, oid, "approve")
        orders.confirm_order(s, oid)
        demo.seed_neighbors(s, oid)
        p = runs.list_proposals(s)[0]
        runs.approve_run(s, p["order_ids"], "rider:imran")
        runs.mark_delivered(s, oid)
        d = extras.owner_dashboard(s)
        self.assertEqual(d["one_system"]["orders_captured_from_chat"], 3)
        self.assertEqual(d["money"]["sales_pkr"], 500 + 520 + 1700)
        self.assertGreater(d["money"]["estimated_gross_margin_pkr"], 0)
        self.assertEqual(d["money"]["cash_with_riders_pkr"], 590 + 1770)
        self.assertEqual(d["money"]["delivery_savings_for_customers_pkr"], 240)
        self.assertEqual(d["udhaar"]["outstanding_pkr"], 570)


if __name__ == "__main__":
    unittest.main()
