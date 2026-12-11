# Mohalla Run

**Three kiryana orders. One neighborhood delivery run.** Mohalla Run turns English, Roman Urdu,
and Urdu grocery messages into reviewable orders, groups nearby customers into a shared delivery
slot, and keeps the shopkeeper in control of udhaar and payment matching.

*Karobar, Redefined* · **01 Orders & Operations** · **02 Customers**

| Watch for | What the sample demo shows |
|---|---|
| One rider takes three orders | Separate trips total **Rs 450**. The shared run costs **Rs 210**, or **Rs 70 per household**. |
| One delivery posts one udhaar entry | The sample order posts **Rs 570**. Replaying the message or delivery never posts it twice. |
| One reference can settle one order | A shopkeeper compares a JazzCash or Easypaisa reference with a separate merchant-side record and the exact order amount. |

**Run locally with `python run.py`.** The demo uses labelled synthetic data and runs without API credentials.
The suite passes **47 tests**. For live AWS proof, approve a run with Amazon S3 configured and reopen its
`s3://` manifest. The SDK path has automated coverage with a mock. Live S3 readback is pending.

---

## Run it (one command)

```bash
python run.py            # Windows: py run.py
```

Then open **http://localhost:8000**. You need Python 3.9 or newer and nothing else: no `pip install`,
no database server, no build step. Data persists in `data/mohalla_run.db` (git-ignored).

| Option | What it does |
|--------|--------------|
| `python run.py --reset` | start again from the synthetic seed (also a **Reset demo data** button in the footer) |
| `python run.py --host 0.0.0.0` | lets a phone on the same Wi-Fi open the rider view at `http://<laptop-ip>:8000/#rider` |
| `python run.py --port 9000` | use another port |

Optional settings (AI parser, S3, WhatsApp modes) go in a local `.env`; copy `.env.example`. The demo
needs none of them.

## The acceptance demo (about 2 minutes)

1. **Inbox**: type, or tap the first example: `2 kilo atta aur 1 litre doodh, Gali 4, shaam 6 baje, kal pay karunga.`
   The right panel shows a reviewable order priced from the catalog: Atta 2 kg × Rs 140 = **Rs 280**,
   Doodh 1 litre × Rs 220 = **Rs 220**, items **Rs 500**, Gali 4 → Zone A, today 6–7 PM, and
   **udhaar requested**. "kal pay karunga" is read as *pay tomorrow*, not *deliver tomorrow*. The
   Urdu-script and English versions of the same message parse the same way.
2. **Shop queue**: the reply offering **1 · Private (Rs 150)** or **2 · Shared slot** is a draft.
   **Approve & send** it; nothing reaches a customer without a person approving it.
3. **Inbox**: tap **2 · Shared slot**.
4. **Shop queue**: **Approve udhaar** (credit is never automatic), then **Confirm order**, then
   **+ Add 2 seeded neighbors (demo)**. Two synthetic neighbor messages go through the same intake function
   for the same zone and slot.
5. **Delivery runs**: separate trips 3 × Rs 150 = **Rs 450**; shared run Rs 120 + Rs 30 × 3 = Rs 210,
   which is **Rs 70 per household**; total savings **Rs 240** (labelled sample pricing rule).
   Pick a rider, then **Approve run & assign rider**. The manifest reference
   `local://manifests/run-00001.json` appears; **Open manifest** reopens it.
6. **Rider run** (try it on a phone): three stops sorted by gali. The judge's stop says *No cash to collect*,
   and there is no credit information anywhere. **Mark delivered**.
7. **Khata**: exactly **one udhaar entry, Rs 570** (items Rs 500 + shared delivery Rs 70). Record a
   partial repayment of Rs 200, and the running balance drops to **Rs 370**.
8. **No duplicates**: in the Inbox, **Replay last message (same message ID)** shows *Duplicate – ignored*.
   On the rider screen, tapping *delivered* again shows *Already delivered – no duplicate charge*.
   The khata still has one sale entry.

| Inbox → parsed order | Shop queue → fee comparison | Rider (mobile) | Khata |
|---|---|---|---|
| ![inbox](docs/screenshots/1-inbox-parsed-order.png) | ![shop](docs/screenshots/2-shop-queue-fee-comparison.png) | ![rider](docs/screenshots/3-rider-run-mobile.png) | ![khata](docs/screenshots/4-khata-ledger.png) |

## How it works

