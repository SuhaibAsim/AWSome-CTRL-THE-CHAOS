# Mohalla Run: a one-page guide for judges

**In one line:** a kiryana shop takes grocery orders on WhatsApp in English, Roman Urdu or Urdu. Nearby
orders share one rider run, so each household pays less for delivery, and udhaar (credit) goes into a
khata only after the owner approves it. The order is entered once and flows to the queue, the rider,
the khata, the receipt and the stock.

All shop, customer, rider, supplier and creator data is **synthetic and labelled**.

## Run it (about 1 minute)

Needs Python 3.9 or newer. The demo has no dependencies; S3 mode also needs `boto3`.

```
py run.py --reset          # Windows  (python3 run.py --reset on macOS / Linux)
```

Open **http://127.0.0.1:8000/static/live.html**: the WhatsApp simulator on the left, the shop's command
center on the right. Tests: `py -m unittest discover -s tests`.

## The three-minute path

1. On the phone, type `2 kilo atta aur 1 litre doodh, Gali 4, shaam 6 baje, kal pay karunga`. The app
   parses a reviewable order at catalog prices (Rs 500, Gali 4, 6 PM today, pay later) and flags the
   udhaar request for the owner.
2. **Add 2 neighbours**. Three separate trips would cost Rs 450, and the shared run costs Rs 210 (Rs 70
   each). **Approve the run**, which publishes the rider manifest to S3.
3. The rider marks the order **delivered**. The khata shows one Rs 570 udhaar entry, and the receipt is
   ready to send.
4. **Replay** the same message and repeat the delivery. Nothing is duplicated: no second order, no
   second charge.
5. **Pay by screenshot.** Tap 📎 and choose **Payment slip** (a clearly marked demo slip). OCR reads Rs 570 and
   the transaction ID, the owner taps **Confirm**, and the khata shows PAID. Choose **Same slip** to see a reused
   transaction ID get blocked.

## What's real, what's demo-only, and what's awaiting integration

| Area | Status |
|------|--------|
| Intake contract, parser (EN / Roman Urdu / Urdu), pricing, shared runs, khata, duplicate safety | Real and covered by unit tests |
| AWS S3: rider manifests and opt-in Pulse totals | Real when `MANIFEST_PUBLISHER=s3`. Private bucket with server-side encryption; the app needs only `PutObject`/`GetObject` under `manifests/` |
| WhatsApp: signed webhook (inbound) and sender for approved replies | Real with a Meta test number ([WHATSAPP_SETUP.md](WHATSAPP_SETUP.md)). On stage, the simulator uses the same intake |
| Voice orders | The browser transcribes speech (Chrome, online) and the parser handles the text. Real WhatsApp voice notes need a speech-to-text service (roadmap) |
| Payment screenshots | The customer sends a screenshot, and OCR reads the amount and transaction ID: Tesseract.js in the browser, or Amazon Textract with `PAYPROOF_OCR=textract`. The owner confirms with one tap, and a reused transaction ID is blocked. There is no live JazzCash, Raast or bank verification, and real WhatsApp images still need the media-download step |
| Mohalla Pulse network, suppliers, creators, demo fans and khata history | Synthetic demo data with real logic, clearly labelled on every screen |

## Screens

`/static/live.html` command center · `/` shop app (inbox, queue, rider, khata) · `/owner` dashboard ·
`/online` storefront, QR and Google listing draft · `/static/khata.html` who owes what, plus reminders ·
`/static/pulse.html` cross-shop trends · `/static/suppliers.html` purchase orders ·
`/static/creators.html` local creator campaigns · `/static/receipt.html?order=1` receipt.

## Responsible design

* **A person approves anything that spends money or messages someone**: replies, reminders, purchase
  orders, creator proposals. Udhaar is never automatic.
* **Privacy by screen.** The rider sees the address, items and time, but never udhaar. The storefront
  shows only the catalog and stock. Pulse shares weekly totals only if the shop opts in. The owner sees
  the exact JSON before it is shared, and an item appears only when at least 5 shops sell it. Creators
  never see customer data.
* **Duplicate-safe.** Message IDs and ledger idempotency keys make WhatsApp retries harmless.
* **No secrets in Git.** `.env` is ignored, and `.env.example` documents every setting.

## Where to look in the code

`mohalla_run/intake.py`: the single intake contract that every channel calls ·
`parser.py`: a deterministic parser, plus an optional AI parser whose output is validated against the
catalog · `pricing.py`, `runs.py`, `manifest.py`: shared runs and the S3 manifest · `ledger.py`,
`khata.py`: udhaar and reminders · `wa_sender.py`, `whatsapp.py`: Cloud API · `docs/CONTRACTS.md`: the
intake and manifest contracts.
