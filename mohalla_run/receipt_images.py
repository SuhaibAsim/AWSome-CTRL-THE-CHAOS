"""Read WhatsApp receipt images using the shop's existing Meta integration."""
from __future__ import annotations

import json
import os
import re
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .errors import IntegrationError

MAX_IMAGE_BYTES = 5 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _text_or_image(opener, url, token, limit):
    request = Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with opener.open(request, timeout=5) as response:
            data = response.read(limit + 1)
    except (ValueError, URLError, OSError) as exc:
        raise IntegrationError("WhatsApp media could not be read. Try uploading the screenshot in the shop queue.") from exc
    if len(data) > limit:
        raise IntegrationError("WhatsApp receipt exceeds the supported image size.")
    return data


def _trusted_media_url(value):
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value)
        return (url.scheme == "https" and url.hostname == "lookaside.fbsbx.com"
                and url.port in (None, 443) and not url.username and not url.password and not url.fragment)
    except ValueError:
        return False


def fetch_image(media_id):
    token = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
    version = os.getenv("WHATSAPP_GRAPH_API_VERSION", "")
    phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
    if not (token and re.fullmatch(r"v\d{1,3}\.\d{1,3}", version)
            and re.fullmatch(r"\d{1,32}", phone_id)):
        raise IntegrationError("Configure Meta media access or upload the screenshot directly.")
    if not isinstance(media_id, str) or not re.fullmatch(r"\d{1,32}", media_id):
        raise IntegrationError("This claim has no supported WhatsApp image.")
    opener = build_opener(NoRedirect())
    metadata_url = f"https://graph.facebook.com/{version}/{media_id}?" + urlencode({"phone_number_id": phone_id})
    try:
        metadata = json.loads(_text_or_image(opener, metadata_url, token, 16384))
        url = metadata.get("url") if isinstance(metadata, dict) else None
    except (ValueError, UnicodeError) as exc:
        raise IntegrationError("Could not read WhatsApp media metadata.") from exc
    if not _trusted_media_url(url):
        raise IntegrationError("WhatsApp returned an unexpected media URL.")
    image = _text_or_image(opener, url, token, MAX_IMAGE_BYTES)
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        return image, "image/png"
    if image.startswith(b"\xff\xd8\xff"):
        return image, "image/jpeg"
    raise IntegrationError("Only PNG and JPEG payment screenshots are supported.")
