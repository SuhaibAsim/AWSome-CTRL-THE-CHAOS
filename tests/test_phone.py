import unittest

import helpers  # noqa: F401  (adds repo root to sys.path)
from mohalla_run import outbound, phone
from mohalla_run.errors import ValidationError
from mohalla_run.intake import intake_message
from mohalla_run.orders import confirm_order, set_credit_decision

from helpers import ACCEPTANCE_TEXT, TempStore


class PhoneDemoTests(unittest.TestCase):
    def setUp(self):
        self.t = TempStore()
        self.s = self.t.store

    def tearDown(self):
        self.t.close()

    def statuses(self, cid):
        with self.s.read() as c:
            return [(r["kind"], r["status"]) for r in c.execute("SELECT kind, status FROM drafts WHERE recipient=? ORDER BY draft_id", (cid,))]

    def test_phone_customer_gets_replies_without_owner_tap_but_decisions_still_wait(self):
        r = phone.message(self.s, {"message_id": "p1", "customer_id": "demo:phone-ab12", "text": ACCEPTANCE_TEXT})
        self.assertEqual(self.statuses("demo:phone-ab12"), [("options", "sent")])
        phone.message(self.s, {"message_id": "p2", "customer_id": "demo:phone-ab12", "text": "2"})
        oid = r["order_id"]
        with self.assertRaises(Exception):
            confirm_order(self.s, oid)                      # udhaar still needs the owner's decision
        set_credit_decision(self.s, oid, "approve")
        confirm_order(self.s, oid)
        self.assertEqual(self.statuses("demo:phone-ab12")[-1], ("confirmation", "sent"))
        self.assertEqual(outbound.pending_approval(self.s), [])

    def test_laptop_customers_still_need_approval(self):
        intake_message(self.s, "m1", "demo:judge", ACCEPTANCE_TEXT)
        self.assertEqual(self.statuses("demo:judge"), [("options", "draft")])
        with self.assertRaises(ValidationError):
            phone.join(self.s, {"customer_id": "demo:judge"})   # only phone ids can switch to auto-reply
        self.assertIn("url", phone.link(self.s))

    def test_phone_join_cannot_enable_live_outbound(self):
        live = TempStore(outbound_mode="whatsapp")
        self.addCleanup(live.close)
        with self.assertRaisesRegex(ValidationError, "simulator only"):
            phone.join(live.store, {"customer_id": "demo:phone-ab12"})
        with live.store.tx() as c:
            c.execute("INSERT INTO meta(key, value) VALUES (?, ?)", (outbound.AUTO_REPLY_KEY, '["demo:phone-ab12"]'))
        intake_message(live.store, "live-order", "demo:phone-ab12", ACCEPTANCE_TEXT)
        self.assertEqual(outbound.pending_approval(live.store)[0]["status"], "draft")


if __name__ == "__main__":
    unittest.main()
