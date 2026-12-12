# Real WhatsApp, end to end (optional)

Without this setup, the demo inbox and the live page (`/static/live.html`) simulate WhatsApp through the
same intake contract. This guide connects a real phone. It takes about 30–40 minutes the first time.

## What runs where

| Terminal | Command | Role |
|----------|---------|------|
| 1 | `py run.py` | app + shop screens (keep port 8000 **private**: it has no login) |
| 2 | `py -m mohalla_run.whatsapp` | signed webhook on `127.0.0.1:8001/webhook/whatsapp` (inbound) |
| 3 | `cloudflared tunnel --url http://127.0.0.1:8001` (or `ngrok http 8001`) | public HTTPS URL for Meta; tunnel **only** port 8001 |
| 4 | `py -m mohalla_run.wa_sender` | sends replies that a person approved (outbound) |

## Meta steps

1. In developers.facebook.com, create an app and add the **WhatsApp** product. Meta creates a free
   **test number**.
2. Open **WhatsApp → API Setup** and copy the **Phone number ID**. Click **Generate access token**. A
   temporary token lasts under a day, which is fine for today.
3. In the **To** field, add each phone that will act as a customer. The limit is **5 numbers**, and each
   phone receives a verification code on WhatsApp.
4. Under **App settings → Basic**, copy the **App secret**.
5. Add these lines to `.env`. Never commit this file.
   ```
   OUTBOUND_MODE=whatsapp
   WHATSAPP_ACCESS_TOKEN=...
   WHATSAPP_PHONE_NUMBER_ID=...
   WHATSAPP_APP_SECRET=...
   WHATSAPP_VERIFY_TOKEN=pick-any-random-string
   ```
6. Start terminals 1–4. In **WhatsApp → Configuration → Webhook**, set:
   * Callback URL: `https://<your-tunnel-host>/webhook/whatsapp`
   * Verify token: the same `WHATSAPP_VERIFY_TOKEN`

   Then **Verify and save**, and subscribe to the **messages** field.
7. From an allow-listed phone, send an order to the test number, e.g.
   `2 kilo atta aur 1 litre doodh, Gali 4, shaam 6 baje, kal pay karunga`.
8. Approve the reply in the Shop queue or on the live page. It arrives on the phone with two buttons,
   **1 · Private** and **2 · Shared slot**, and tapping one comes back through the webhook.

## Rules you will hit

* WhatsApp only allows normal replies within **24 hours** of the customer's last message. The customer
  must message first. Anything later needs an approved template.
* Test numbers can only message the allow-listed phones.
* If something fails, the reason appears in the activity feed (`send_failed`), e.g. *token expired*,
  *number not on the recipient list*, or *outside the 24-hour window*. The sender retries with backoff.
* Synthetic recipients (`demo:*`, `supplier:*`, `creator:*`) are never sent to WhatsApp. They go to the
  demo inbox. With `OUTBOUND_MODE=whatsapp`, approved replies, including those to demo customers on the
  live page, wait until terminal 4 delivers them, so keep the sender running. To go back to pure demo mode,
  set `OUTBOUND_MODE=demo` and restart `run.py`.
* The access token is a secret. Keep it only in `.env`, and never in a screenshot, the video or Git.
