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
    t.textContent = String(msg).replace(/^[\p{Extended_Pictographic}\uFE0F\u200D\s↺↻→]+/u, "");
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
    receipt: "Receipt", payment_reminder: "Payment reminder", creator_proposal: "Collab proposal" };
  const EVENT_ICON = { intake: "💬", intake_duplicate: "♻️", draft_approved: "✅", draft_discarded: "🗑️", credit_decision: "🤝",
    order_confirmed: "📦", demo_seed: "🏘️", run_approved: "🛵", delivered: "🎉", delivery_duplicate: "♻️", repayment: "💸",
    reset: "↺", delivery_mode: "🔁", order_cancelled: "✖️", profile: "🏪", reminder: "🔔", receipt: "🧾",
    order_edit: "✏️", pulse: "📈", purchase_order: "🚚", creator: "🎬", payment_proof: "📷" };
  const EDIT_SECONDS = 10 * 60;   // keep in sync with mohalla_run/edit_window.py

  const S = {
    boot: null, cust: "demo:judge", thread: null, shop: null, ledger: null, typing: false, last: null, sound: true,
    seen: new Set(), seenEvents: new Set(), first: true, sig: {}, ticking: false, riderSel: {}, busy: false, voice: {},
    proofs: { pending: [], recent: [], by_message: {} }, imgs: {}, imgLoading: {}, opt: null, lastSlip: null,
  };
  // Opened on a phone: show only the chat, as this phone's own customer, with replies that need no owner tap.
  const ON_PHONE = /[?&]phone=1\b/.test(location.search) || (window.matchMedia && matchMedia("(max-width: 760px)").matches);
  const IS_LOOPBACK = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  const IS_PRIVATE_LAN = /^(?:192\.168\.|10\.|172\.(?:1[6-9]|2\d|3[01])\.)/.test(location.hostname);
  if (ON_PHONE) {
    document.body.classList.add("on-phone");
    let id = null;
    try { id = localStorage.getItem("mohalla-phone-id"); } catch (e) { /* storage blocked */ }
    if (!id || !/^demo:phone-[a-z0-9]{4,12}$/.test(id)) {
      id = "demo:phone-" + Math.random().toString(36).slice(2, 8);
      try { localStorage.setItem("mohalla-phone-id", id); } catch (e) { /* fine: a new id next time */ }
    }
    S.cust = id;
  }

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
    const changed = paint("#chat", { msgs, q: t.quick_replies, pending, editOpen, v: Object.keys(S.voice), im: Object.keys(S.imgs),
      op: S.opt && S.opt.mid, pr: (S.proofs.recent || []).map((p) => p.proof_id + p.status) }, () => {
      let h = `<div class="chip-day">Today</div>
        <div class="chip-sys">${ON_PHONE ? "Demo chat. Replies are automatic; the shop still approves udhaar and payments." : "Demo chat with made-up data. The shop owner approves every reply before it is sent."}</div>`;
      msgs.forEach((m, i) => {
        const key = (m.type === "in" ? "i:" + m.message_id : "o:" + m.draft_id);
        const isNew = !S.first && !S.seen.has(key);
        if (m.type !== "pending") S.seen.add(key);
        if (m.type === "in") {
          const read = i < lastOut;
          const vn = S.voice[m.message_id];
          const meta = `<span class="meta">${hm(m.at)}<span class="tick${read ? " read" : ""}">✓✓</span></span>`;
          if (/^📷/.test(m.text || "")) {
            h += imgBubble(m.message_id, meta, isNew);
          } else if (vn) {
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
      if (S.opt && !msgs.some((m) => m.message_id === S.opt.mid)) h += imgBubble(S.opt.mid, `<span class="meta">${hm(new Date().toISOString())}</span>`, true);
      if (pending) h += `<div class="chip-sys">The shop is checking your message</div>`;
      if (editOpen) h += `<div class="chip-sys">Order confirmed. You can still add or change items for 10 minutes.</div>`;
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
      const [res] = await Promise.all([api("POST", ON_PHONE ? "/api/phone/message" : "/api/intake", payload), sleep(650)]);
      if (opts.voice) S.voice[payload.message_id] = opts.voice;
      if (!replay) { S.last = payload; $("#replay").disabled = false; }
      if (ON_PHONE) { /* the phone shows the chat itself; no shop-side toasts */ }
      else if (res.duplicate) toast("♻️ Same WhatsApp message ID arrived again → ignored. No new order, no new draft, no charge.", "warn");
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
    (S.proofs.pending || []).slice().sort((a, b) => (b.customer_id === S.cust) - (a.customer_id === S.cust)).forEach((p) => {
      const thumb = S.imgs[p.message_id];
      if (!thumb) loadImg(p.message_id, p.proof_id);
      const how = p.engine ? `Read by ${p.engine}${p.ocr_ms ? " in " + (p.ocr_ms / 1000).toFixed(1) + " s" : ""}` : "Not read automatically";
      const no = { label: "Not received", a: "proof-no", id: p.proof_id, cls: "ghost" };
      if (p.flags.includes("duplicate_txid") || p.flags.includes("duplicate_image")) {
        acts.push({ ic: "⚠️", img: thumb, title: `Reused screenshot? ${rs(p.amount_pkr || 0)} · TxID ${p.txid}`,
          sub: `This reference or screenshot was already confirmed, so it is not counted again. ${how}.`,
          btns: [{ label: "Reply: not received", a: "proof-no", id: p.proof_id, cls: "amber" }] });
      } else if (!p.amount_pkr) {
        acts.push({ ic: "📷", img: thumb, title: `Payment screenshot from ${p.customer_name}`,
          sub: `The amount could not be read. Check the image, then record it. Udhaar ${rs(p.balance_pkr)}.`,
          btns: p.balance_pkr > 0 ? [{ label: "Enter amount received", a: "proof-enter", id: p.proof_id }, no] : [no] });
      } else {
        acts.push({ ic: "📷", img: thumb, title: `Payment screenshot · ${rs(p.amount_pkr)} from ${p.customer_name}`,
          sub: `${how}${p.txid ? ` · TxID ${p.txid}` : ""} · udhaar ${rs(p.balance_pkr)} → ${rs(p.balance_after_pkr)}`
            + `${p.flags.includes("more_than_owed") ? " (paid more than owed)" : ""}. You confirm; there is no bank check.`,
          btns: p.can_confirm ? [{ label: `Confirm ${rs(p.confirm_amount_pkr)} received`, a: "proof-ok", id: p.proof_id }, no] : [no] });
      }
    });
    const drafts = (S.shop.drafts || []).slice().sort((a, b) => (b.recipient === S.cust) - (a.recipient === S.cust));
    drafts.slice(0, 3).forEach((d) => acts.push({
      ic: d.recipient_kind === "group" ? "📢" : d.recipient_kind === "supplier" ? "🚚" : d.recipient_kind === "creator" ? "🎬" : "💬",
      title: d.recipient_kind === "group" ? "Post to the mohalla WhatsApp group"
        : d.recipient_kind === "supplier" ? "Purchase order to supplier (spends money)"
        : d.recipient_kind === "creator" ? "Collab proposal to a creator (spends money)" : `Reply to ${d.recipient_name}`,
      sub: (KIND[d.kind] ? KIND[d.kind] + ": " : "") + d.body.split("\n").slice(0, 2).join(" · "),
      btns: [{ label: d.recipient_kind === "group" ? "Approve post" : d.recipient_kind === "supplier" ? "Approve PO"
        : d.recipient_kind === "creator" ? "Approve proposal" : "Approve & send", a: "draft", id: d.draft_id }],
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
      ic: "📦", title: `Rider ${String(r.rider_name).replace(/\s*\(.*\)\s*$/, "")}: deliver to ${s.customer_name}`,
      sub: `${s.area} · ${s.payment_note}`, btns: [{ label: "Mark delivered", a: "deliver", id: s.order_id, rider: r.rider_id }],
    })));
    if (cust && cust.balance_pkr > 0) {
      acts.push({ ic: "💸", title: `Repayment · balance ${rs(cust.balance_pkr)}`, sub: "Partial payments allowed; the running balance updates",
        btns: [{ label: `+ ${rs(Math.min(200, cust.balance_pkr))} received`, a: "repay", amount: Math.min(200, cust.balance_pkr) },
          { label: "Send reminder", a: "remind", cls: "ghost" }] });
    }
    const list = acts.slice(0, 7);
    // Keep the current demo's controls in place and append actionable orders from other phones.
    (S.shop.orders || []).filter((x) => x.customer_id !== S.cust && String(x.customer_id).startsWith("demo:phone-") && ((x.credit_status === "requested"
      && ["needs_clarification", "pending_review"].includes(x.status)) || (x.status === "pending_review" && x.ready_to_confirm)))
      .sort((a, b) => b.order_id - a.order_id).slice(0, 3).forEach((x) => {
        const who = x.customer_name || String(x.customer_id).replace("demo:", "");
        const chat = { label: "Open chat", a: "open", id: x.customer_id, cls: "ghost" };
        if (x.credit_status === "requested") {
          list.push({ ic: "🤝", title: `Udhaar request · ${rs(x.subtotal_pkr)} · ${who}`, sub: `Phone order #${x.order_id}: the customer wants to pay later.`,
            btns: [{ label: "Approve udhaar", a: "credit", id: x.order_id, d: "approve", cls: "amber" },
              { label: "Decline → cash", a: "credit", id: x.order_id, d: "decline", cls: "ghost" }, chat] });
        } else {
          list.push({ ic: "📦", title: `Confirm order #${x.order_id} · ${who}`, sub: `Phone order · items ${rs(x.subtotal_pkr)} · ${x.delivery_mode || ""} delivery`,
            btns: [{ label: "Confirm", a: "confirm", id: x.order_id }, chat] });
        }
      });
    const nextIdx = list.findIndex((x) => x.btns);
    paint("#acts", [list, S.boot.riders], () => {
      if (!list.length) return `<div class="empty-cc">${o ? "All caught up ✓" : "Waiting for the first WhatsApp order…"}</div>`;
      return list.map((x, i) => `<div class="act${i === nextIdx ? " next" : ""}">${x.img ? `<img class="thumb" src="${x.img}" alt="Payment screenshot">` : `<div class="ic">${x.ic}</div>`}
        <div class="tx"><b>${esc(x.title)}${x.timer ? ` · <span class="cd" data-from="${esc(x.timer)}"></span>` : ""}</b><small>${esc(x.sub || "")}</small></div>
        <div class="bt">${x.wait ? `<span class="waiting"><span class="spinner"></span></span>` : ""}
          ${x.rider ? `<select data-rider-for="${esc(x.rider)}">${S.boot.riders.map((r) => `<option value="${esc(r.rider_id)}"${S.riderSel[x.rider] === r.rider_id ? " selected" : ""}>${esc(r.name.split(" (")[0])}</option>`).join("")}</select>` : ""}
          ${(x.btns || []).map((b) => `<button class="go ${b.cls || ""}" type="button" data-a="${b.a}" data-id="${esc(String(b.id || ""))}" data-d="${b.d || ""}"
            data-orders="${b.orders || ""}" data-pid="${esc(b.pid || "")}" data-rider="${esc(b.rider || "")}" data-amount="${b.amount || ""}">${esc(b.label)}</button>`).join("")}
        </div></div>`).join("");
    });
    paint("#act-foot", [o && o.status, !!S.last], () => {
      const b = [];
      if (S.last) b.push(`<button class="pill-btn" type="button" data-a="replay">Replay WhatsApp message (same ID)</button>`);
      if (o && o.status === "delivered") b.push(`<button class="pill-btn" type="button" data-a="redeliver" data-id="${o.order_id}">Tap “delivered” again</button>`);
      return b.join("");
    });
  }

  const GX = (g) => 52 + ((g - 1) % 6) * 83;
  const LANDMARK = { "Main Bazaar": 95, "Masjid Road": 345, "School Road": 455 };
  const PIN = { needs_clarification: "#d08a1a", pending_review: "#d08a1a", confirmed: "#2f6fe4", assigned: "#7a5ad8", delivered: "#0b8a5f" };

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
        ${x.status === "delivered" ? `<text x="${p.x - 4}" y="${p.y + 3.5}" style="fill:#ffffff;font-weight:900">✓</text>` : ""}
        <text x="${p.x + 11}" y="${p.y + 3.5}">${esc(name)}${me ? " ★" : ""}</text></g>`;
    }).join("");
    const galis = [1, 2, 3, 4, 5, 6].map((g) => `<line class="street" x1="${GX(g)}" y1="150" x2="${GX(g)}" y2="46"/><text class="lab" x="${GX(g)}" y="40" text-anchor="middle">Gali ${g}</text>`).join("")
      + [7, 8, 9, 10, 11, 12].map((g) => `<line class="street" x1="${GX(g)}" y1="150" x2="${GX(g)}" y2="262"/><text class="lab" x="${GX(g)}" y="278" text-anchor="middle">Gali ${g}</text>`).join("");
    paint("#map", [orders.map((x) => [x.order_id, x.area, x.status]), o && o.order_id, shownRun && [shownRun.run_id, shownRun.status]], () => `
      <svg viewBox="0 0 520 310" role="img" aria-label="Map of the mohalla with order pins and the rider route">
        <rect x="0" y="0" width="520" height="310" rx="12" fill="#f8f9fb"/>
        <rect x="18" y="24" width="484" height="114" rx="10" fill="rgba(11,138,95,.04)" stroke="rgba(11,138,95,.3)" stroke-dasharray="4 4"/>
        <rect x="18" y="162" width="484" height="126" rx="10" fill="rgba(36,89,214,.04)" stroke="rgba(36,89,214,.28)" stroke-dasharray="4 4"/>
        <text class="zone" x="24" y="17" fill="#0b8a5f">ZONE A · GALI 1-6</text>
        <text class="zone" x="24" y="303" fill="#2459d6">ZONE B · GALI 7-12</text>
        <text class="zone" x="400" y="17" fill="#b26a00" text-anchor="middle">ZONE C · MAIN ROAD</text>
        ${galis}
        <line class="road" x1="18" y1="150" x2="502" y2="150"/>
        <text class="lab" x="95" y="153.5" text-anchor="middle" style="font-size:8px;fill:#cfe3de">MAIN BAZAAR</text>
        <text class="lab" x="345" y="153.5" text-anchor="middle" style="font-size:8px;fill:#cfe3de">MASJID ROAD</text>
        <text class="lab" x="458" y="153.5" text-anchor="middle" style="font-size:8px;fill:#cfe3de">SCHOOL RD</text>
        ${route}
        <circle cx="260" cy="150" r="14" fill="#ffffff" stroke="#0a7c63" stroke-width="2"/>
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
      const paid = cust.balance_pkr === 0 && cust.entries.some((e) => e.amount_pkr < 0);
      return `<div class="bal">${rs(cust.balance_pkr)} <small>${esc(cust.customer_name)} owes</small>${paid ? `<span class="paid">PAID ✓</span>` : ""}</div>
        <table class="ledger">${cust.entries.slice(-4).reverse().map((e) => `<tr><td>${hm(e.created_at)}</td><td>${e.kind === "credit_sale" ? "Udhaar sale #" + e.order_id : "Repayment"}</td>
          <td class="r ${e.amount_pkr > 0 ? "plus" : "minus"}">${e.amount_pkr > 0 ? "+" : "−"}${rs(Math.abs(e.amount_pkr))}</td><td class="r"><b>${rs(e.running_balance_pkr)}</b></td></tr>`).join("")}</table>
        <div class="privacy">The rider's screen and the S3 manifest never show udhaar or balances.</div>`;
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
      const [thread, shop, ledger, proofs] = await Promise.all([
        api("GET", "/api/inbox/" + encodeURIComponent(S.cust)), api("GET", "/api/shop"), api("GET", "/api/ledger"),
        api("GET", "/api/payproof").catch(() => S.proofs)]);
      S.thread = thread; S.shop = shop; S.ledger = ledger; S.proofs = proofs || S.proofs;
      const phoneOrders = (shop.orders || []).filter((x) => String(x.customer_id).startsWith("demo:phone-"));
      const phoneKey = phoneOrders.map((x) => x.order_id).join(",");
      if (S.phoneKey !== undefined && phoneKey !== S.phoneKey && !ON_PHONE) {
        const known = S.phoneKey.split(",");
        const fresh = phoneOrders.find((x) => !known.includes(String(x.order_id)));
        if (fresh) { toast(`New order from a phone · ${fresh.customer_name || "customer"}`); pop(880); }
        fillCustomers();
      }
      S.phoneKey = phoneKey;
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
        case "open": S.cust = id; fillCustomers(); S.first = true; S.sig = {}; S.last = null; $("#replay").disabled = true; await tick(); break;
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
        case "proof-ok": await act(() => api("POST", `/api/payproof/${id}/confirm`, b.dataset.amount ? { amount_pkr: Number(b.dataset.amount) } : {}),
          (r) => r.already_confirmed ? "♻️ Already recorded · no double entry" : `💸 Payment confirmed · udhaar now ${rs(r.balance_pkr)}`); break;
        case "proof-enter": {
          const amount = prompt("Enter the whole rupee amount you checked in your account.");
          if (amount === null || !/^\d+$/.test(amount.trim())) break;
          await act(() => api("POST", `/api/payproof/${id}/confirm`, {amount_pkr: Number(amount)}),
            (r) => `💸 Payment confirmed · udhaar now ${rs(r.balance_pkr)}`);
          break;
        }
        case "proof-no": await act(() => api("POST", `/api/payproof/${id}/reject`), "Marked not received · a polite reply is drafted for your approval"); break;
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
  $("#sound").addEventListener("click", () => { S.sound = !S.sound; $("#sound").textContent = S.sound ? "Sound on" : "Sound off"; if (S.sound) pop(660); });
  $("#reset").addEventListener("click", async () => {
    if (!confirm("Reset all demo data back to the synthetic seed?")) return;
    await act(() => api("POST", "/api/demo/reset"), "↺ Demo reset");
    S.last = null; $("#replay").disabled = true; S.seen.clear(); S.seenEvents.clear(); S.first = true; S.sig = {};
    S.boot = await api("GET", "/api/bootstrap");
    fillCustomers(); tick();
  });

  function fillCustomers() {
    const custs = S.boot.customers.slice();
    ((S.shop && S.shop.orders) || []).forEach((o) => {
      if (String(o.customer_id).startsWith("demo:phone-") && !custs.some((c) => c.customer_id === o.customer_id))
        custs.push({ customer_id: o.customer_id, display_name: o.customer_name || o.customer_id.replace("demo:", "") });
    });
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

  // ------------------------------------------------------------------ payment screenshots
  const OCR = { worker: null, p: null };
  function ocrPill(state, text) { const el = $("#ocr-pill"); if (el) { el.dataset.state = state; el.textContent = text; } }
  async function waitFor(fn, ms) { const t0 = Date.now(); while (!fn() && Date.now() - t0 < ms) await sleep(200); return fn(); }
  function ocrReady() {
    if (OCR.worker) return Promise.resolve(OCR.worker);
    if (!OCR.p) {
      ocrPill("loading", "Slip reader loading…");
      OCR.p = waitFor(() => window.Tesseract || window.__ocrFailed, 12000).then(() => {
        if (!window.Tesseract) throw new Error("The local slip reader did not load.");
        const base = location.origin + "/static/vendor/receipt-ocr/";
        return window.Tesseract.createWorker("eng", 1, {
          workerPath: base + "worker.min.js", corePath: base + "tesseract-core-lstm.wasm.js",
          langPath: base.slice(0, -1), cacheMethod: "none",
        });
      }).then((w) => { OCR.worker = w; ocrPill("ready", "Slip reader ready"); return w; })
        .catch((e) => { OCR.p = null; ocrPill("off", "Slip reader offline"); throw e; });
    }
    return OCR.p;
  }
  async function ocrRead(src) {
    try {
      const w = await ocrReady();
      const t0 = performance.now();
      const { data } = await w.recognize(src);
      return { text: (data && data.text) || "", engine: "Tesseract.js (in the browser)", ms: Math.round(performance.now() - t0) };
    } catch (e) {
      console.warn("Browser OCR unavailable:", e);
      return { text: "", engine: "", ms: null };
    }
  }
  function proofFor(mid) {
    const id = (S.proofs.by_message || {})[mid];
    return id ? (S.proofs.recent || []).find((p) => p.proof_id === id) || null : null;
  }
  async function loadImg(mid, pid) {
    if (S.imgs[mid] || S.imgLoading[mid]) return;
    S.imgLoading[mid] = true;
    try { S.imgs[mid] = (await api("GET", `/api/payproof/${pid}/image`)).data_url; if (S.thread) render(); } catch (e) { console.warn(e); }
  }
  function imgBubble(mid, meta, isNew) {
    const src = S.imgs[mid];
    const p = proofFor(mid);
    if (!src && p) loadImg(mid, p.proof_id);
    const reading = S.opt && S.opt.mid === mid;
    const cap = reading ? `🔍 ${esc(S.opt.stage)}`
      : !p ? "📷 Payment screenshot"
      : p.status === "confirmed" ? `✅ Shop confirmed <b>${rs(p.confirmed_amount_pkr || p.amount_pkr)}</b>`
      : p.status === "rejected" ? "✕ Shop could not confirm this payment"
      : (p.flags || []).includes("duplicate_txid") ? `⚠️ TxID ${esc(p.txid)} was already used`
      : p.amount_pkr ? `✓ Read <b>${rs(p.amount_pkr)}</b>${p.txid ? ` · TxID ${esc(p.txid)}` : ""}` : "The shop will check this screenshot";
    return `<div class="msg out img${isNew ? " new" : ""}"><div class="pic${reading ? " scan" : ""}">${src ? `<img src="${src}" alt="Payment screenshot">`
      : `<div class="ph"></div>`}</div><div class="cap">${cap}</div>${meta}</div>`;
  }
  function drawSlip({ amount, txid, to, from }) {
    const W = 600, H = 860, k = 1.25;
    const c = document.createElement("canvas"); c.width = W * k; c.height = H * k;
    const g = c.getContext("2d"); g.scale(k, k);
    const F = (w, px) => `${w} ${px}px "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif`;
    const money = `Rs ${Number(amount).toLocaleString("en-US")}.00`;
    g.fillStyle = "#ffffff"; g.fillRect(0, 0, W, H);
    const hg = g.createLinearGradient(0, 0, W, 0); hg.addColorStop(0, "#4338ca"); hg.addColorStop(1, "#7c3aed");
    g.fillStyle = hg; g.fillRect(0, 0, W, 118);
    g.textBaseline = "middle"; g.fillStyle = "#ffffff"; g.font = F(800, 34); g.fillText("DEMO WALLET", 36, 50);
    g.globalAlpha = 0.85; g.font = F(500, 18); g.fillText("Sample slip for the Mohalla Run demo", 36, 88); g.globalAlpha = 1;
    g.fillStyle = "#16a34a"; g.beginPath(); g.arc(W / 2, 200, 44, 0, Math.PI * 2); g.fill();
    g.strokeStyle = "#ffffff"; g.lineWidth = 9; g.lineCap = "round"; g.lineJoin = "round";
    g.beginPath(); g.moveTo(W / 2 - 20, 202); g.lineTo(W / 2 - 5, 217); g.lineTo(W / 2 + 21, 186); g.stroke();
    g.textAlign = "center"; g.fillStyle = "#111827"; g.font = F(600, 30); g.fillText("Payment successful", W / 2, 284);
    g.font = F(800, 64); g.fillText(money, W / 2, 360);
    const d = new Date();
    const when = d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" }) + " " + d.toTimeString().slice(0, 5);
    let y = 452;
    [["Amount", money], ["Sent to", to], ["From", from], ["Transaction ID", txid], ["Date", when]].forEach(([l, v]) => {
      g.strokeStyle = "#e5e7eb"; g.lineWidth = 2; g.setLineDash([6, 6]); g.beginPath(); g.moveTo(36, y - 32); g.lineTo(W - 36, y - 32); g.stroke(); g.setLineDash([]);
      g.textAlign = "left"; g.fillStyle = "#6b7280"; g.font = F(500, 26); g.fillText(l, 36, y);
      g.textAlign = "right"; g.fillStyle = "#111827"; g.font = F(700, 26); g.fillText(String(v), W - 36, y);
      y += 62;
    });
    g.fillStyle = "#fef2f2"; g.fillRect(0, H - 92, W, 92);
    g.textAlign = "center"; g.fillStyle = "#b91c1c"; g.font = F(700, 20); g.fillText("SAMPLE SLIP · NOT A REAL RECEIPT", W / 2, H - 58);
    g.fillStyle = "#9ca3af"; g.font = F(500, 15); g.fillText("Made by the live demo and read back with OCR", W / 2, H - 30);
    return c;
  }
  function custBalance() {
    const c = S.ledger && (S.ledger.customers || []).find((x) => x.customer_id === S.cust);
    return c ? c.balance_pkr : 0;
  }
  function openAttach() {
    const owed = custBalance(), part = Math.max(10, Math.round(owed / 20) * 10);
    const el = $("#attach");
    el.innerHTML = `
      <button type="button" data-attach="full"${owed ? "" : " disabled"}><i style="--c:#e4dcff">🧾</i><span>Payment slip<b>${owed ? rs(owed) : "no udhaar"}</b></span></button>
      <button type="button" data-attach="part"${owed > 20 ? "" : " disabled"}><i style="--c:#ffe5cc">🪙</i><span>Part payment<b>${owed > 20 ? rs(part) : "-"}</b></span></button>
      <button type="button" data-attach="again"${S.lastSlip ? "" : " disabled"}><i style="--c:#ffd7df">♻️</i><span>Same slip<b>reuse test</b></span></button>
      <button type="button" data-attach="upload"><i style="--c:#cdf3e3">🖼️</i><span>Gallery<b>real screenshot</b></span></button>`;
    el.hidden = false;
  }
  async function sendImage(dataUrl, src) {
    const mid = "wamid.img." + uid();
    S.imgs[mid] = dataUrl;
    S.opt = { mid, stage: "Reading the amount…" };
    if (S.thread) render();
    const r = await ocrRead(src || dataUrl);
    S.opt = { mid, stage: r.text ? "Matching it to the khata…" : "Sending to the shop…" };
    if (S.thread) render();
    try {
      const res = await api("POST", "/api/payproof", { message_id: mid, customer_id: S.cust, image: dataUrl, ocr_text: r.text, ocr_engine: r.engine, ocr_ms: r.ms });
      const p = res.proof;
      if (p.flags.includes("duplicate_txid")) toast(`⚠️ Transaction ID ${p.txid} was already used · flagged for the owner`, "warn");
      else if (p.amount_pkr) toast(`📷 Screenshot read: ${rs(p.amount_pkr)}${p.txid ? " · TxID " + p.txid : ""} · the owner confirms with one tap`);
      else toast("📷 The amount could not be read · the owner will check the screenshot", "warn");
      pop(660);
    } catch (e) {
      toast(e.message, "error");
    }
    S.opt = null;
    await tick();
  }
  async function sendSlip(kind) {
    const owed = custBalance();
    let amount, txid;
    if (kind === "again" && S.lastSlip) ({ amount, txid } = S.lastSlip);
    else {
      amount = kind === "part" ? Math.max(10, Math.round(owed / 20) * 10) : owed;
      txid = String(Math.floor(1e9 + Math.random() * 9e9));
    }
    if (!amount) return toast("This customer has no udhaar to pay", "warn");
    S.lastSlip = { amount, txid };
    const canvas = drawSlip({ amount, txid, to: S.boot.shop_name, from: (S.thread && S.thread.customer_name) || "Customer" });
    await sendImage(canvas.toDataURL("image/png"), canvas);
  }
  async function shrink(file) {
    const img = await new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = URL.createObjectURL(file); });
    const k = Math.min(1, 1100 / Math.max(img.width, img.height));
    const c = document.createElement("canvas"); c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    let q = 0.85, url = c.toDataURL("image/jpeg", q);
    while (url.length > 520000 && q > 0.4) { q -= 0.15; url = c.toDataURL("image/jpeg", q); }
    return { url, canvas: c };
  }
  $("#attach-btn").addEventListener("click", (e) => { e.preventDefault(); const el = $("#attach"); if (el.hidden) openAttach(); else el.hidden = true; });
  $("#cam-btn").addEventListener("click", (e) => { e.preventDefault(); $("#file-in").click(); });
  $("#attach").addEventListener("click", (e) => {
    const b = e.target.closest("[data-attach]");
    if (!b || b.disabled) return;
    $("#attach").hidden = true;
    if (b.dataset.attach === "upload") $("#file-in").click(); else sendSlip(b.dataset.attach);
  });
  $("#file-in").addEventListener("change", async (e) => {
    const f = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!f) return;
    try { const { url, canvas } = await shrink(f); await sendImage(url, canvas); } catch (err) { toast("Could not open that image", "error"); }
  });
  document.addEventListener("click", (e) => { const el = $("#attach"); if (el && !el.hidden && !e.target.closest("#attach, #attach-btn")) el.hidden = true; });

  async function openPhoneModal() {
    const dlg = $("#phone-modal");
    dlg.showModal();
    let url = location.origin + "/static/live.html?phone=1";
    let hint = IS_LOOPBACK || IS_PRIVATE_LAN ? "" : "The public link opens a separate demo session on the phone.";
    if (IS_LOOPBACK) {
      try {
        const link = await api("GET", "/api/phone/link");
        url = link.url + "?phone=1";
        hint = link.reachable ? "" : link.hint || "";
      } catch (e) { /* keep the page URL */ }
    }
    $("#pm-url").textContent = url;
    $("#pm-hint").textContent = hint;
    const box = $("#pm-qr");
    box.textContent = "";
    if (window.QRCode) new QRCode(box, { text: url, width: 180, height: 180, correctLevel: QRCode.CorrectLevel.M });
    else box.textContent = "QR library did not load";
  }
  $("#phone-btn").addEventListener("click", () => openPhoneModal().catch((e) => toast(e.message, "error")));
  $("#pm-close").addEventListener("click", () => $("#phone-modal").close());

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
    if (ON_PHONE) await api("POST", "/api/phone/join", { customer_id: S.cust });
    if (!IS_LOOPBACK) $("#reset").hidden = true;
    await tick();
    setInterval(() => { if (!document.hidden) tick(); }, 1200);
    setTimeout(() => ocrReady().catch(() => {}), 1500);   // warm up the slip reader in the background
  }
  boot().catch((e) => toast("Could not load: " + e.message, "error"));
})();
