import unittest

from helpers import TempStore
from mohalla_run import orders, payments
from mohalla_run.errors import Conflict
from mohalla_run.intake import intake_message
from mohalla_run.whatsapp import accept_messages


class ReceiptMatchingTests(unittest.TestCase):
    def setUp(self):
        temporary = TempStore()
        self.addCleanup(temporary.close)
        self.store = temporary.store

    def order(self, message_id="order", customer="demo:guest"):
        result = intake_message(
            self.store, message_id, customer,
            "1 litre doodh, Gali 4, shaam 6 baje, JazzCash, private",
        )
        order_id = result["order_id"]
        orders.confirm_order(self.store, order_id)
        return order_id

    def test_receipt_claim_requires_exact_merchant_record(self):
        order = self.order()
        payments.receive_claim(self.store, "receipt", "demo:guest", "JazzCash TID SAMPLE1234", "1001")
        self.assertEqual(payments.claim_queue(self.store)["claims"][0]["status"], "not_found")
        with self.assertRaisesRegex(Conflict, "No matching"):
            payments.apply_claim(self.store, "receipt", order)
        payments.record_merchant_payment(self.store, "easypaisa", "SAMPLE1234", "370", "synthetic")
        self.assertEqual(payments.claim_queue(self.store)["claims"][0]["status"], "not_found")
        payments.record_merchant_payment(self.store, "jazzcash", "SAMPLE1234", "370.01", "synthetic")
        with self.assertRaisesRegex(Conflict, "differs"):
            payments.apply_claim(self.store, "receipt", order)

    def test_valid_match_cannot_be_reused(self):
        first = self.order()
        second = self.order("second", "demo:second")
        payments.record_merchant_payment(self.store, "jazzcash", "SAMPLE1234", "370", "synthetic")
        payments.receive_claim(self.store, "claim-1", "demo:guest", "JazzCash TID SAMPLE1234")
        self.assertFalse(payments.apply_claim(self.store, "claim-1", first)["duplicate"])
        self.assertTrue(payments.apply_claim(self.store, "claim-1", first)["duplicate"])
        payments.receive_claim(self.store, "claim-2", "demo:second", "JazzCash TID SAMPLE1234")
        self.assertEqual(payments.claim_queue(self.store)["claims"][0]["status"], "reference_used")
        with self.assertRaisesRegex(Conflict, "already applied"):
            payments.apply_claim(self.store, "claim-2", second)

    def test_whatsapp_image_and_reference_followup(self):
        image = {"type": "image", "id": "receipt", "from": "923001234567", "image": {"id": "1001"}}
        followup = {"type": "text", "id": "ref", "from": "923001234567",
                    "text": {"body": "Easypaisa Txn ID SAMPLE1234"}}
        for message in [image, followup, image, followup]:
            count = accept_messages(self.store, {
                "object": "whatsapp_business_account",
                "entry": [{"changes": [{"field": "messages", "value": {
                    "metadata": {"phone_number_id": "42"}, "messages": [message],
                }}]}],
            }, "42")
            self.assertEqual(count, 1)
        claim, = payments.claim_queue(self.store)["claims"]
        self.assertTrue(claim["screenshot_received"])
        self.assertEqual(claim["reference"], "SAMPLE1234")
        self.assertEqual(claim["status"], "not_found")

    def test_ocr_suggestion_requires_owner_and_independent_evidence(self):
        order = self.order()
        payments.receive_claim(self.store, "receipt-ocr", "demo:guest", media_id="1001")
        fields = payments.save_receipt_read(
            self.store, "receipt-ocr",
            "JazzCash\nTransaction ID: SAMPLE1234\nAmount sent: PKR 370.00\nFee: PKR 0.00",
        )
        self.assertEqual(fields, {"provider": "jazzcash", "reference": "SAMPLE1234", "amount_paisa": 37000})
        self.assertEqual(payments.claim_queue(self.store)["claims"][0]["status"], "missing_reference")
        payments.accept_receipt_read(self.store, "receipt-ocr")
        self.assertEqual(payments.claim_queue(self.store)["claims"][0]["status"], "not_found")
        with self.assertRaises(Conflict):
            payments.apply_claim(self.store, "receipt-ocr", order)
        payments.record_merchant_payment(self.store, "jazzcash", "SAMPLE1234", "370", "synthetic")
        payments.apply_claim(self.store, "receipt-ocr", order)
        with self.assertRaises(Conflict):
            payments.accept_receipt_read(self.store, "receipt-ocr")

    def test_ocr_leaves_ambiguous_fields_unset(self):
        result = payments.extract_receipt_fields(
            "JazzCash to Easypaisa\nTID 11111111\nBank reference 22222222\nAmount PKR 370\nTotal amount PKR 380"
        )
        self.assertEqual(result, {"provider": None, "reference": None, "amount_paisa": None})
        self.assertEqual(payments.extract_receipt_fields("Bank transfer\nRRN: 023456789123")["reference"],
                         "023456789123")
