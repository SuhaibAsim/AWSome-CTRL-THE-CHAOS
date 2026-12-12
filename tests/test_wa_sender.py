import unittest

import helpers  # noqa: F401  (adds repo root to sys.path)
from mohalla_run import outbound
from mohalla_run.intake import intake_message
from mohalla_run.wa_sender import Sender, SendError, describe

from helpers import ACCEPTANCE_TEXT, TempStore

REAL = "923000000001"   # synthetic test number


class SenderTests(unittest.TestCase):
    def setUp(self):
        self.t = TempStore(outbound_mode="whatsapp")
        self.s = self.t.store
        self.calls = []

    def tearDown(self):
        self.t.close()

    def ok(self, url, headers, body, timeout):
        self.calls.append((url, headers, body))
        return {"messages": [{"id": "wamid.OUT1"}]}

    def test_approved_options_go_out_as_reply_buttons(self):
        intake_message(self.s, "wamid.IN1", REAL, ACCEPTANCE_TEXT)
        d = outbound.pending_approval(self.s)[0]
        sender = Sender(self.s, "TOKEN", "12345", transport=self.ok)
        self.assertEqual(sender.run_once()["sent"], 0, "nothing goes out before a person approves")
        outbound.approve_draft(self.s, d["draft_id"])
        self.assertEqual(sender.run_once()["sent"], 1)
        url, headers, body = self.calls[0]
        self.assertTrue(url.endswith("/12345/messages"))
        self.assertEqual(headers["Authorization"], "Bearer TOKEN")
        self.assertEqual((body["to"], body["type"]), (REAL, "interactive"))
        self.assertEqual([b["reply"]["id"] for b in body["interactive"]["action"]["buttons"]], ["1", "2"])
        self.assertEqual(outbound.pending_sends(self.s), [])
        self.assertEqual(sender.run_once()["sent"], 0, "already sent - not sent twice")

    def test_demo_recipients_go_to_demo_inbox(self):
        intake_message(self.s, "m1", "demo:judge", ACCEPTANCE_TEXT)
        outbound.approve_draft(self.s, outbound.pending_approval(self.s)[0]["draft_id"])
        stats = Sender(self.s, "", "", transport=self.ok).run_once()
        self.assertEqual((stats["demo"], self.calls), (1, []))

    def test_failure_is_logged_and_retried_later(self):
        intake_message(self.s, "wamid.IN1", REAL, ACCEPTANCE_TEXT)
        outbound.approve_draft(self.s, outbound.pending_approval(self.s)[0]["draft_id"])

        def fail(url, headers, body, timeout):
            raise SendError(400, 131047, "Re-engagement message")
        sender = Sender(self.s, "TOKEN", "12345", transport=fail)
        self.assertEqual(sender.run_once(now=1000)["failed"], 1)
        self.assertEqual(sender.run_once(now=1001)["failed"], 0, "backs off instead of hammering the API")
        self.assertEqual(len(outbound.pending_sends(self.s)), 1, "still approved, will retry")
        note = self.s.conn.execute("SELECT note FROM drafts").fetchone()[0]
        self.assertIn("24-hour", note)
        sender.transport = self.ok
        self.assertEqual(sender.run_once(now=1100)["sent"], 1)
        self.assertIn("recipient list", describe(SendError(400, 131030, "x")))


if __name__ == "__main__":
    unittest.main()
