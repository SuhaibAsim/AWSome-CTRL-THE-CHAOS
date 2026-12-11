import json
import os
import unittest
from unittest.mock import patch

import helpers  # noqa: F401
from mohalla_run import receipt_images
from mohalla_run.errors import IntegrationError


class ReceiptMediaTests(unittest.TestCase):
    settings = {"WHATSAPP_ACCESS_TOKEN": "test-token", "WHATSAPP_GRAPH_API_VERSION": "v23.0",
                "WHATSAPP_PHONE_NUMBER_ID": "1234"}

    @patch.dict(os.environ, settings)
    def test_uses_phone_scoped_lookup_and_trusted_download(self):
        url = "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=5678"
        png = b"\x89PNG\r\n\x1a\nfixture"
        with patch.object(receipt_images, "_text_or_image",
                          side_effect=[json.dumps({"url": url}).encode(), png]) as get:
            self.assertEqual(receipt_images.fetch_image("5678"), (png, "image/png"))
        self.assertEqual(get.call_args_list[0].args[1],
                         "https://graph.facebook.com/v23.0/5678?phone_number_id=1234")
        self.assertEqual(get.call_args_list[1].args[1], url)

    @patch.dict(os.environ, settings)
    def test_token_is_not_forwarded_to_other_hosts(self):
        with patch.object(receipt_images, "_text_or_image",
                          return_value=b'{"url":"https://lookaside.fbsbx.com.example.org/images"}') as get:
            with self.assertRaisesRegex(IntegrationError, "unexpected media URL"):
                receipt_images.fetch_image("5678")
        self.assertEqual(get.call_count, 1)