```
WhatsApp webhook ─┐
Demo inbox ───────┴─▶ intake_message(message_id, customer_id, text)   idempotent on message_id
                         │  parser: AI if configured → deterministic fallback (EN / Roman Urdu / Urdu)
                         ▼
                    order: catalog SKUs, quantities, area→zone, 1-hour slot, payment, delivery choice
                    prices/stock/totals computed in code · clarifications for missing/ambiguous fields
                         │  every reply = DRAFT → human approves (outbound.py)
                         ▼
   shopkeeper: approve udhaar? → confirm (reserves stock) → run proposals (confirmed + unassigned,
   same zone + same slot) → approve run + rider → ManifestPublisher.publish() → manifest_ref
                         ▼
   rider: stop list → delivered (idempotent) → udhaar posted ONCE to the ledger (unique key per order)
```

| Module | Responsibility |
|--------|----------------|
| `mohalla_run/intake.py` | **Intake contract**: one entry point for every inbound message |
| `mohalla_run/parser.py` | deterministic parser for the demo catalog (English, Roman Urdu, Urdu script) |
| `mohalla_run/ai_parser.py` | optional AI parser (Anthropic or OpenAI-compatible), validated against the catalog |
| `mohalla_run/orders.py` | pricing from catalog data, clarifications, reply merging, credit decision, confirm/cancel |
| `mohalla_run/pricing.py` | labelled sample delivery pricing rule |
| `mohalla_run/runs.py` | zone + slot grouping, run approval, rider-safe stops, delivery |
| `mohalla_run/manifest.py` | **Manifest publisher contract**: local mode and private S3 |
| `mohalla_run/outbound.py` | **Outbound drafts contract**: human approval before any customer message |
| `mohalla_run/ledger.py` | append-only udhaar ledger, partial repayments, running balance |
| `mohalla_run/payments.py` | payment receipt claims, merchant record matching, single-use application |
| `mohalla_run/views.py` | role-scoped read models (shop, customer thread, rider): the privacy boundary |
| `mohalla_run/server.py` | stdlib HTTP API and static web app |
| `static/` | single-page UI: Inbox, Shop queue, Rider run, Khata (mobile-friendly, no build step) |
| `sample_data/` | **synthetic** catalog (17 SKUs, PKR prices, stock), zones, customers, riders, pricing rule |

## Optional live integrations

Full details, payloads and the manifest schema are in **[docs/CONTRACTS.md](docs/CONTRACTS.md)**.

**Amazon S3.** Install `boto3` with `python -m pip install boto3`. Set `MANIFEST_PUBLISHER=s3`,
`S3_MANIFEST_BUCKET` and `AWS_REGION` in `.env`. Use a private bucket with Block Public Access on and AWS
credentials from the standard SDK credential chain. The app identity needs `s3:PutObject` and `s3:GetObject`
on the configured prefix only. Use a fresh `S3_MANIFEST_PREFIX` for each separate demo database to avoid
reusing run IDs. Approve a run in Shop Queue, check its `s3://` reference and select **Open manifest** to
verify server-side readback. A failed upload rolls back the local approval. S3 is the only AWS service.

**WhatsApp intake.** Set `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET` and `WHATSAPP_PHONE_NUMBER_ID`.
Run `python -m mohalla_run.whatsapp` beside `python run.py` with the same `.env` and database.
Forward only port 8001 through an HTTPS proxy or tunnel, and use its `/webhook/whatsapp` path as the
Meta callback. Keep the app port private. Subscribe to the messages field for your test number.
The webhook validates Meta's signature and filters by the configured business phone number ID.
Use test accounts and synthetic order details. The sender is still pending, and the default
`OUTBOUND_MODE=demo` shows approved replies in the demo inbox.

## Status: tested vs demo-only vs awaiting integration

| Path | Status |
|------|--------|
| Intake contract, duplicate-safe `message_id` | ✅ Tested (unit + HTTP) |
| Deterministic parser: English, Roman Urdu, Urdu script; units (kg, gram, pao, litre, dozen, pieces); number words; "kal pay karunga" vs "kal shaam"; ambiguous "daal"; unknown items | ✅ Tested |
| Clarifications for missing or ambiguous items, quantity, area, time, payment; stock and zone checks | ✅ Tested |
| Catalog pricing, stock reservation on confirm, restore on cancel | ✅ Tested |
| Private vs shared fee comparison, zone + slot grouping, run approval (idempotent) | ✅ Tested |
| Explicit udhaar approval; ledger posted once on delivery; partial repayments; running balance | ✅ Tested |
| Repeated delivery and replayed inbound message are both no-ops | ✅ Tested |
| Rider view, rider delivery response, manifest and group post contain no credit data | ✅ Tested |
| Outbound drafts: approve / edit / discard / supersede; `whatsapp` mode pending → sent | ✅ Tested |
| Local manifest publish + reopen | ✅ Tested (**demo mode**) |
| Web UI end to end (headless Chromium click-through, no console errors) | ✅ Checked, not in the unit suite |
| AI parser | ⚙️ Implemented; response handling tested with a mocked provider; **live call untested** (needs credentials) |
| Demo inbox, "Add 2 seeded neighbors", "Reset demo data", group-post copy to clipboard | 🎭 **Demo-only** |
| WhatsApp Cloud API intake | Signed HTTP fixtures tested locally. Live Meta delivery unverified. |
| WhatsApp Cloud API outbound sender | Pending. Human-approved drafts are available locally. |
| S3 manifest storage (`S3ManifestPublisher`) | SDK calls and readback tested with a mock. Live AWS unverified. |
| Voice notes, Punjabi, Pashto | ❌ Not started (deferred until the core loop is solid) |

