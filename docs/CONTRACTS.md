# Integration contracts

The core app owns the order, rider and ledger logic. On the integration branch, the signed WhatsApp
webhook and S3 manifest storage use the contracts below. The WhatsApp sender is pending.

| # | Contract | Code | HTTP | This branch | Codex branch |
|---|----------|------|------|-------------|--------------|
| 1 | Inbound message intake | `mohalla_run/intake.py` → `intake_message()` | `POST /api/intake` | **Tested** (demo inbox + tests) | Signed WhatsApp webhook calls the same function |
| 2 | Outbound drafts (human approval) | `mohalla_run/outbound.py` | `GET /api/outbound/pending`, `POST /api/outbound/<id>/sent` | **Tested** (`demo` and `whatsapp` modes) | Poll, send via Cloud API, mark sent |
| 3 | Rider manifest publisher | `mohalla_run/manifest.py` → `ManifestPublisher` | `GET /api/manifests/open?ref=` | **Tested** in local mode | S3 publisher tested with an SDK mock |

Nothing else needs to change on the Codex side: orders, pricing, runs and the ledger never call WhatsApp
or AWS directly.

---

## 1. Intake contract (v1.0)

```python
from mohalla_run.intake import intake_message
result = intake_message(store, message_id="wamid.HBgM...", customer_id="923001234567", text="2 kilo atta ...")
```

```http
POST /api/intake
Content-Type: application/json

{"message_id": "wamid.HBgM...", "customer_id": "923001234567", "text": "2 kilo atta aur 1 litre doodh, Gali 4, shaam 6 baje, kal pay karunga."}
```

