# Live demo page (3-minute pitch)

Open **http://localhost:8000/static/live.html** in Chrome, full screen (F11), and zoom to 80–90% so the map
and savings panels fit. On the left is the customer's WhatsApp. On the right is the shop's command center,
which updates live from the same API the WhatsApp webhook uses. All data is synthetic.

| Time | Do this | Say this |
|------|---------|----------|
| 0:00 | Point at the empty pipeline | "A kiryana owner gets orders on WhatsApp all evening, re-types them, and keeps udhaar in a notebook." |
| 0:20 | Tap the first suggestion chip and send it (or let a judge type their own order) | "Roman Urdu, Urdu or English. The colour tags show what the system understood: items, gali, time, and *kal pay karunga*, which means **pay later**, not deliver tomorrow." |
| 0:45 | Point at the priced table | "Prices come from the shop's catalog in code, never from the message." |
| 0:55 | **Approve & send** | "Nothing reaches a customer until the owner approves it." The reply arrives on the phone with WhatsApp buttons. |
| 1:05 | Tap **2 · Shared slot** on the phone | The savings panel shows the shared fee. |
| 1:15 | **Approve udhaar**, then **Confirm** | "Credit is never automatic. The owner decides." |
| 1:30 | **+ Add 2 neighbours** | Pins appear in Gali 3 and Gali 5. The savings bars animate: **Rs 450 → Rs 210, Rs 240 saved**. |
| 1:50 | **Approve run** (rider Imran) | The route draws and the scooter rides. Select **Open** to show the manifest. In live S3 mode, show the S3 reference and readback. In local mode, the manifest is a local demo file. |
| 2:15 | **Mark delivered** on the judge's stop | The pipeline goes fully green. The khata shows **one** Rs 570 entry. "The rider's screen never shows udhaar." |
| 2:35 | **♻️ Replay WhatsApp message**, then **♻️ Tap delivered again** | "WhatsApp retries and double taps are ignored: no duplicate order, no double charge." |
| 2:50 | Point at the top KPIs | "Typed once, re-typed zero times. Stock, delivery and the khata all come from one record." |

**Optional:** the 🎙️ mic button on the phone uses Chrome's speech recognition (Urdu) to fill the message
box. It needs internet, so treat it as an extra, not part of the core demo.

What's real versus demo-only: the phone on this page is a simulator that calls the same `intake_message`
contract as the signed WhatsApp webhook (`python -m mohalla_run.whatsapp`). Sending approved replies to
real WhatsApp numbers still needs the outbound sender (`GET /api/outbound/pending` → Cloud API →
`POST /api/outbound/<id>/sent`).