## Payment receipt checks

Send a WhatsApp screenshot to the shop or include a caption such as `JazzCash TID SAMPLE1234`.
In **Shop queue → Payment receipt checks**, the owner can read the attached image or select their
own copy of it. Receipt OCR runs in the browser with vendored Tesseract.js. The owner reviews the
suggested provider, reference and amount and can copy a detected reference to the claim. Ambiguous
fields stay blank. The app stores the extracted fields, not the original image or raw OCR text.

To retrieve an inbound WhatsApp image, set `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`
and `WHATSAPP_GRAPH_API_VERSION` on the app server. Use the Meta API version for your integration.
Without that setup, select a PNG or JPEG from disk. Always use synthetic images in the hackathon demo.

In **Shop queue → Payment receipt checks**, record a successful incoming credit you have independently
checked in the shop's merchant account. Enter the provider, transaction reference and amount. Select
**Apply exact match** on the corresponding claim for a finalized digital-payment order belonging to
the same customer. A single credit can settle only one order. A missing credit, a different amount,
or a reused reference leaves the claim unverified. This flow does not send money or apply payments to
the udhaar ledger.

For a synthetic demo, confirm a private order for 1 litre of doodh with JazzCash. The sample catalog
makes the total Rs 370 (Rs 220 items + Rs 150 delivery). Add a synthetic receipt claim for that order
with `SAMPLE1234`, then add a Rs 370 synthetic JazzCash record and apply the exact match. For the
failure case, submit a different reference or record a different amount.

Only the existing signed webhook should be exposed to Meta. Keep the staff dashboard private.
Automatic provider inquiry needs a merchant gateway or bank integration. With a personal wallet,
check the received credit in the shop's wallet app or bank history and enter it separately.
Synthetic credits are restricted to demo orders.

## Tests

```bash
python -m unittest discover -s tests -v
```

47 tests cover receipt handling, shop setup, the owner dashboard, the parser in all three scripts, the full acceptance demo at the service layer and over
real HTTP, idempotency (replayed message, repeated delivery, double run approval, double repayment,
double neighbor seeding), privacy checks on rider and group views, and the S3, WhatsApp and AI
integration seams.

## Shop setup and owner dashboard

- **Get online** (`/online`) saves a synthetic shop profile and photo and makes a printable WhatsApp QR poster. QRCode.js is served locally under its [MIT license](static/vendor/qrcodejs-LICENSE.txt). The owner can copy the Google Business Profile draft and review it on Google's site.
- **Shop page preview** (`/store`) exposes shop information, catalog prices and stock availability. Keep the demo server private because the staff routes on the same server have no authentication.
- **Owner dashboard** (`/owner`) shows item sales, estimated gross margin from sample purchase costs, cash to collect on assigned stops, outstanding udhaar and stock below the reorder threshold.

## Responsible design

* **A person approves every risky step**: each outbound customer message (draft → approve), every
  udhaar request (explicit approve/decline), order confirmation, and each delivery run.
* **Credit stays private.** The ledger is staff-only. Rider screens, rider API responses, manifests and
  mohalla-group posts never contain credit status, balances or payment preference. An udhaar stop just
  says *No cash to collect*.
* **Money is computed, never parsed.** Prices, stock and totals come from catalog data in code. The AI
  parser only proposes SKUs, and each one is validated.
* **Idempotent by construction**: unique `message_id`, a unique ledger key per delivered order, and
  idempotency keys for repayments.
* **Synthetic, labelled data** throughout. Customer IDs are labels, not phone numbers.

## Known limits

* No authentication. The four screens are role views, not access control.
* Grouping is zone + 1-hour slot only (no route optimisation). Slots run 10 AM–9 PM, Pakistan time.
* The delivery pricing is an illustrative sample rule (`sample_data/shop.json`).
