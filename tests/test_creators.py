import unittest
from datetime import timedelta

import helpers  # noqa: F401  (adds repo root to sys.path)
from mohalla_run import creators, outbound
from mohalla_run.errors import Conflict
from mohalla_run.intake import intake_message

from helpers import TempStore


class CreatorTests(unittest.TestCase):
    def setUp(self):
        self.t = TempStore()
        self.s = self.t.store

    def tearDown(self):
        self.t.close()

    def test_matching_prefers_local_reach_and_depends_on_shop_type(self):
        kiryana = creators.overview(self.s)["matches"]
        self.assertEqual(kiryana[0]["code"], "VLOGDEAL")
        big = next(m for m in kiryana if m["code"] == "AMMIJI")
        self.assertGreater(big["followers"], kiryana[0]["followers"] * 10)
        self.assertLess(big["score"], kiryana[0]["score"], "followers alone do not win")
        self.assertEqual(creators.overview(self.s, "food_stall")["matches"][0]["code"], "KHANAPRO")

    def test_proposal_needs_approval_then_codes_are_credited_with_return(self):
        r = creators.propose(self.s, "creator:vlogdeal", commission_pct=5)
        cp = creators.overview(self.s)["campaigns"][0]
        self.assertEqual((cp["status"], cp["results"]["spend_pkr"]), ("awaiting_approval", 0))
        draft = next(d for d in outbound.pending_approval(self.s) if d["draft_id"] == r["draft_id"])
        self.assertIn("#ad", draft["body"])
        self.assertIn("VLOGDEAL", draft["body"])
        with self.assertRaises(Conflict):
            creators.simulate_fans(self.s, r["campaign_id"])  # no traffic before a person approves
        with self.assertRaises(Conflict):
            creators.propose(self.s, "creator:vlogdeal")       # one open campaign per creator
        outbound.approve_draft(self.s, r["draft_id"])

        intake_message(self.s, "m-other", "demo:someone", "1 kilo cheeni, Gali 3, shaam 7 baje, cash")  # no code
        sim = creators.simulate_fans(self.s, r["campaign_id"])
        self.assertEqual((len(sim["added_order_ids"]), sim["needs_review"]), (3, []))
        again = creators.simulate_fans(self.s, r["campaign_id"])
        self.assertEqual((again["added_order_ids"], again["duplicates"]), ([], 3), "replay is idempotent")

        cp = creators.overview(self.s)["campaigns"][0]
        res = cp["results"]
        self.assertEqual(cp["status"], "live")
        self.assertEqual((res["messages"], res["won"], res["new_customers"]), (3, 3, 3))
        self.assertGreater(res["revenue_pkr"], 0)
        self.assertGreater(res["margin_pkr"], 0)
        self.assertEqual(res["commission_owed_pkr"], 0, "commission is owed only on delivered orders")
        self.assertEqual(res["commission_pending_pkr"], round(res["revenue_pkr"] * 0.05))
        self.assertEqual(res["spend_pkr"], 2500 + res["commission_pending_pkr"])
        self.assertEqual(res["net_pkr"], res["margin_pkr"] - res["spend_pkr"])
        with self.s.read() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM drafts WHERE status='draft' AND recipient LIKE 'demo:fan%'")
                             .fetchone()[0], 0, "synthetic fans never get real messages")

        self.t.now += timedelta(hours=2)
        self.assertFalse(creators.end_campaign(self.s, r["campaign_id"])["already_closed"])
        self.t.now += timedelta(hours=1)
        intake_message(self.s, "late", "demo:late-fan", "VLOGDEAL 1 kilo atta, Gali 2, shaam 6 baje, cash")
        self.assertEqual(creators.overview(self.s)["campaigns"][0]["results"]["messages"], 3, "ended campaigns stop counting")


if __name__ == "__main__":
    unittest.main()