| Field | Required | WhatsApp Cloud API source |
|-------|----------|---------------------------|
| `message_id` | yes, ≤ 200 chars, globally unique | `entry[].changes[].value.messages[].id` (the `wamid`) |
| `customer_id` | yes, ≤ 120 chars | `messages[].from` (the customer's `wa_id`) |
| `text` | yes, ≤ 2000 chars | `messages[].text.body`; for interactive replies use the button's title or id. The delivery choice must arrive as `"1"` or `"2"` (or text containing "private" / "shared") |
| `source` | optional | e.g. `"whatsapp"` |

**Idempotency.** A `message_id` that was already processed returns the stored result with
`"duplicate": true` and changes nothing: no order, draft, stock or ledger effect. WhatsApp webhook retries
are therefore safe. Return HTTP 200 to Meta in both cases.

**Behaviour.** If the customer has an open order (`needs_clarification` or `pending_review`, updated in the
last 24 h) the text is merged into it (answers to clarifications, the `1`/`2` delivery choice, extra items).
Otherwise items create a new order. Text with no order content creates a "how to order" draft.

**Response** (abridged):

```json
{
  "contract_version": "1.0",
  "message_id": "wamid.HBgM...",
  "customer_id": "923001234567",
  "duplicate": false,
  "action": "order_created",
  "order_id": 1,
  "order_status": "pending_review",
  "clarifications": [],
  "draft_ids": [1],
  "parser": "deterministic",
  "parsed": {"items": [{"sku": "ATTA", "quantity": 2.0, "unit": "kg"}], "area": "Gali 4", "hour": 18, "payment": "udhaar"},
  "order": {"subtotal_pkr": 500, "slot_start": "2026-12-12T18:00", "credit_status": "requested", "...": "..."}
}
```

`action` ∈ `order_created | order_updated | acknowledged | not_understood | language_changed | support_requested`.
Customers can send "talk to me in English" or "reply in Roman Urdu" to set their reply language.
The preference carries over to future drafts, and repeated unrecognized messages do not queue the same greeting.
Errors: `400` (missing or oversized fields), `500` (unexpected). Error bodies are `{"error": "..."}`.

Prices, stock and totals are **always** computed from `sample_data/catalog.json` in code. The AI parser
(optional) only proposes SKUs and quantities, and each one is validated against the catalog.

---

## 2. Outbound drafts contract

Every customer-facing message is created as a **draft**. A person must approve it in the Shop queue
(and may edit it first). The app never sends anything on its own.

```
draft ──approve──▶ approved ──sender──▶ sent
  │                  (OUTBOUND_MODE=whatsapp)
  ├──discard──▶ discarded
  └──newer draft for the same order──▶ superseded
```

* `OUTBOUND_MODE=demo` (default): approval marks the draft `sent` with provider `demo-inbox`, and it shows
  up in the demo inbox.
* `OUTBOUND_MODE=whatsapp`: approval marks it `approved`. The Codex sender:
  1. `GET /api/outbound/pending` → `{"drafts": [{"draft_id": 7, "recipient": "923001234567", "body": "...", "kind": "options", "order_id": 1}]}`
     (Python: `outbound.pending_sends(store)`)
  2. sends `body` to `recipient` with the Cloud API
  3. `POST /api/outbound/7/sent` with `{"provider_message_id": "wamid.out..."}` (Python: `outbound.mark_sent()`); this call is idempotent
* Meta only allows free-form messages inside the 24-hour customer-service window. Messages outside it need
  an approved template, and that is the sender's concern.
* Group drafts (`recipient_kind: "group"`, recipient `group:zone-A`) are **not** sent by the API. The
  shopkeeper copies them into the mohalla WhatsApp group (demo-only path). They never contain names,
  addresses or credit information.

`kind` ∈ `help | clarification | options | summary | confirmation | khata_update | group_announcement`.

---

## 3. Manifest publisher contract (v1.0)

```python
class ManifestPublisher(Protocol):
    mode: str                                   # "local" | "s3"
    def publish(self, manifest: dict) -> str: ...  # returns manifest_ref
    def open(self, manifest_ref: str) -> dict: ...
```

`runs.approve_run()` builds the manifest, calls `publish()` **inside the approval transaction**, and stores
the returned `manifest_ref` on the run. If `publish()` raises, the whole approval rolls back (no run, orders
stay `confirmed`) and the shopkeeper can retry. The app reopens a stored manifest through
`GET /api/manifests/open?ref=<manifest_ref>`, which calls `open()`. Only refs that belong to a known run
are accepted.

**Local mode (this branch, DEMO):** writes `data/manifests/run-00001.json` and returns
`local://manifests/run-00001.json`.

**S3 mode:** `S3ManifestPublisher` uses the optional Boto3 SDK and reports configuration or
remote access failures as `IntegrationError`. Live AWS still needs verification.

* `MANIFEST_PUBLISHER=s3`, `S3_MANIFEST_BUCKET`, `S3_MANIFEST_PREFIX` (default `manifests/`), `AWS_REGION`;
  credentials come from the standard AWS chain and are never committed
* **private** bucket (Block Public Access on), SSE-S3 or SSE-KMS
* `publish()`: `put_object(Bucket, Key=f"{prefix}run-{run_id:05d}.json", Body=json, ContentType="application/json")`,
  returning `s3://<bucket>/<key>`
* `open()`: parse the `s3://` ref and call `get_object` server-side. Do not expose public URLs. A short-lived
  presigned GET for the rider's phone is optional.
* S3 is the single planned AWS service.

**Manifest JSON (rider-safe by construction).** It contains no credit status, ledger, balance or payment
preference. The only money field is cash to collect for cash-on-delivery stops.

```json
{
  "schema": "mohalla-run/manifest",
  "schema_version": "1.0",
  "label": "SYNTHETIC DEMO DATA - rider manifest: stops, items and cash to collect only",
  "run_id": 1,
  "shop": "Gulshan General Store (fictional)",
  "zone_id": "A",
  "zone_name": "Zone A - Gali 1-6",
  "slot_start": "2026-12-12T18:00",
  "slot_label": "Today 6 PM-7 PM",
  "mode": "shared",
  "rider_id": "rider:imran",
  "rider_name": "Imran (synthetic rider)",
  "households": 3,
  "fee_per_household_pkr": 70,
  "stops": [
    {"stop_no": 1, "order_id": 2, "customer_name": "Ayesha B. (synthetic)", "area": "Gali 3", "house": null,
     "items": [{"name": "Anday", "quantity": 1.0, "unit": "dozen", "label": "1 dozen Anday"}],
     "cash_to_collect_pkr": 590, "payment_note": "Collect cash Rs 590", "status": "pending", "delivered_at": null},
    {"stop_no": 2, "order_id": 1, "customer_name": "Judge (demo customer)", "area": "Gali 4",
     "items": [{"name": "Atta", "quantity": 2.0, "unit": "kg", "label": "2 kg Atta"}],
     "cash_to_collect_pkr": 0, "payment_note": "No cash to collect", "status": "pending"}
  ],
  "cash_to_collect_total_pkr": 2360,
  "approved_at": "2026-12-12T10:05:00+05:00"
}
```

---

## Other endpoints (core app)

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/bootstrap` | catalog, zones, riders, customers, pricing rule, modes |
| GET | `/api/inbox/<customer_id>` | demo inbox thread (inbound + approved outbound + pending placeholders) |
| GET | `/api/shop` | shop queue: drafts, orders, run proposals, runs, activity |
| GET | `/api/orders/<id>` | one order (staff view) |
| POST | `/api/orders/<id>/credit` | `{"decision": "approve" \| "decline"}`: explicit udhaar decision |
| POST | `/api/orders/<id>/delivery-mode` | `{"mode": "private" \| "shared"}` (shopkeeper on the customer's behalf) |
| POST | `/api/orders/<id>/confirm` | confirm + reserve stock (idempotent) |
| POST | `/api/orders/<id>/cancel` | cancel (restores stock if confirmed) |
| POST | `/api/drafts/<id>/approve` | approve, optionally with an edited `{"body": "..."}` |
| POST | `/api/drafts/<id>/discard` | discard |
| GET | `/api/runs/proposals` | zone + slot groupings with the fee comparison |
| POST | `/api/runs` | `{"order_ids": [...], "rider_id": "rider:imran"}`: approve a run, publish the manifest (idempotent) |
| GET | `/api/rider/<rider_id>` | rider-safe run and stop list |
| POST | `/api/rider/stops/<order_id>/delivered` | mark delivered (idempotent; the response has no credit fields) |
| GET | `/api/ledger` | udhaar khata with running balances (staff only) |
| POST | `/api/ledger/repayments` | `{"customer_id", "amount_pkr", "note", "idempotency_key"}` |
| POST | `/api/demo/seed-neighbors` | DEMO: two synthetic neighbor messages through intake for an order's zone and slot |
| POST | `/api/demo/reset` | DEMO: reset to the synthetic seed |

The demo has no authentication: the screens are role views, not access control. Add auth before any
real deployment.
