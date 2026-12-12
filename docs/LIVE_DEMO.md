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
| 1:50 | **Approve run** (rider Prince) | The route draws and the scooter rides. Select **Open** to show the manifest. Show live S3 readback only when configured and verified. |
| 2:15 | **Mark delivered** on the judge's stop | The pipeline goes fully green. The khata shows **one** Rs 570 entry. "The rider's screen never shows udhaar." |
| 2:35 | **♻️ Replay WhatsApp message**, then **♻️ Tap delivered again** | "WhatsApp retries and double taps are ignored: no duplicate order, no double charge." |
| 2:50 | Point at the top KPIs | "Typed once, re-typed zero times. Stock, delivery and the khata all come from one record." |

**Optional:** the 🎙️ mic button on the phone uses Chrome's speech recognition (Urdu) to fill the message
box. It needs internet, so treat it as an extra, not part of the core demo.

What's real versus demo-only: the phone on this page is a simulator that calls the same `intake_message`
contract as the signed WhatsApp webhook (`python -m mohalla_run.whatsapp`). Sending approved replies to
real WhatsApp numbers still needs the outbound sender (`GET /api/outbound/pending` → Cloud API →
`POST /api/outbound/<id>/sent`).

## Extra screens (open in new tabs from the live page's top bar)

| Screen | URL | One-line pitch |
|--------|-----|----------------|
| Mohalla Pulse | `/static/pulse.html` | "Each shop opts in to share anonymous weekly totals. Together they show the whole neighbourhood's trends, and which bestsellers *you* don't stock yet." The owner sees the exact JSON before sharing. Items appear only when at least 5 shops sell them. The network data is synthetic. |
| Khata book | `/static/khata.html` | Who owes how much, ageing (0-7 / 8-30 / 31+ days), and polite reminders: owner-approved, at most 1 per customer per 24 h. Use **Load sample khata history** for realistic ageing. |
| Receipt | `/static/receipt.html?order=1` | Itemised receipt with a verify code after delivery, also sent as a WhatsApp draft. |
| Suppliers | `/static/suppliers.html` | Low stock and Pulse picks become purchase orders. A PO spends money, so the owner approves it first. "Mark received" restocks. Use **Simulate a busy week** to create low stock. |
| Creators | `/static/creators.html` | Matches the shop with local micro-creators by local reach, not follower count: a 9.2k-follower mohalla vlogger (86) beats a 118k cooking channel (39). Switch to **Food stall** and a street-food reviewer jumps to #1. Steps: propose (a draft you approve, with #ad disclosure), approve, then **Simulate reel traffic**. Three synthetic fans order in Roman Urdu, English and Urdu through the real intake, the code credits each order, and the page shows margin vs fee, cost per new customer and break-even. Creators, fans and the 0.4% order rate are synthetic or assumed. |

Also on the live page:
* **Edit window:** for 10 minutes after confirmation, a customer message like "aur 1 darjan anday bhi" re-opens the order. Stock is released, and udhaar goes back to the owner for approval of the new amount. The owner then confirms again.
* **Payment screenshot:** after delivery, tap 📎 on the phone and choose **Payment slip**. The browser reads the clearly marked DEMO WALLET image using locally served Tesseract.js assets. The owner checks that the credit arrived and taps **Confirm**. The khata shows **PAID ✓** and the simulated phone gets a thank-you. **Same slip** shows the duplicate check. Use only synthetic images in **Gallery** for the hackathon. Textract is an optional, unverified configuration.
* **Try on a phone:** for a shared presenter-and-phone demo, start the synthetic demo with `py run.py --host 0.0.0.0` on a trusted Wi-Fi network or hotspot. Open the page through localhost on the presenter laptop, click **Try on a phone**, and scan the QR code. Simulated replies appear on the phone automatically. Under **Owner's approvals**, the laptop shows incoming phone orders below the selected customer's controls. **Open chat** opens the order's conversation. The owner still approves udhaar, confirms orders, records received payments, and dispatches riders. A phone opening the public link starts its own session.
* **Voice note:** tap the mic, speak the order in Urdu, then tap again. A WhatsApp-style voice-note bubble appears with its transcript, which goes through the same parser. This needs Chrome and internet, so test it on the venue laptop before relying on it.
