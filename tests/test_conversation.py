import unittest

from helpers import ACCEPTANCE_TEXT, TempStore
from mohalla_run import outbound
from mohalla_run.intake import intake_message


class ConversationTests(unittest.TestCase):
    def setUp(self):
        temp = TempStore()
        self.addCleanup(temp.close)
        self.store = temp.store

    def send(self, message_id, message, customer_id="demo:guest"):
        return intake_message(self.store, message_id, customer_id, message, source="whatsapp")

    def draft_body(self, result):
        draft_id, = result["draft_ids"]
        return next(draft["body"] for draft in outbound.pending_approval(self.store)
                    if draft["draft_id"] == draft_id)

    def test_screenshot_conversation_then_order(self):
        self.send("one", "hello")
        result = self.send("two", "talk to me in english")
        self.assertEqual(result["action"], "language_changed")
        self.assertIsNone(result["order_id"])
        self.assertIn("reply in English", self.draft_body(result))
        self.assertEqual(len(outbound.pending_approval(self.store)), 1)
        self.assertTrue(self.send("two", "talk to me in english")["duplicate"])

        feedback = "youre telling back the same message again and again"
        self.assertIn("shopkeeper can review", self.draft_body(self.send("three", feedback)))
        self.assertEqual(self.send("four", feedback)["draft_ids"], [])

        order = self.send("five", ACCEPTANCE_TEXT)
        self.assertEqual(order["order"]["subtotal_pkr"], 500)
        self.assertIn("Reply with 1 or 2", self.draft_body(order))

    def test_open_order_refreshes_without_changing_items(self):
        order = self.send("one", "1 litre doodh")
        switched = self.send("two", "Please reply in English.")
        self.assertEqual(switched["order_id"], order["order_id"])
        self.assertEqual(switched["order"]["lines"], order["order"]["lines"])
        self.assertIn("Please clarify", self.draft_body(switched))
        self.assertEqual(len(outbound.pending_approval(self.store)), 1)
        reverted = self.send("three", "reply in Roman Urdu")
        self.assertIn("Bas yeh bata dein", self.draft_body(reverted))

    def test_unrecognized_messages_do_not_repeat(self):
        first = self.send("one", "hello")
        self.assertIn("Assalam", self.draft_body(first))
        self.assertEqual(self.send("two", "hello again")["draft_ids"], [])
        other = self.send("three", "hello", "demo:other")
        self.assertIn("Assalam", self.draft_body(other))
