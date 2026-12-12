"use strict";
/* Mohalla Run LIVE: customer WhatsApp phone + shop command center.
   Uses only the public app API (intake, inbox, shop, drafts, orders, runs, rider, ledger, manifests). */
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const rs = (n) => (n == null ? "Rs ?" : "Rs " + Number(n).toLocaleString("en-US"));
  const qty = (q) => (q == null ? "?" : String(Math.round(Number(q) * 1000) / 1000));
  const hm = (iso) => { const d = new Date(iso); return isNaN(d) ? "" : d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); };
  const uid = () => (window.crypto && crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const zoneShort = (z) => (z || "").split(" - ")[0] || "-";

  async function api(method, path, body) {
    const res = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined });
    let data = {};
    try { data = await res.json(); } catch (e) { /* ignore */ }
    if (!res.ok) throw new Error(data.error || res.statusText || "Request failed");
    return data;
  }

  let toastT = null;
  function toast(msg, kind = "") {
    const t = $("#toast");
    t.textContent = msg;
    t.className = "show " + kind;
    clearTimeout(toastT);
    toastT = setTimeout(() => { t.className = ""; }, kind === "error" ? 6000 : 4200);
  }

  let actx = null;
  function pop(freq = 880) {
    if (!S.sound) return;
    try {
      actx = actx || new (window.AudioContext || window.webkitAudioContext)();
      const o = actx.createOscillator(); const g = actx.createGain(); const t = actx.currentTime;
      o.type = "sine"; o.frequency.setValueAtTime(freq, t); o.frequency.exponentialRampToValueAtTime(freq * 0.6, t + 0.12);
      g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.16, t + 0.01); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.2);
      o.connect(g); g.connect(actx.destination); o.start(t); o.stop(t + 0.22);
    } catch (e) { /* audio is optional */ }
  }

  function countUp(el, to, fmt) {
    if (!el) return;
    const from = Number(el.dataset.v || 0);
    el.dataset.v = to;
    if (from === to) { el.textContent = fmt(to); return; }
    const t0 = performance.now();
    const step = (t) => {
      const k = Math.min(1, (t - t0) / 900); const e = 1 - Math.pow(1 - k, 3);
      el.textContent = fmt(Math.round(from + (to - from) * e));
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  const EXAMPLES = [
    "2 kilo atta aur 1 litre doodh, Gali 4, shaam 6 baje, kal pay karunga.",
    "۲ کلو آٹا اور ۱ لیٹر دودھ، گلی ۴، شام ۶ بجے، کل پیسے دوں گا",
    "2 kg flour and 1 litre milk to Street 4 at 6 pm, I'll pay tomorrow",
    "1 kilo daal aur doodh, Gali 9, kal subah 11 baje",
  ];
  const KIND = { options: "Delivery options", clarification: "Quick question", summary: "Order noted",
    confirmation: "Order confirmed", khata_update: "Khata update", help: "How to order",
    receipt: "Receipt", payment_reminder: "Payment reminder" };
  const EVENT_ICON = { intake: "💬", intake_duplicate: "♻️", draft_approved: "✅", draft_discarded: "🗑️", credit_decision: "🤝",
    order_confirmed: "📦", demo_seed: "🏘️", run_approved: "🛵", delivered: "🎉", delivery_duplicate: "♻️", repayment: "💸",
    reset: "↺", delivery_mode: "🔁", order_cancelled: "✖️", profile: "🏪", reminder: "🔔", receipt: "🧾",
    order_edit: "✏️", pulse: "📈" };
  const EDIT_SECONDS = 10 * 60;   // keep in sync with mohalla_run/edit_window.py

  const S = {
    boot: null, cust: "demo:judge", thread: null, shop: null, ledger: null, typing: false, last: null, sound: true,
    seen: new Set(), seenEvents: new Set(), first: true, sig: {}, ticking: false, riderSel: {}, busy: false, voice: {},
  };

  function paint(sel, data, html) {
    const sig = JSON.stringify(data);
    if (S.sig[sel] === sig) return false;
    S.sig[sel] = sig;
    $(sel).innerHTML = html();
    return true;
  }

  // ------------------------------------------------------------------ phone
  function fmtText(t) {
    return esc(t).replace(/\*([^*\n]+)\*/g, "<b>$1</b>");
  }

  function waveBars(id) {
    let h = 0; for (const ch of String(id)) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    let out = "";
    for (let i = 0; i < 30; i++) { h = (h * 1103515245 + 12345) >>> 0; out += `<i style="height:${4 + (h % 17)}px"></i>`; }
    return out;
  }

  function renderPhone(editOpen) {
    const t = S.thread;
    const msgs = t.messages || [];
    let lastOut = -1; let lastOptions = -1;
    msgs.forEach((m, i) => { if (m.type === "out") { lastOut = i; if (m.kind === "options") lastOptions = i; } });
    const pending = msgs.filter((m) => m.type === "pending").length;
    let fresh = 0;
    const changed = paint("#chat", { msgs, q: t.quick_replies, pending, editOpen, v: Object.keys(S.voice) }, () => {
      let h = `<div class="chip-day">Today</div>
        <div class="chip-sys">🧪 Demo chat with synthetic data · every reply is approved by the shop owner before it is sent</div>`;
      msgs.forEach((m, i) => {
        const key = (m.type === "in" ? "i:" + m.message_id : "o:" + m.draft_id);
        const isNew = !S.first && !S.seen.has(key);
        if (m.type !== "pending") S.seen.add(key);
        if (m.type === "in") {
          const read = i < lastOut;
          const vn = S.voice[m.message_id];
          const meta = `<span class="meta">${hm(m.at)}<span class="tick${read ? " read" : ""}">✓✓</span></span>`;
          if (vn) {
            h += `<div class="msg out vn${isNew ? " new" : ""}"><div class="vn-row"><button type="button" class="vn-play" data-play="${esc(m.message_id)}">▶</button>
              <div class="vn-wave">${waveBars(m.message_id)}</div><span class="vn-dur">0:${String(vn.dur).padStart(2, "0")}</span></div>
              <div class="vn-tx" dir="auto">📝 ${fmtText(m.text)}</div>${meta}</div>`;
          } else {
            h += `<div class="msg out${isNew ? " new" : ""}" dir="auto">${fmtText(m.text)}${meta}</div>`;
          }
        } else if (m.type === "out") {
          if (isNew) fresh += 1;
          const rc = m.kind === "receipt";
          h += `<div class="msg in${rc ? " receipt" : ""}${isNew ? " new" : ""}" dir="auto">${KIND[m.kind] ? `<span class="kind">${esc(KIND[m.kind])}</span>` : ""}${fmtText(m.text)}${rc ? `<button type="button" class="rc-link" data-a="viewreceipt" data-id="${m.order_id}">🔗 View printable receipt</button>` : ""}<span class="meta">${hm(m.at)}</span></div>`;
          if (i === lastOptions && t.quick_replies && t.quick_replies.length) {
            h += `<div class="wa-btns">${t.quick_replies.map((q) => `<button type="button" data-qr="${esc(q.text)}">↩ ${esc(q.label)}</button>`).join("")}</div>`;
          }
        }
      });
      if (pending) h += `<div class="chip-sys">✋ Reply drafted · waiting for the shop owner's approval</div>`;
      if (editOpen) h += `<div class="chip-sys">✏️ Order confirmed · you can still add or change items for 10 minutes - just send them here</div>`;
      return h;
    });
    if (changed) {
      const c = $("#chat"); c.scrollTop = c.scrollHeight;
      if (fresh) pop(880);
    }
    S.first = false;
    renderHeader();
  }

  function renderHeader() {
    const sub = $("#wa-sub");
    if (S.typing) { sub.textContent = "typing…"; sub.className = "typing"; }
    else { sub.textContent = "online"; sub.className = ""; }
  }

  function updateSendIcon() {
    const empty = !$("#msg").value.trim();
    $("#ic-send").style.display = empty ? "none" : "";
    $("#ic-mic").style.display = empty ? "" : "none";
  }

  async function sendMessage(text, replay = false, opts = {}) {
    if (S.busy) return;
    const payload = replay && S.last ? S.last : {
      message_id: "wamid.DEMO" + Date.now().toString(36).toUpperCase() + Math.random().toString(36).slice(2, 6).toUpperCase(),
      customer_id: S.cust, text, source: opts.source || "live-demo",
    };
    if (!payload.text) return;
    S.busy = true; S.typing = true; renderHeader();
    try {
      const [res] = await Promise.all([api("POST", "/api/intake", payload), sleep(650)]);
      if (opts.voice) S.voice[payload.message_id] = opts.voice;
      if (!replay) { S.last = payload; $("#replay").disabled = false; }
      if (res.duplicate) toast("♻️ Same WhatsApp message ID arrived again → ignored. No new order, no new draft, no charge.", "warn");
      else if (res.action === "order_created") toast("🧠 Order understood and priced from the catalog → see the command center");
      else if (res.action === "order_updated") toast("🔁 Reply merged into the open order");
      await tick();
    } catch (e) {
      toast(e.message, "error");
    } finally {
      S.busy = false; S.typing = false; renderHeader();
    }
  }

  // voice notes: record audio + browser speech-to-text (Urdu), then the transcript goes through intake
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  let recState = null;
  async function toggleVoice() {
    if (recState) { stopVoice(); return; }
    if (!SR) { toast("Voice notes need Chrome or Edge (browser speech-to-text)", "warn"); return; }
    const st = { transcript: "", interim: "", chunks: [], t0: Date.now(), media: null, stream: null, srEnded: false };
    try {
      st.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      st.media = new MediaRecorder(st.stream);
      st.media.ondataavailable = (e) => { if (e.data && e.data.size) st.chunks.push(e.data); };
      st.media.start();
    } catch (e) { /* no recording available: transcript only */ }
    st.sr = new SR();
    st.sr.lang = "ur-PK"; st.sr.interimResults = true; st.sr.continuous = true;
    st.sr.onresult = (e) => {
      let fin = "", inter = "";
      for (const r of e.results) { if (r.isFinal) fin += r[0].transcript + " "; else inter += r[0].transcript; }
      st.transcript = fin.trim(); st.interim = inter;
      $("#msg").placeholder = "🔴 " + ((st.transcript + " " + st.interim).trim() || "Listening…");
    };
    st.sr.onerror = (e) => { if (e.error !== "no-speech") toast("Voice: " + e.error, "warn"); };
    st.sr.onend = () => { st.srEnded = true; };
    st.sr.start();
    recState = st;
    $("#sendbtn").classList.add("rec");
    $("#msg").placeholder = "🔴 Recording voice note… tap again to send";
    toast("🎙️ Recording a voice note - speak the order in Urdu, then tap the button again");
  }
  function stopVoice() {
    const st = recState; recState = null;
    $("#sendbtn").classList.remove("rec");
    const finish = () => {
      $("#msg").placeholder = "Message";
      const text = (st.transcript + " " + st.interim).trim();
      const dur = Math.max(1, Math.min(59, Math.round((Date.now() - st.t0) / 1000)));
      const url = st.chunks.length ? URL.createObjectURL(new Blob(st.chunks, { type: st.chunks[0].type || "audio/webm" })) : null;
      if (st.stream) st.stream.getTracks().forEach((t) => t.stop());
      if (!text) { toast("Couldn't hear an order - try again closer to the mic, or type it", "warn"); return; }
      sendMessage(text, false, { source: "voice-note", voice: { url, dur } });
    };
    const waitEnd = (n = 0) => ((st.srEnded || n > 15) ? finish() : setTimeout(() => waitEnd(n + 1), 100));
    try { st.sr.stop(); } catch (e) { /* already stopped */ }
    if (st.media && st.media.state !== "inactive") { st.media.onstop = () => waitEnd(); st.media.stop(); } else waitEnd();
  }

  // ------------------------------------------------------------------ command center helpers
  function focus() {
    const orders = (S.shop.orders || []).filter((o) => o.customer_id === S.cust && o.status !== "cancelled");
    orders.sort((a, b) => b.order_id - a.order_id);
    const o = orders[0] || null;
    const run = o ? (S.shop.runs || []).find((r) => (r.order_ids || []).includes(o.order_id)) : null;
    const prop = o ? (S.shop.proposals || []).find((p) => p.order_ids.includes(o.order_id)) : null;
    const cust = (S.ledger.customers || []).find((c) => c.customer_id === S.cust) || null;
    return { o, run, prop, cust };
  }

  const RE = [
    ["e-area", "AREA", /(?:gali|galli|gully|street|st\.?|lane|گلی)\s*(?:no\.?|number|#|نمبر)?\s*\d{1,3}|\d{1,3}\s*(?:number|no\.?|نمبر)\s*(?:gali|گلی)|main\s+bazaa?r|masjid\s+road|school\s+road|مین بازار|مسجد روڈ/g],
    ["e-time", "TIME", /(?:(?:aaj|kal|today|tomorrow|tonight|آج|کل)\s+)?(?:(?:subah|subha|dopahar|dopehar|shaam|sham|raat|morning|evening|night|صبح|دوپہر|شام|رات)\s+)?(?:(?:at|by)\s+)?(?:(?:sawa|saade|pone)\s+)?\d{1,2}(?::[0-5]\d)?\s*(?:baje|bje|bajay|pm|am|p\.m\.|a\.m\.|o'?clock|بجے)/g],
    ["e-pay", "PAYMENT", /kal\s+(?:tak\s+)?(?:pay|payment|paise|pese|de\s+d[ou]+n\s*ga|de\s+dunga|dunga)[^,.\n۔،]*|(?:i'?ll\s+|i\s+will\s+)?pay\s+(?:you\s+)?(?:tomorrow|later)|udhaa?r|khat[ae]y?\s+(?:mein|me)\s+likh\s+(?:do|dein|lo)|cash\s+on\s+delivery|jazz\s?cash|easy\s?paisa|\bcash\b|کل\s+(?:پیسے|دے|پے)[^،.۔\n]*|ادھار|نقد/g],
    ["e-mode", "DELIVERY", /shared(?:\s+delivery)?|\bprivate\b|mil\s+ke|alag\s+se/g],
  ];

  function highlight(text, o) {
    const norm = text.replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d))).replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d))).toLowerCase();
    const spans = [];
    const add = (s, e, cls, label) => {
      if (s < 0 || e <= s || spans.some((x) => s < x.e && e > x.s)) return;
      spans.push({ s, e, cls, label });
    };
    for (const l of o.lines || []) {
      const raw = String(l.raw || "").split(" -> ")[0].toLowerCase().trim();
      if (!raw) continue;
      const label = l.issue === "unknown_item" ? "NOT IN CATALOG" : l.issue === "ambiguous" ? "WHICH ONE?" : "ITEM";
      let i = norm.indexOf(raw);
      if (i >= 0) { add(i, i + raw.length, "e-item", label); continue; }
      const w = raw.split(/\s+/).pop();
      if (w && w.length > 2) { i = norm.indexOf(w); if (i >= 0) add(i, i + w.length, "e-item", label); }
    }
    for (const [cls, label, re] of RE) {
      re.lastIndex = 0;
      let m;
      while ((m = re.exec(norm))) { add(m.index, m.index + m[0].length, cls, label); if (!m[0].length) re.lastIndex++; }
    }
    spans.sort((a, b) => a.s - b.s);
    let out = ""; let at = 0;
    spans.forEach((x, n) => {
      out += esc(text.slice(at, x.s));
      out += `<mark class="${x.cls}" data-l="${x.label}" style="animation-delay:${n * 90}ms">${esc(text.slice(x.s, x.e))}</mark>`;
      at = x.e;
    });
    return out + esc(text.slice(at));
  }

  // ------------------------------------------------------------------ panels
  const STATUS_TXT = { needs_clarification: "asking the customer", pending_review: "ready for review", confirmed: "confirmed",
    assigned: "out for delivery", delivered: "delivered" };

  function renderPipe(f) {
    const { o, run, cust } = f;
    const s3 = run && String(run.manifest_ref || "").startsWith("s3://");
    const posted = cust && o && cust.entries.some((e) => e.order_id === o.order_id && e.kind === "credit_sale");
    const steps = [
      ["💬", "WhatsApp message", !!o],
      ["🧠", "Understood", o && o.status !== "needs_clarification", o && o.status === "needs_clarification"],
      ["🏷️", "Priced from catalog", o && o.subtotal_pkr > 0],
      ["✋", "Owner approved", o && ["confirmed", "assigned", "delivered"].includes(o.status)],
      ["🛵", "Shared run + rider", !!run],
      [s3 ? "☁️" : "🗂️", s3 ? "Manifest on Amazon S3" : "Rider manifest", !!(run && run.manifest_ref)],
      ["✅", "Delivered", o && o.status === "delivered"],
      ["📒", o && o.credit_status === "approved" ? "Udhaar in khata" : "Settled", o && o.status === "delivered" && (o.credit_status !== "approved" || posted)],
    ];
    const active = steps.findIndex((x) => !x[2]);
    paint("#pipe", [steps, active], () => steps.map((x, i) => {
      const cls = x[2] ? "done" : i === active ? (x[3] ? "warn active" : "active") : "";
      return `<div class="node ${cls}"><div class="dot">${x[0]}</div><div class="lbl">${esc(x[1])}</div></div>`;
    }).join(""));
    $("#pipe-tag").textContent = o ? `Order #${o.order_id} · ${STATUS_TXT[o.status] || o.status}` : "waiting for a message";
    paint("#pipe-note", o ? [o.order_id, o.status] : null, () => o
      ? `<span>Typed <b>once</b> on WhatsApp → the same record drives pricing, stock, the rider manifest and the khata.</span><span>Re-typed into other systems: <b>0 times</b>.</span>`
      : `<span>Every step lights up live as the order moves. Try typing an order on the phone.</span>`);
  }

  function renderAI(f) {
    const { o } = f;
    if (!o) {
      paint("#ai", "empty", () => `<div class="empty-cc">Type an order on the phone in English, Roman Urdu or Urdu.<br>Try the first suggestion chip above the keyboard.</div>`);
      $("#parser-tag").textContent = "parser";
      return;
    }
    const msgs = S.thread.messages || [];
    const src = msgs.find((m) => m.type === "in" && m.message_id === o.source_message_id)
      || msgs.slice().reverse().find((m) => m.type === "in");
    const replies = msgs.filter((m) => m.type === "in" && m.order_id === o.order_id && m.message_id !== o.source_message_id).length;
    $("#parser-tag").textContent = "parser: " + (o.parser || "deterministic");
    paint("#ai", [o, src && src.text, replies, !!(src && S.voice[src.message_id])], () => {
      const priced = o.lines.filter((l) => l.line_total_pkr != null);
      const fee = o.delivery_fee_pkr;
      const facts = [
        ["Items", `${priced.length} priced${o.lines.length > priced.length ? ` · ${o.lines.length - priced.length} to check` : ""}`],
        ["Area → zone", o.area ? `${o.area} → ${zoneShort(o.zone_name) || "outside zones"}` : "asking…"],
        ["Delivery slot", o.slot_label || "asking…"],
        ["Payment", o.payment_label ? o.payment_label + (o.credit_status === "requested" ? " · needs approval" : "") : "asking…"],
        ["Delivery", o.delivery_mode ? o.delivery_mode : "customer choosing"],
      ];
      const fromVoice = src && S.voice[src.message_id];
      return `${fromVoice ? `<div class="pipe-note" style="margin:0 0 .5rem">🎙️ <b>From a voice note</b> · speech-to-text, then the same parser</div>` : ""}<div class="said" dir="auto">${src ? highlight(src.text, o) : ""}</div>
        ${replies ? `<div class="pipe-note">+ ${replies} follow-up repl${replies === 1 ? "y" : "ies"} merged into the same order</div>` : ""}
        <div class="facts">${facts.map(([k, v]) => `<div class="fact"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("")}</div>
        <table class="items">${priced.map((l) => `<tr><td>${esc(l.name_roman)}<span class="ur" dir="rtl" lang="ur">${esc(l.name_ur || "")}</span></td>
          <td class="r">${esc(qty(l.quantity))} ${esc(l.unit)} × ${rs(l.unit_price_pkr)}</td><td class="r"><b>${rs(l.line_total_pkr)}</b></td></tr>`).join("")}
          <tr><td>Delivery</td><td class="r">${o.delivery_mode ? esc(o.delivery_mode) + (o.delivery_fee_final ? "" : " (est.)") : "-"}</td><td class="r">${fee == null ? "-" : rs(fee)}</td></tr>
          <tr class="tot"><td>Total</td><td></td><td class="r">${o.total_pkr == null ? rs(o.subtotal_pkr) + " + delivery" : rs(o.total_pkr)}</td></tr></table>
        ${o.clarifications.length ? `<div class="clar"><b>Asking the customer:</b> ${o.clarifications.map((c) => esc(c.message)).join(" · ")}</div>` : ""}
        <div class="pipe-note">Prices come from the shop's catalog in code, never from the message text.</div>`;
    });
  }

  function renderActions(f) {
    const { o, run, prop, cust } = f;
    const acts = [];
    const drafts = (S.shop.drafts || []).slice().sort((a, b) => (b.recipient === S.cust) - (a.recipient === S.cust));
    drafts.slice(0, 3).forEach((d) => acts.push({
      ic: d.recipient_kind === "group" ? "📢" : "💬",
      title: d.recipient_kind === "group" ? "Post to the mohalla WhatsApp group" : `Reply to ${d.recipient_name}`,
      sub: (KIND[d.kind] ? KIND[d.kind] + ": " : "") + d.body.split("\n").slice(0, 2).join(" · "),
      btns: [{ label: d.recipient_kind === "group" ? "Approve post" : "Approve & send", a: "draft", id: d.draft_id }],
    }));
    const open = o && ["needs_clarification", "pending_review"].includes(o.status);
    if (o && o.credit_status === "requested" && open) {
      acts.push({ ic: "🤝", title: `Udhaar request · ${rs(o.subtotal_pkr)}`, sub: `${o.customer_name} wants to pay later. Credit is never automatic.`,
        btns: [{ label: "Approve udhaar", a: "credit", id: o.order_id, d: "approve", cls: "amber" },
          { label: "Decline → cash", a: "credit", id: o.order_id, d: "decline", cls: "ghost" }] });
    }
    if (o && o.status === "needs_clarification") acts.push({ ic: "⏳", title: "Waiting for the customer to clarify", sub: o.clarifications.map((c) => c.message).join(" · "), wait: true });
    if (o && o.status === "pending_review" && !o.delivery_mode) acts.push({ ic: "⏳", title: "Customer is choosing delivery", sub: "1 · Private or 2 · Shared slot, on WhatsApp", wait: true });
    if (o && o.status === "pending_review" && o.ready_to_confirm) {
      acts.push({ ic: "📦", title: `Confirm order #${o.order_id}`, sub: `Reserves stock · items ${rs(o.subtotal_pkr)} · ${o.delivery_mode} delivery`,
        btns: [{ label: "Confirm", a: "confirm", id: o.order_id }] });
    }
    if (o && o.status === "confirmed" && !run && o.confirmed_at && (Date.now() - new Date(o.confirmed_at)) / 1000 < EDIT_SECONDS) {
      acts.push({ ic: "✏️", title: "Edit window open", timer: o.confirmed_at,
        sub: "The customer can still add or change items on WhatsApp; you'll confirm again", wait: true });
    }
    if (o && o.status === "delivered") {
      const has = (S.thread.messages || []).some((m) => m.kind === "receipt" && m.order_id === o.order_id)
        || (S.shop.drafts || []).some((d) => d.kind === "receipt" && d.order_id === o.order_id);
      if (!has) acts.push({ ic: "🧾", title: `Send receipt for order #${o.order_id}`, sub: "Itemised receipt with a verify code · goes out after your approval",
        btns: [{ label: "Create receipt", a: "receipt", id: o.order_id }, { label: "View", a: "viewreceipt", id: o.order_id, cls: "ghost" }] });
    }
    if (o && o.status === "confirmed" && o.delivery_mode === "shared" && !run && (!prop || prop.households < 3) && !o.seeded) {
      acts.push({ ic: "🏘️", title: "Neighbours in the same slot (demo)", sub: "Runs 2 synthetic neighbour messages through the same intake",
        btns: [{ label: "+ Add 2 neighbours", a: "seed", id: o.order_id, cls: "ghost" }] });
    }
    const props = (S.shop.proposals || []).slice().sort((a, b) => (prop && b.proposal_id === prop.proposal_id) - (prop && a.proposal_id === prop.proposal_id));
    props.slice(0, 2).forEach((p) => acts.push({
      ic: "🛵", title: `Approve ${p.mode} run · ${p.households} home${p.households === 1 ? "" : "s"}`,
      sub: `${zoneShort(p.zone_name)} · ${p.slot_label} · ${rs(p.pricing.fee_per_household_pkr)}/home · saves ${rs(p.pricing.savings_pkr)}`,
      rider: p.proposal_id, btns: [{ label: "Approve run", a: "run", orders: p.order_ids.join(","), pid: p.proposal_id }],
    }));
    const runs = (S.shop.runs || []).filter((r) => r.status === "assigned").sort((a, b) => (run && b.run_id === run.run_id) - (run && a.run_id === run.run_id));
    runs.forEach((r) => r.stops.filter((s) => s.status !== "delivered").forEach((s) => acts.push({
      ic: "📦", title: `Rider ${String(r.rider_name).split(" ")[0]}: deliver to ${s.customer_name}`,
      sub: `${s.area} · ${s.payment_note}`, btns: [{ label: "Mark delivered", a: "deliver", id: s.order_id, rider: r.rider_id }],
    })));
    if (cust && cust.balance_pkr > 0) {
      acts.push({ ic: "💸", title: `Repayment · balance ${rs(cust.balance_pkr)}`, sub: "Partial payments allowed; the running balance updates",
        btns: [{ label: `+ ${rs(Math.min(200, cust.balance_pkr))} received`, a: "repay", amount: Math.min(200, cust.balance_pkr) },
          { label: "🔔 Send reminder", a: "remind", cls: "ghost" }] });
    }
    const list = acts.slice(0, 7);
    const nextIdx = list.findIndex((x) => x.btns);
    paint("#acts", [list, S.boot.riders], () => {
      if (!list.length) return `<div class="empty-cc">${o ? "All caught up ✓" : "Waiting for the first WhatsApp order…"}</div>`;
      return list.map((x, i) => `<div class="act${i === nextIdx ? " next" : ""}"><div class="ic">${x.ic}</div>
        <div class="tx"><b>${esc(x.title)}${x.timer ? ` · <span class="cd" data-from="${esc(x.timer)}"></span>` : ""}</b><small>${esc(x.sub || "")}</small></div>
        <div class="bt">${x.wait ? `<span class="waiting"><span class="spinner"></span></span>` : ""}
          ${x.rider ? `<select data-rider-for="${esc(x.rider)}">${S.boot.riders.map((r) => `<option value="${esc(r.rider_id)}"${S.riderSel[x.rider] === r.rider_id ? " selected" : ""}>${esc(r.name.split(" (")[0])}</option>`).join("")}</select>` : ""}
          ${(x.btns || []).map((b) => `<button class="go ${b.cls || ""}" type="button" data-a="${b.a}" data-id="${b.id || ""}" data-d="${b.d || ""}"
            data-orders="${b.orders || ""}" data-pid="${esc(b.pid || "")}" data-rider="${esc(b.rider || "")}" data-amount="${b.amount || ""}">${esc(b.label)}</button>`).join("")}
        </div></div>`).join("");
    });
    paint("#act-foot", [o && o.status, !!S.last], () => {
      const b = [];
      if (S.last) b.push(`<button class="pill-btn" type="button" data-a="replay">♻️ Replay WhatsApp message (same ID)</button>`);
      if (o && o.status === "delivered") b.push(`<button class="pill-btn" type="button" data-a="redeliver" data-id="${o.order_id}">♻️ Tap “delivered” again</button>`);
      return b.join("");
    });
  }

  const GX = (g) => 52 + ((g - 1) % 6) * 83;
  const LANDMARK = { "Main Bazaar": 95, "Masjid Road": 345, "School Road": 455 };
  const PIN = { needs_clarification: "#f6b445", pending_review: "#f6b445", confirmed: "#5fb4ff", assigned: "#b38bfa", delivered: "#25d366" };

  function renderMap(f) {
    const { o, run } = f;
    const orders = (S.shop.orders || []).filter((x) => x.area && x.status !== "cancelled");
    const byArea = {};
    const pos = {};
    orders.slice().sort((a, b) => a.order_id - b.order_id).forEach((x) => {
      const idx = (byArea[x.area] = (byArea[x.area] || 0) + 1) - 1;
      const m = /^Gali (\d+)$/.exec(x.area);
      if (m) {
        const g = +m[1];
        if (g < 1 || g > 12) return;
        pos[x.order_id] = g <= 6 ? { x: GX(g), y: 96 - idx * 16 } : { x: GX(g), y: 206 + idx * 16 };
      } else if (LANDMARK[x.area] != null) {
        pos[x.order_id] = { x: LANDMARK[x.area] + idx * 16, y: 150 };
      }
    });
    const shownRun = run || (S.shop.runs || []).find((r) => r.status === "assigned");
    let route = "";
    if (shownRun) {
      let d = "M 260 150"; let cur = { x: 260, y: 150 };
      shownRun.stops.forEach((s) => {
        const p = pos[s.order_id];
        if (!p) return;
        if (cur.y !== 150) d += ` L ${cur.x} 150`;
        d += ` L ${p.x} 150 L ${p.x} ${p.y}`;
        cur = p;
      });
      const moving = shownRun.status === "assigned";
      route = `<path class="route" d="${d}" style="${moving ? "" : "stroke:#25d366;animation:none;opacity:.5"}"/>`
        + (moving ? `<g><text x="-9" y="6" font-size="17">🛵</text><animateMotion dur="${3 + shownRun.stops.length * 1.6}s" repeatCount="indefinite" path="${d}"/></g>` : "");
    }
    const pins = orders.map((x) => {
      const p = pos[x.order_id];
      if (!p) return "";
      const col = PIN[x.status] || "#8ba7a1";
      const me = o && x.order_id === o.order_id;
      const name = String(x.customer_name).split(" ")[0];
      return `<g class="pin">${me ? `<circle class="pulse" cx="${p.x}" cy="${p.y}" r="9" fill="${col}" opacity=".6"/>` : ""}
        <circle cx="${p.x}" cy="${p.y}" r="${me ? 9 : 7.5}" fill="${col}"/>
        ${x.status === "delivered" ? `<text x="${p.x - 4}" y="${p.y + 3.5}" style="fill:#04260f;font-weight:900">✓</text>` : ""}
        <text x="${p.x + 11}" y="${p.y + 3.5}">${esc(name)}${me ? " ★" : ""}</text></g>`;
    }).join("");
    const galis = [1, 2, 3, 4, 5, 6].map((g) => `<line class="street" x1="${GX(g)}" y1="150" x2="${GX(g)}" y2="46"/><text class="lab" x="${GX(g)}" y="40" text-anchor="middle">Gali ${g}</text>`).join("")
      + [7, 8, 9, 10, 11, 12].map((g) => `<line class="street" x1="${GX(g)}" y1="150" x2="${GX(g)}" y2="262"/><text class="lab" x="${GX(g)}" y="278" text-anchor="middle">Gali ${g}</text>`).join("");
    paint("#map", [orders.map((x) => [x.order_id, x.area, x.status]), o && o.order_id, shownRun && [shownRun.run_id, shownRun.status]], () => `
      <svg viewBox="0 0 520 310" role="img" aria-label="Map of the fictional mohalla with order pins and the rider route">
        <rect x="0" y="0" width="520" height="310" rx="14" fill="#0a1618"/>
        <rect x="18" y="24" width="484" height="114" rx="10" fill="rgba(37,211,102,.05)" stroke="rgba(37,211,102,.28)" stroke-dasharray="4 4"/>
        <rect x="18" y="162" width="484" height="126" rx="10" fill="rgba(95,180,255,.05)" stroke="rgba(95,180,255,.28)" stroke-dasharray="4 4"/>
        <text class="zone" x="24" y="17" fill="#25d366">ZONE A · GALI 1-6</text>
        <text class="zone" x="24" y="303" fill="#5fb4ff">ZONE B · GALI 7-12</text>
        <text class="zone" x="400" y="17" fill="#f6b445" text-anchor="middle">ZONE C · MAIN ROAD</text>
        ${galis}
        <line class="road" x1="18" y1="150" x2="502" y2="150"/>
        <text class="lab" x="95" y="153.5" text-anchor="middle" style="font-size:8px;fill:#cfe3de">MAIN BAZAAR</text>
        <text class="lab" x="345" y="153.5" text-anchor="middle" style="font-size:8px;fill:#cfe3de">MASJID ROAD</text>
        <text class="lab" x="458" y="153.5" text-anchor="middle" style="font-size:8px;fill:#cfe3de">SCHOOL RD</text>
        ${route}
        <circle cx="260" cy="150" r="14" fill="#0a1618" stroke="#00a884" stroke-width="2.5"/>
        <text x="251" y="156" font-size="15">🏪</text>
        ${pins}
      </svg>`);
    $("#map-tag").textContent = `${orders.length} home${orders.length === 1 ? "" : "s"} on the map`;
    const mref = run && run.manifest_ref;
    paint("#manifest", mref || null, () => {
      if (!mref) return "";
      const s3 = mref.startsWith("s3://");
      return `<div class="manifest"><span class="cloud">${s3 ? "☁️" : "🗂️"}</span>
        <div style="flex:1;min-width:0"><b>${s3 ? "Rider manifest stored on Amazon S3 (private bucket)" : "Rider manifest saved (local demo mode)"}</b>
        <div class="mono" style="word-break:break-all">${esc(mref)}</div></div>
        <button class="go ghost" type="button" data-a="manifest" data-ref="${esc(mref)}">Open</button></div>`;
    });
  }

  function renderSave(f) {
    const { o, run, prop } = f;
    const pricing = (run && run.pricing) || (prop && prop.pricing) || null;
    if (!o || (!pricing && !o.shared_estimate)) {
      paint("#save", "empty", () => `<div class="empty-cc">Pick “Shared slot” on the phone to see the savings.</div>`);
      return;
    }
    if (!pricing || pricing.households < 2) {
      const e = o.shared_estimate || {};
      paint("#save", ["est", e.fee_now_pkr, e.fee_at_3_pkr, o.delivery_mode], () => `<div class="bars">
          <div class="bar"><div class="row"><span>Private delivery, 1 home</span><b>${rs(e.private_fee_pkr)}</b></div><div class="track"><div class="fill sep" style="width:100%"></div></div></div>
          <div class="bar"><div class="row"><span>Shared slot if 3 neighbours join</span><b>${rs(e.fee_at_3_pkr)}/home</b></div><div class="track"><div class="fill sh" style="width:${Math.round(100 * (e.fee_at_3_pkr || 0) / (e.private_fee_pkr || 1))}%"></div></div></div></div>
        <div class="pipe-note">${o.delivery_mode === "shared" ? "Waiting for neighbours in " + esc(zoneShort(o.zone_name)) + " · " + esc(o.slot_label) + " - the fee drops as homes join." : "Choose 2 · Shared slot on WhatsApp to pool the trip."}</div>
        <div class="rule">Sample pricing rule · never more than a private trip</div>`);
      return;
    }
    const sepW = 100;
    const shW = Math.max(6, Math.round(100 * pricing.shared_total_pkr / pricing.separate_total_pkr));
    const changed = paint("#save", ["full", pricing], () => `<div class="bars">
        <div class="bar"><div class="row"><span>${pricing.households} separate trips · ${pricing.households} × ${rs(pricing.private_fee_per_household_pkr)}</span><b>${rs(pricing.separate_total_pkr)}</b></div>
          <div class="track"><div class="fill sep" data-w="${sepW}"></div></div></div>
        <div class="bar"><div class="row"><span>One shared run · ${rs(pricing.rule.shared_run_base_pkr)} + ${rs(pricing.rule.shared_per_stop_pkr)} × ${pricing.households}</span><b>${rs(pricing.shared_total_pkr)}</b></div>
          <div class="track"><div class="fill sh" data-w="${shW}"></div></div></div></div>
      <div class="saved"><span class="big" id="saved-big" data-v="0">Rs 0</span><span>saved for the mohalla<br><small>${rs(pricing.fee_per_household_pkr)} per home instead of ${rs(pricing.private_fee_per_household_pkr)}</small></span></div>
      <div class="rule">${esc(pricing.rule_label || "Sample pricing rule")}</div>`);
    if (changed) {
      requestAnimationFrame(() => document.querySelectorAll("#save .fill[data-w]").forEach((el) => { el.style.width = el.dataset.w + "%"; }));
      countUp($("#saved-big"), pricing.savings_pkr, rs);
    }
  }

  function renderKhata(f) {
    const { o, cust } = f;
    paint("#khata", [cust, o && [o.order_id, o.credit_status, o.status, o.total_pkr]], () => {
      if (!cust) {
        if (o && o.credit_status === "approved") return `<div class="bal">${rs(0)} <small>balance</small></div><div class="pipe-note">Udhaar approved · it posts <b>once</b>, on delivery (≈ ${rs(o.total_pkr)}).</div>`;
        if (o && o.credit_status === "requested") return `<div class="empty-cc">Udhaar requested · waiting for the owner's decision.</div>`;
        return `<div class="empty-cc">No udhaar for this customer.</div>`;
      }
      return `<div class="bal">${rs(cust.balance_pkr)} <small>${esc(cust.customer_name)} owes</small></div>
        <table class="ledger">${cust.entries.slice(-4).reverse().map((e) => `<tr><td>${hm(e.created_at)}</td><td>${e.kind === "credit_sale" ? "Udhaar sale #" + e.order_id : "Repayment"}</td>
          <td class="r ${e.amount_pkr > 0 ? "plus" : "minus"}">${e.amount_pkr > 0 ? "+" : "−"}${rs(Math.abs(e.amount_pkr))}</td><td class="r"><b>${rs(e.running_balance_pkr)}</b></td></tr>`).join("")}</table>
        <div class="privacy">🔒 The rider's screen and the S3 manifest never show udhaar or balances.</div>`;
    });
  }

  function renderFeed() {
    const ev = (S.shop.events || []).slice(0, 12);
    const firstPaint = !S.seenEvents.size;
    paint("#feed", ev, () => ev.map((e) => {
      const key = e.at + e.summary;
      const fresh = !firstPaint && !S.seenEvents.has(key);
      S.seenEvents.add(key);
      return `<li class="${fresh ? "fresh" : ""}"><time>${hm(e.at)}</time><span>${EVENT_ICON[e.kind] || "•"}</span><span>${esc(e.summary)}</span></li>`;
    }).join(""));
  }

  function renderKpis() {
    const orders = (S.shop.orders || []).filter((o) => o.status !== "cancelled");
    const saved = (S.shop.runs || []).reduce((a, r) => a + ((r.pricing && r.pricing.savings_pkr) || 0), 0);
    const waiting = (S.shop.drafts || []).length + orders.filter((o) => o.credit_status === "requested" && ["needs_clarification", "pending_review"].includes(o.status)).length;
    countUp($("#k-orders"), orders.length, String);
    countUp($("#k-saved"), saved, rs);
    countUp($("#k-udhaar"), S.ledger.total_outstanding_pkr || 0, rs);
    countUp($("#k-wait"), waiting, String);
    $("#kpi-wait").classList.toggle("hot", waiting > 0);
  }

  function render() {
    const f = focus();
    const eo = f.o && f.o.status === "confirmed" && !f.run && f.o.confirmed_at && (Date.now() - new Date(f.o.confirmed_at)) / 1000 < EDIT_SECONDS;
    renderPhone(!!eo);
    renderPipe(f); renderAI(f); renderActions(f); renderMap(f); renderSave(f); renderKhata(f); renderFeed(); renderKpis();
  }

  async function tick() {
    if (S.ticking) return;
    S.ticking = true;
    try {
      const [thread, shop, ledger] = await Promise.all([
        api("GET", "/api/inbox/" + encodeURIComponent(S.cust)), api("GET", "/api/shop"), api("GET", "/api/ledger")]);
      S.thread = thread; S.shop = shop; S.ledger = ledger;
      render();
    } catch (e) {
      console.error(e);
    } finally {
      S.ticking = false;
    }
  }

  // ------------------------------------------------------------------ actions
  async function act(fn, ok) {
    try {
      const r = await fn();
      if (ok) toast(typeof ok === "function" ? ok(r) : ok);
      await tick();
      return r;
    } catch (e) {
      toast(e.message, "error");
      return null;
    }
  }

  document.addEventListener("change", (e) => {
    const s = e.target.closest("select[data-rider-for]");
    if (s) S.riderSel[s.dataset.riderFor] = s.value;
  });

  document.addEventListener("click", async (e) => {
    const pl = e.target.closest("[data-play]");
    if (pl) {
      const v = S.voice[pl.dataset.play];
      if (v && v.url) { const au = new Audio(v.url); pl.textContent = "❚❚"; au.onended = () => { pl.textContent = "▶"; }; au.play(); }
      else toast("Transcript only - the browser did not record audio", "warn");
      return;
    }
    const qr = e.target.closest("[data-qr]");
    if (qr) { sendMessage(qr.dataset.qr); return; }
    const sug = e.target.closest("[data-sug]");
    if (sug) { $("#msg").value = sug.dataset.sug; updateSendIcon(); $("#msg").focus(); return; }
    const b = e.target.closest("[data-a]");
    if (!b) return;
    const id = b.dataset.id;
    b.disabled = true;
    try {
      switch (b.dataset.a) {
        case "draft": await act(() => api("POST", `/api/drafts/${id}/approve`, {}),
          S.boot.modes.outbound === "demo" ? "✅ Approved by the owner · shown in the simulator" : "✅ Approved · waiting for a WhatsApp sender"); break;
        case "credit": await act(() => api("POST", `/api/orders/${id}/credit`, { decision: b.dataset.d }),
          b.dataset.d === "approve" ? "🤝 Udhaar approved explicitly by the owner" : "Udhaar declined → cash on delivery"); break;
        case "confirm": await act(() => api("POST", `/api/orders/${id}/confirm`), "📦 Confirmed · stock reserved"); break;
        case "seed": await act(() => api("POST", "/api/demo/seed-neighbors", { order_id: Number(id) }),
          (r) => r.added_order_ids.length ? "🏘️ 2 neighbours joined the same slot (synthetic, via the same intake)" : "Neighbours already in this slot"); break;
        case "run": {
          const pid = b.dataset.pid;
          const sel = document.querySelector(`select[data-rider-for="${CSS.escape(pid)}"]`);
          const rider = (sel && sel.value) || S.boot.riders[0].rider_id;
          await act(() => api("POST", "/api/runs", { order_ids: b.dataset.orders.split(",").map(Number), rider_id: rider }),
            (r) => r.already_approved ? "Run already approved - nothing duplicated"
              : (String(r.manifest_ref || "").startsWith("s3://") ? "🛵 Run approved · ☁️ manifest written to Amazon S3" : "🛵 Run approved · rider manifest saved"));
          break;
        }
        case "deliver": await act(() => api("POST", `/api/rider/stops/${id}/delivered`, { rider_id: b.dataset.rider || undefined }),
          (r) => r.already_delivered ? "♻️ Already delivered - no double charge" : "🎉 Delivered"); break;
        case "redeliver": await act(() => api("POST", `/api/rider/stops/${id}/delivered`, {}),
          (r) => r.already_delivered ? "♻️ Already delivered → ignored. The khata still has exactly one entry." : "Delivered"); break;
        case "repay": await act(() => api("POST", "/api/ledger/repayments", { customer_id: S.cust, amount_pkr: Number(b.dataset.amount),
          note: "Cash at counter (synthetic)", idempotency_key: uid() }), (r) => `💸 Repayment recorded · balance ${rs(r.balance_pkr)}`); break;
        case "replay": await sendMessage(S.last && S.last.text, true); break;
        case "receipt": await act(() => api("POST", `/api/receipts/${id}/send`), (r) => r.already_created ? "Receipt already created" : "🧾 Receipt drafted - approve it to send on WhatsApp"); break;
        case "viewreceipt": window.open(`/static/receipt.html?order=${id}`, "_blank", "noopener"); break;
        case "remind": await act(() => api("POST", "/api/khata/remind", { customer_id: S.cust }), "🔔 Payment reminder drafted - polite, max 1 per 24 h, sent only after approval"); break;
        case "manifest": {
          const m = await api("GET", "/api/manifests/open?ref=" + encodeURIComponent(b.dataset.ref));
          $("#modal-title").textContent = (b.dataset.ref.startsWith("s3://") ? "☁️ Read back from Amazon S3 · " : "Manifest · ") + b.dataset.ref;
          $("#modal-body").textContent = JSON.stringify(m, null, 2);
          $("#modal").showModal();
          break;
        }
        default: break;
      }
    } catch (err) {
      toast(err.message, "error");
    } finally {
      b.disabled = false;
    }
  });

  $("#composer").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("#msg").value.trim();
    if (!text) { toggleVoice(); return; }
    $("#msg").value = ""; updateSendIcon();
    sendMessage(text);
  });
  $("#msg").addEventListener("input", updateSendIcon);
  $("#msg").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#composer").requestSubmit(); }
  });
  $("#replay").addEventListener("click", () => S.last && sendMessage(S.last.text, true));
  $("#modal-close").addEventListener("click", () => $("#modal").close());
  $("#sound").addEventListener("click", () => { S.sound = !S.sound; $("#sound").textContent = S.sound ? "🔔" : "🔕"; if (S.sound) pop(660); });
  $("#reset").addEventListener("click", async () => {
    if (!confirm("Reset all demo data back to the synthetic seed?")) return;
    await act(() => api("POST", "/api/demo/reset"), "↺ Demo reset");
    S.last = null; $("#replay").disabled = true; S.seen.clear(); S.seenEvents.clear(); S.first = true; S.sig = {};
    S.boot = await api("GET", "/api/bootstrap");
    fillCustomers(); tick();
  });

  function fillCustomers() {
    const custs = S.boot.customers.slice();
    if (!custs.some((c) => c.customer_id === S.cust)) custs.push({ customer_id: S.cust, display_name: S.cust.replace("demo:", "") + " (new)" });
    $("#cust").innerHTML = custs.map((c) => `<option value="${esc(c.customer_id)}"${c.customer_id === S.cust ? " selected" : ""}>${esc(c.display_name)}</option>`).join("");
  }
  $("#cust").addEventListener("change", (e) => { S.cust = e.target.value; S.first = true; S.sig = {}; S.last = null; $("#replay").disabled = true; tick(); });
  $("#newcust").addEventListener("click", () => {
    S.cust = "demo:guest-" + Math.random().toString(36).slice(2, 6);
    fillCustomers(); S.first = true; S.sig = {}; S.last = null; $("#replay").disabled = true; tick();
  });

  setInterval(() => document.querySelectorAll(".cd[data-from]").forEach((el) => {
    const left = Math.max(0, EDIT_SECONDS - Math.floor((Date.now() - new Date(el.dataset.from)) / 1000));
    el.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")} left`;
  }), 500);

  function clock() { $("#clock").textContent = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).replace(/\s?[AP]M$/i, ""); }

  async function boot() {
    S.boot = await api("GET", "/api/bootstrap");
    $("#wa-name").textContent = S.boot.shop_name;
    $("#shopline").textContent = `${S.boot.shop_name} · manifests: ${S.boot.modes.manifest_publisher === "s3" ? "Amazon S3" : "local demo"}`;
    $("#kpis").innerHTML = [
      ["k-orders", "orders from WhatsApp", "good", "kpi-orders"], ["k-retyped", "typed again", "", "kpi-re"],
      ["k-saved", "saved by sharing", "good", "kpi-saved"], ["k-udhaar", "udhaar outstanding", "", "kpi-u"],
      ["k-wait", "waiting for owner", "", "kpi-wait"],
    ].map(([id, l, cls, wid]) => `<div class="kpi ${cls}" id="${wid}"><b id="${id}">${id === "k-retyped" ? "0" : "-"}</b><span>${l}</span></div>`).join("");
    $("#suggest").innerHTML = EXAMPLES.map((t) => `<button type="button" data-sug="${esc(t)}" dir="auto">${esc(t)}</button>`).join("");
    fillCustomers(); updateSendIcon(); clock(); setInterval(clock, 30000);
    await tick();
    setInterval(() => { if (!document.hidden) tick(); }, 1200);
  }
  boot().catch((e) => toast("Could not load: " + e.message, "error"));
})();
