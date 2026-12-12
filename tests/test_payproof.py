import base64
import sys
import types
import unittest
from unittest import mock

import helpers  # noqa: F401  (adds repo root to sys.path)
from mohalla_run import payproof
from mohalla_run.errors import Conflict

from helpers import TempStore
from test_addons import delivered_judge_order

PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG demo bytes").decode()
SLIP = """DEMO WALLET
Payment successful
Rs 570.00
Sent to: Raju
From: Judge
Transaction ID: 4821993017
Date: 12 Dec 2026 10:42
SAMPLE SLIP - NOT A REAL RECEIPT"""


class ReadSlipTests(unittest.TestCase):
    def test_reads_amount_and_transaction_id_from_wallet_and_bank_text(self):
        self.assertEqual(payproof.read_slip(SLIP), {"amount_pkr": 570, "txid": "4821993017", "confidence": "high"})
        wallet = "Money Sent Successfully\nRs. 1,500.00\nFee: Rs. 0.00\nAvailable balance Rs 2,340\nTID: 0123 4567 890"
        self.assertEqual(payproof.read_slip(wallet)["amount_pkr"], 1500)
        self.assertEqual(payproof.read_slip(wallet)["txid"], "01234567890")
        bank = "Funds Transfer\nAmount PKR 2,000\nCharges PKR 15\nReference No. FT26346ABC123"
        self.assertEqual((payproof.read_slip(bank)["amount_pkr"], payproof.read_slip(bank)["txid"]), (2000, "FT26346ABC123"))
        self.assertEqual(payproof.read_slip("TID: 48219930I7\nRs 570")["txid"], "4821993017", "OCR I->1 fixed")
        self.assertEqual(payproof.read_slip("hello there")["confidence"], "none")


class PayproofFlowTests(unittest.TestCase):
    def setUp(self):
        self.t = TempStore()
        self.s = self.t.store
        delivered_judge_order(self.s)                      # judge owes Rs 570 after delivery

    def tearDown(self):
        self.t.close()

    def send(self, mid, text=SLIP, image=PNG):
        return payproof.submit(self.s, {"message_id": mid, "customer_id": "demo:judge", "image": image,
                                        "ocr_text": text, "ocr_engine": "Tesseract.js (browser)"})

    def test_screenshot_is_read_confirmed_with_one_tap_and_replied(self):
        r = self.send("img-1")["proof"]
        self.assertEqual((r["amount_pkr"], r["txid"], r["balance_pkr"], r["balance_after_pkr"]), (570, "4821993017", 570, 0))
        self.assertTrue(r["can_confirm"])
        self.assertTrue(self.send("img-1")["duplicate"], "WhatsApp retry of the same message adds nothing")
        with self.s.read() as c:
            self.assertEqual(c.execute("SELECT text FROM inbound_messages WHERE message_id='img-1'").fetchone()[0],
                             "📷 Payment screenshot")
        done = payproof.confirm(self.s, r["proof_id"])
        self.assertEqual(done["balance_pkr"], 0)
        with self.s.read() as c:
            reply = c.execute("SELECT status, body FROM drafts WHERE draft_id=?", (done["reply_draft_id"],)).fetchone()
        self.assertEqual(reply["status"], "sent")
        self.assertIn("Rs 570", reply["body"])
        self.assertTrue(payproof.confirm(self.s, r["proof_id"])["already_confirmed"], "second tap charges nothing")

    def test_reused_transaction_id_is_flagged_and_blocked(self):
        first = self.send("img-1")["proof"]
        payproof.confirm(self.s, first["proof_id"])
        again = self.send("img-2", image="data:image/png;base64," + base64.b64encode(b"other").decode())["proof"]
        self.assertIn("duplicate_txid", again["flags"])
        self.assertFalse(again["can_confirm"])
        with self.assertRaises(Conflict):
            payproof.confirm(self.s, again["proof_id"])
        self.assertEqual(payproof.reject(self.s, again["proof_id"])["proof"]["status"], "rejected")

    def test_unreadable_screenshot_waits_for_the_owner(self):
        with mock.patch.object(payproof, "_server_ocr", return_value=(None, None, None)):
            r = self.send("img-9", text="")["proof"]
        self.assertIn("unread", r["flags"])
        self.assertFalse(r["can_confirm"])
        self.assertEqual(payproof.confirm(self.s, r["proof_id"], amount_pkr=200)["balance_pkr"], 370)

    def test_already_confirmed_image_blocks_a_pending_copy(self):
        first = self.send("first", text="Amount: Rs 200")["proof"]
        copy = self.send("copy", text="Amount: Rs 200")["proof"]
        payproof.confirm(self.s, first["proof_id"])
        with self.assertRaisesRegex(Conflict, "screenshot was already used"):
            payproof.confirm(self.s, copy["proof_id"])

    def test_textract_engine_when_configured(self):
        fake = types.ModuleType("boto3")
        lines = [{"BlockType": "LINE", "Text": t} for t in SLIP.splitlines()]
        fake.client = mock.Mock(return_value=mock.Mock(detect_document_text=mock.Mock(return_value={"Blocks": lines})))
        with mock.patch.dict(sys.modules, {"boto3": fake}), mock.patch.dict("os.environ", {"PAYPROOF_OCR": "textract"}):
            r = self.send("img-5", text="")["proof"]
        self.assertEqual((r["engine"], r["amount_pkr"], r["txid"]), ("Amazon Textract", 570, "4821993017"))
        fake.client.assert_called_with("textract", region_name="eu-central-1")


if __name__ == "__main__":
    unittest.main()
