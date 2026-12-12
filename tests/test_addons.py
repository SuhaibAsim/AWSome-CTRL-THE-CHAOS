import json
import unittest
from datetime import timedelta

import helpers  # noqa: F401  (adds repo root to sys.path)
from mohalla_run import demo, edit_window, insights, khata, orders, outbound, receipts, runs
from mohalla_run.errors import Conflict
from mohalla_run.intake import intake_message

from helpers import ACCEPTANCE_TEXT, TempStore


def delivered_judge_order(s):
    oid = intake_message(s, "m1", "demo:judge", ACCEPTANCE_TEXT)["order_id"]
    intake_message(s, "m2", "demo:judge", "2")
    orders.set_credit_decision(s, oid, "approve")
    orders.confirm_order(s, oid)
    demo.seed_neighbors(s, oid)
    runs.approve_run(s, runs.list_proposals(s)[0]["order_ids"], "rider:imran")
    runs.mark_delivered(s, oid)
    return oid


class AddonTests(unittest.TestCase):
    def setUp(self):
        self.t = TempStore()
        self.s = self.t.store

    def tearDown(self):
        self.t.close()

    def test_pulse_is_anonymous_and_recommends_unstocked_items(self):
        p = insights.pulse(self.s)
        self.assertEqual(p["network"]["shops"], 24)
        self.assertTrue(all(x["shops_selling"] >= insights.K_MIN for x in p["top_items"]))
        self.assertTrue(p["recommendations"])
        self.assertTrue(all(not r["in_your_catalog"] for r in p["recommendations"]))
        self.assertEqual(insights.pulse(self.s)["top_items"], p["top_items"], "deterministic demo data")
        delivered_judge_order(self.s)
        with self.assertRaises(Conflict):
            insights.contribute(self.s, preview={"items": []})
        shared = insights.contribute(self.s, preview=insights.contribution_preview(self.s))
        blob = json.dumps(shared["payload"]).lower()
        for word in ("judge", "demo:", "udhaar", "price", "gali", "order_id", "customer"):
            self.assertNotIn(word, blob)
        self.assertIn({"product": "ATTA", "units": 2.0}, shared["payload"]["items"])
        self.assertTrue(insights.pulse(self.s)["you"]["opted_in"])

    def test_khata_ageing_and_reminder_cooldown(self):
        khata.load_sample_history(self.s)
        self.assertEqual(khata.load_sample_history(self.s)["added"], 0, "idempotent")
        book = khata.khata_book(self.s)
        farhan = next(x for x in book["customers"] if x["customer_id"] == "demo:farhan")
        self.assertEqual(farhan["balance_pkr"], 1550)
        self.assertEqual(farhan["aging"]["31+ days"], 900)   # FIFO: Rs 300 repaid against the oldest sale
        self.assertEqual(farhan["aging"]["8-30 days"], 650)
        r = khata.remind_overdue(self.s)
        self.assertEqual(r["drafts_created"], 2)              # Nasreen (12 d) and Farhan (35 d); Ayesha is 3 d
        d = outbound.pending_approval(self.s)[-1]
        self.assertEqual(d["kind"], "payment_reminder")
        self.assertIn("Rs 1,550", d["body"])
        with self.assertRaises(Conflict):
            khata.send_reminder(self.s, "demo:farhan")      # cooldown
        outbound.approve_draft(self.s, d["draft_id"])
        self.t.now += timedelta(hours=25)
        self.assertTrue(khata.send_reminder(self.s, "demo:farhan")["requires_approval"])

    def test_receipt_after_delivery(self):
        oid = intake_message(self.s, "m0", "demo:judge", ACCEPTANCE_TEXT)["order_id"]
        with self.assertRaises(Conflict):
            receipts.receipt(self.s, oid)
        self.t.close()
        self.t = TempStore(); self.s = self.t.store
        oid = delivered_judge_order(self.s)
        r = receipts.receipt(self.s, oid)
        self.assertEqual((r["items_total_pkr"], r["delivery_fee_pkr"], r["total_pkr"]), (500, 70, 570))
        self.assertIn("khata", r["payment"])
        first = receipts.send_receipt(self.s, oid)
        self.assertTrue(receipts.send_receipt(self.s, oid)["already_created"])
        self.assertIn("TOTAL", outbound.pending_approval(self.s)[-1]["body"])
        self.assertEqual(receipts.receipt(self.s, oid)["verify_code"], r["verify_code"])
        self.assertFalse(first["already_created"])

    def test_edit_window_reopens_then_expires(self):
        s = self.s
        oid = intake_message(s, "m1", "demo:judge", ACCEPTANCE_TEXT)["order_id"]
        intake_message(s, "m2", "demo:judge", "2")
        orders.set_credit_decision(s, oid, "approve")
        orders.confirm_order(s, oid)
        atta_after_confirm = s.conn.execute("SELECT quantity FROM stock WHERE sku='ATTA'").fetchone()[0]
        r = intake_message(s, "m3", "demo:judge", "aur 1 darjan anday bhi")
        self.assertEqual(r["order_id"], oid, "merged into the confirmed order, not a new one")
        self.assertEqual(r["order"]["status"], "pending_review")
        self.assertEqual(r["order"]["credit_status"], "requested", "owner re-approves the new udhaar amount")
        self.assertEqual(r["order"]["subtotal_pkr"], 500 + 360)
        self.assertEqual(s.conn.execute("SELECT quantity FROM stock WHERE sku='ATTA'").fetchone()[0], atta_after_confirm + 2)
        orders.set_credit_decision(s, oid, "approve")
        orders.confirm_order(s, oid)
        self.t.now += timedelta(minutes=edit_window.EDIT_MINUTES + 1)
        r2 = intake_message(s, "m4", "demo:judge", "1 litre doodh, Gali 4, shaam 6 baje, cash")
        self.assertNotEqual(r2["order_id"], oid, "after the window a new message is a new order")


if __name__ == "__main__":
    unittest.main()
