import hashlib
import hmac
import io
import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import Mock

from helpers import ACCEPTANCE_TEXT, TempStore
from mohalla_run.errors import ValidationError
from mohalla_run.manifest import S3ManifestPublisher
from mohalla_run.whatsapp import make_webhook


class S3PublisherTests(unittest.TestCase):
    def test_encrypted_upload_and_readback(self):
        publisher = S3ManifestPublisher("private-bucket", "demo/manifests")
        publisher.client = Mock()
        manifest = {"run_id": 7, "label": "آرڈر"}
        ref = publisher.publish(manifest)
        self.assertEqual(ref, "s3://private-bucket/demo/manifests/run-00007.json")
        params = publisher.client.put_object.call_args.kwargs
        self.assertEqual(params["ServerSideEncryption"], "AES256")
        self.assertEqual(params["ContentType"], "application/json")
        publisher.client.get_object.return_value = {"Body": io.BytesIO(params["Body"])}
        self.assertEqual(publisher.open(ref), manifest)
        publisher.client.get_object.assert_called_once_with(
            Bucket="private-bucket", Key="demo/manifests/run-00007.json"
        )
        with self.assertRaises(ValidationError):
            publisher.open("s3://private-bucket/demo/manifests/../ledger.json")


class WhatsAppWebhookTests(unittest.TestCase):
    def setUp(self):
        self.temp = TempStore()
        self.server = make_webhook(self.temp.store, 0, "verify", "secret", "42")
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()
        self.temp.close()

    def test_verification_and_unexposed_dashboard(self):
        with urlopen(self.url + "/webhook/whatsapp?hub.mode=subscribe&hub.verify_token=verify&hub.challenge=123") as res:
            self.assertEqual(res.read(), b"123")
        with self.assertRaises(HTTPError) as result:
            urlopen(self.url + "/api/ledger")
        self.assertEqual(result.exception.code, 404)

    def test_signed_replay_uses_intake_idempotency(self):
        payload = {
            "object": "whatsapp_business_account",
            "entry": [{"changes": [{"field": "messages", "value": {
                "metadata": {"phone_number_id": "42"},
                "messages": [{"id": "wamid.test", "from": "923001234567",
                              "type": "text", "text": {"body": ACCEPTANCE_TEXT}}],
            }}]}],
        }
        data = json.dumps(payload).encode()
        signature = "sha256=" + hmac.new(b"secret", data, hashlib.sha256).hexdigest()
        webhook_url = self.url + "/webhook/whatsapp"
        with self.assertRaises(HTTPError) as result:
            urlopen(Request(webhook_url, data=data))
        self.assertEqual(result.exception.code, 403)
        for _ in range(2):
            with urlopen(Request(webhook_url, data=data, headers={"X-Hub-Signature-256": signature})) as res:
                self.assertEqual(json.load(res), {"accepted": 1})
        with self.temp.store.read() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 1)
