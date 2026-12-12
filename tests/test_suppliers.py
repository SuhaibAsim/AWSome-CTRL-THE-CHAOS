import unittest

import helpers  # noqa: F401  (adds repo root to sys.path)
from mohalla_run import insights, outbound, suppliers
from mohalla_run.errors import Conflict

from helpers import TempStore


class SupplierTests(unittest.TestCase):
    def setUp(self):
        self.t = TempStore()
        self.s = self.t.store

    def tearDown(self):
        self.t.close()

    def stock(self, sku):
        return self.s.conn.execute("SELECT quantity FROM stock WHERE sku=?", (sku,)).fetchone()[0]

    def test_low_stock_and_pulse_picks_become_an_approved_po(self):
        s = self.s
        self.assertEqual(suppliers.suggestions(s)["lines"], [], "full stock: nothing to reorder")
        suppliers.busy_week(s)
        insights.toggle_reorder(s, "COLA_NEXT_1_5L")
        groups = {g["supplier"]["supplier_id"]: g for g in suppliers.suggestions(s)["by_supplier"]}
        staples = groups["supplier:staples"]["lines"]
        self.assertIn(("ATTA", 51.0), [(l["key"], l["qty"]) for l in staples])
        self.assertIn("COLA_NEXT_1_5L", [l["key"] for l in groups["supplier:fmcg"]["lines"]])
        po = suppliers.create_po(s, "supplier:staples")
        self.assertTrue(po["requires_approval"])
        d = next(x for x in outbound.pending_approval(s) if x["draft_id"] == po["draft_id"])
        self.assertEqual((d["kind"], d["recipient_kind"]), ("purchase_order", "supplier"))
        self.assertIn("51 kg Atta", d["body"])
        self.assertNotIn("supplier:staples", [g["supplier"]["supplier_id"] for g in suppliers.suggestions(s)["by_supplier"]],
                         "items already on order are not suggested twice")
        with self.assertRaises(Conflict):
            suppliers.receive_po(s, po["po_id"])           # not approved yet
        outbound.approve_draft(s, po["draft_id"])
        before = self.stock("ATTA")
        r = suppliers.receive_po(s, po["po_id"])
        self.assertEqual(self.stock("ATTA"), before + 51)
        self.assertTrue(r["stock_added"])
        self.assertTrue(suppliers.receive_po(s, po["po_id"])["already_received"])
        self.assertEqual(self.stock("ATTA"), before + 51, "receiving twice does not double the stock")


if __name__ == "__main__":
    unittest.main()
