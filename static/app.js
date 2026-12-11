"use strict";
(() => {
  // ------------------------------------------------------------------ helpers
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const rs = (n) => (n == null ? "Rs ?" : "Rs " + Number(n).toLocaleString("en-US"));
  const qty = (q) => (q == null ? "?" : String(Math.round(Number(q) * 1000) / 1000));
  const clock = (iso) => {
    if (!iso) return "";
    const d = new Date(iso);
    return isNaN(d) ? "" : d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  };
  const uid = () => (window.crypto && crypto.randomUUID ? crypto.randomUUID()
    : Date.now().toString(36) + Math.random().toString(36).slice(2));

  async function api(method, path, body) {
    const res = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    let data = {};
    try { data = await res.json(); } catch (e) { /* non-JSON */ }
    if (!res.ok) throw new Error(data.error || res.statusText || "Request failed");
    return data;
  }

  let toastTimer = null;
  function toast(msg, kind = "ok") {
    const t = $("#toast");
    t.textContent = msg;
    t.className = "show " + (kind === "ok" ? "" : kind);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.className = ""; }, kind === "error" ? 6000 : 3800);
  }

  const STATUS = {
    needs_clarification: ["Needs clarification", "warn"],
    pending_review: ["Ready for review", "info"],
    confirmed: ["Confirmed · waiting for a run", "ok"],
    assigned: ["Out for delivery", "run"],
    delivered: ["Delivered", "done"],
    cancelled: ["Cancelled", "muted"],
  };
  const KIND = {
    help: "How-to-order reply", clarification: "Clarification question", options: "Delivery options",
    summary: "Order summary", confirmation: "Order confirmation", khata_update: "Khata update",
    group_announcement: "Group post (no names, no credit)",
  };
  const ACTION = {
    order_created: "New order parsed - see the shop queue",
    order_updated: "Reply merged into the open order",
    acknowledged: "Acknowledged - no change",
    not_understood: "No items found - a how-to-order reply was drafted",
  };
  const EXAMPLES = [
    "2 kilo atta aur 1 litre doodh, Gali 4, shaam 6 baje, kal pay karunga.",
    "۲ کلو آٹا اور ۱ لیٹر دودھ، گلی ۴، شام ۶ بجے، کل پیسے دوں گا",
    "2 kg flour and 1 litre milk to Street 4 at 6 pm, I'll pay tomorrow",
    "1 kilo daal aur doodh, Gali 9, kal subah 11 baje",
  ];

  const state = {
    boot: null,
    tab: "inbox",
    customerId: "demo:judge",
    lastMsg: null,
    replayMsg: null,
    lastResult: null,
    riderId: null,
    sig: {},
    busy: false,
  };

  // Re-render a container only when its data changed (keeps focus, scroll and edits intact).
  function paint(id, data, html) {
    const sig = JSON.stringify(data);
    if (state.sig[id] === sig) return false;
    state.sig[id] = sig;
    $(id).innerHTML = html();
    return true;
  }

  // ------------------------------------------------------------------ tabs
  function setTab(tab) {
    if (!["inbox", "shop", "rider", "khata"].includes(tab)) tab = "inbox";
    const changed = state.tab !== tab;
    state.tab = tab;
    $$(".tab").forEach((s) => { s.hidden = s.id !== "tab-" + tab; });
    $$(".tabs a").forEach((a) => a.classList.toggle("active", a.dataset.tab === tab));
    if (changed) window.scrollTo(0, 0);
    refresh();
  }
  window.addEventListener("hashchange", () => setTab(location.hash.slice(1)));

  // ------------------------------------------------------------------ shared renderers
  function statusChip(status) {
    const [label, cls] = STATUS[status] || [status, ""];
    return `<span class="chip ${cls}">${esc(label)}</span>`;
  }

  function linesTable(o) {
    const rows = o.lines.map((l) => {
      if (l.issue === "unknown_item") {
        return `<tr class="issue"><td colspan="3">“${esc(l.raw)}” - not in catalog (skipped)</td></tr>`;
      }
      if (l.issue === "ambiguous") {
        return `<tr class="issue"><td colspan="3">“${esc(l.raw)}” - which one? ${esc(l.candidate_names.join(" / "))}</td></tr>`;
      }
      const name = esc(l.name_roman || l.sku);
      const ur = l.name_ur ? `<span class="ur" dir="rtl" lang="ur">${esc(l.name_ur)}</span>` : "";
      if (l.line_total_pkr == null) {
        return `<tr class="issue"><td>${name}${ur}</td><td class="num">${l.quantity == null ? "qty?" : esc(qty(l.quantity) + " " + l.unit)}</td><td class="num">-</td></tr>`;
      }
      return `<tr><td>${name}${ur}<span class="sub">said: “${esc(l.raw)}”</span></td>
        <td class="num">${esc(qty(l.quantity))} ${esc(l.unit)} × ${rs(l.unit_price_pkr)}</td>
        <td class="num">${rs(l.line_total_pkr)}</td></tr>`;
    }).join("");
    return `<table class="lines">${rows}</table>`;
  }

  function optionsBlock(o) {
    const e = o.shared_estimate;
    if (!e || !["needs_clarification", "pending_review"].includes(o.status)) return "";
    const households = e.households_if_joined;
    return `<div class="options">
      <div class="opt${o.delivery_mode === "private" ? " shared" : ""}"><b>1 · Private delivery</b><span>${rs(e.private_fee_pkr)} for this household</span></div>
      <div class="opt${o.delivery_mode === "shared" ? " shared" : ""}"><b>2 · Shared slot · ${esc(o.zone_name || "")}</b>
        <span>${rs(e.fee_now_pkr)}/household now (${households} household${households === 1 ? "" : "s"}) · ${rs(e.fee_at_3_pkr)} at 3</span></div>
    </div><span class="rule-label">${esc(state.boot ? state.boot.pricing_rule.label : "Sample pricing rule")}</span>`;
  }

  function orderCard(o, opts = {}) {
    const actions = opts.actions !== false;
    const fee = o.delivery_fee_pkr == null ? "-" : rs(o.delivery_fee_pkr) + (o.delivery_fee_final ? "" : " est.");
    const facts = [
      o.area ? `📍 ${esc(o.area)}${o.zone_name ? " → " + esc(o.zone_name) : " (outside zones)"}` : "📍 area?",
      o.slot_label ? `🕕 ${esc(o.slot_label)}` : "🕕 time?",
      o.payment_label ? `💳 ${esc(o.payment_label)}` : "💳 payment?",
      o.delivery_mode ? `🛵 ${esc(o.delivery_mode)} delivery` : "🛵 delivery choice?",
    ].map((f) => `<span class="chip">${f}</span>`).join("");
    const clar = o.clarifications.length ? `<div class="clar"><b>Ask the customer:</b><ul>${o.clarifications.map((c) => `<li>${esc(c.message)}</li>`).join("")}</ul></div>` : "";
    const notes = o.notes.length ? `<div class="notes"><ul>${o.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></div>` : "";
    const blockers = o.blockers.length && o.status === "pending_review" ? `<div class="blockers">⏳ ${o.blockers.map(esc).join(" · ")}</div>` : "";
    let credit = "";
    if (o.credit_status === "requested") {
      credit = `<div class="credit-box"><b>Udhaar requested.</b> Credit is only extended if you approve it explicitly. It is written to the khata once, on delivery.
        ${actions ? `<div class="actions"><button class="warn" data-action="credit" data-id="${o.order_id}" data-decision="approve">Approve udhaar</button>
        <button class="ghost" data-action="credit" data-id="${o.order_id}" data-decision="decline">Decline → cash on delivery</button></div>` : ""}</div>`;
    } else if (o.credit_status === "approved") {
      credit = `<div class="credit-box">✅ Udhaar approved - posted to the khata on delivery (${rs(o.total_pkr)}${o.delivery_fee_final ? "" : " est."}).</div>`;
    } else if (o.credit_status === "declined") {
      credit = `<div class="credit-box">Udhaar declined - cash on delivery.</div>`;
    }
    let buttons = "";
    if (actions) {
      const b = [];
      if (["needs_clarification", "pending_review"].includes(o.status)) {
        b.push(`<button class="secondary small" data-action="mode" data-id="${o.order_id}" data-mode="private" ${o.delivery_mode === "private" ? "disabled" : ""}>Set private</button>`);
        b.push(`<button class="secondary small" data-action="mode" data-id="${o.order_id}" data-mode="shared" ${o.delivery_mode === "shared" ? "disabled" : ""}>Set shared</button>`);
      }
      if (o.status === "pending_review") {
        b.push(`<button data-action="confirm" data-id="${o.order_id}" ${o.ready_to_confirm ? "" : "disabled"} title="${esc(o.blockers.join("; "))}">Confirm order</button>`);
      }
      if (o.zone_id && o.slot_start && ["pending_review", "confirmed"].includes(o.status) && !o.seeded) {
        b.push(`<button class="ghost small" data-action="seed" data-id="${o.order_id}" title="Demo: run two synthetic neighbor messages through intake for this zone and slot">+ Add 2 seeded neighbors (demo)</button>`);
      }
      if (["needs_clarification", "pending_review", "confirmed"].includes(o.status)) {
        b.push(`<button class="ghost small danger" data-action="cancel" data-id="${o.order_id}">Cancel</button>`);
      }
      buttons = b.length ? `<div class="actions">${b.join("")}</div>` : "";
    }
    return `<div class="card order-card" id="order-${o.order_id}">
      <div class="row spread"><span class="title">#${o.order_id} · ${esc(o.customer_name)}${o.seeded ? ' <span class="chip">seeded neighbor</span>' : ""}</span>${statusChip(o.status)}</div>
      ${linesTable(o)}
      <div class="totals"><span>Items <b>${rs(o.subtotal_pkr)}</b></span><span>Delivery <b>${fee}</b></span><span>Total <b>${o.total_pkr == null ? "-" : rs(o.total_pkr)}</b></span></div>
      <div class="facts">${facts}</div>
      ${optionsBlock(o)}${clar}${credit}${blockers}${notes}${buttons}
      ${o.run_id ? `<div class="notes">In run #${o.run_id}</div>` : ""}
    </div>`;
  }

  // ------------------------------------------------------------------ inbox
  function fillCustomers() {
    const sel = $("#customer-select");
    const custs = state.boot.customers.slice();
    if (!custs.some((c) => c.customer_id === state.customerId)) {
      custs.push({ customer_id: state.customerId, display_name: state.customerId.replace("demo:", "") + " (new)" });
    }
    const sig = custs.map((c) => c.customer_id + ":" + c.display_name).join("|") + "::" + state.customerId;
    if (state.sig["customers"] === sig) return;
    state.sig["customers"] = sig;
    sel.innerHTML = custs.map((c) => `<option value="${esc(c.customer_id)}" ${c.customer_id === state.customerId ? "selected" : ""}>${esc(c.display_name)}</option>`).join("");
  }

  async function renderInbox() {
    const [boot, thread] = await Promise.all([
      api("GET", "/api/bootstrap"),
      api("GET", "/api/inbox/" + encodeURIComponent(state.customerId)),
    ]);
    state.boot = boot;
    fillCustomers();
    const changed = paint("#thread", thread.messages, () => thread.messages.length
      ? thread.messages.map((m) => {
        if (m.type === "in") return `<div class="bubble in" dir="auto">${esc(m.text)}<time>${clock(m.at)} ✓✓</time></div>`;
        if (m.type === "out") return `<div class="bubble out" dir="auto">${esc(m.text)}<time>${clock(m.at)}</time></div>`;
        return `<div class="bubble pending">Reply drafted (${esc(KIND[m.kind] || m.kind)}) - waiting for the shopkeeper to approve it in the Shop queue</div>`;
      }).join("")
      : `<div class="day-note">Type an order below - e.g. the first example.</div>`);
    if (changed) { const t = $("#thread"); t.scrollTop = t.scrollHeight; }
    paint("#quick-replies", thread.quick_replies, () => thread.quick_replies.map((q) =>
      `<button type="button" data-action="quick" data-text="${esc(q.text)}">${esc(q.label)}</button>`).join(""));

    const lastIn = [...thread.messages].reverse().find((m) => m.type === "in");
    if (state.lastMsg && state.lastMsg.customer_id !== state.customerId) state.lastMsg = null;
    state.replayMsg = state.lastMsg || (lastIn ? {
      message_id: lastIn.message_id,
      customer_id: state.customerId,
      text: lastIn.text,
      source: "demo-inbox",
    } : null);
    $("#replay").disabled = !state.replayMsg;

    const r = state.lastResult && state.lastResult.customer_id === state.customerId ? state.lastResult : null;
    const pendingDrafts = r && r.draft_ids
      ? thread.messages.filter((m) => m.type === "pending" && r.draft_ids.includes(m.draft_id)).length
      : 0;
    const metaData = r ? { r, pendingDrafts, replayedText: r.duplicate && state.replayMsg ? state.replayMsg.text : null } : null;
    paint("#intake-meta", metaData, () => {
      if (!r) return "";
      const draftChip = r.draft_ids && r.draft_ids.length && !r.duplicate
        ? (pendingDrafts > 0
          ? `<span class="chip warn">${pendingDrafts} reply draft awaiting approval</span>`
          : `<span class="chip ok">Reply draft approved & sent</span>`)
        : "";
      return `<div class="meta-strip">
        ${r.duplicate ? '<span class="chip danger">Duplicate message ID - ignored</span>' : `<span class="chip ok">${esc(ACTION[r.action] || r.action)}</span>`}
        <span class="chip">message_id: <span class="mono">${esc(r.message_id)}</span></span>
        ${r.duplicate && metaData.replayedText ? `<span class="chip">replayed: “${esc(metaData.replayedText)}”</span>` : ""}
        <span class="chip">parser: ${esc(r.parser)}</span>
        ${draftChip}
      </div>`;
    });
    const orderId = (r && r.order_id) || thread.open_order_id;
    if (!orderId) {
      paint("#intake-result", "empty", () => `<div class="empty">Send a message to see the parsed order.</div>`);
      return;
    }
    const order = await api("GET", "/api/orders/" + orderId);
    paint("#intake-result", order, () => orderCard(order, { actions: true }) +
      `<p class="hint">Credit approval, confirmation and runs continue in the <a href="#shop">Shop queue</a>. Replies to the customer appear here only after approval.</p>`);
  }

  async function sendMessage(text, replay = false) {
    if (!text || state.busy) return;
    state.busy = true;
    try {
      const payload = replay && state.replayMsg ? state.replayMsg : {
        message_id: "demo-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 7),
        customer_id: state.customerId,
        text,
        source: "demo-inbox",
      };
      const res = await api("POST", "/api/intake", payload);
      if (!replay) { state.lastMsg = payload; state.replayMsg = payload; $("#replay").disabled = false; }
      state.lastResult = res;
      if (res.duplicate) toast("Duplicate message ID - ignored. No new order, no new draft, no charge.", "warn");
      else toast(ACTION[res.action] || res.action);
      await refresh();
    } catch (e) {
      toast(e.message, "error");
    } finally {
      state.busy = false;
    }
  }

  // ------------------------------------------------------------------ shop
  function renderPaymentClaims(claims) {
    const labels = {
      missing_reference: "Awaiting provider or reference",
      not_found: "No matching merchant record yet",
      matched: "Matched and applied",
      reference_used: "Reference already used",
      record_found: "Merchant record found",
    };
    paint("#payment-claims", claims, () => claims.map((claim) => {
      const read = claim.receipt_read;
      const readCanBeApplied = read && read.reference && (read.provider || claim.provider) &&
        (read.reference !== claim.reference || (read.provider && read.provider !== claim.provider));
      const options = claim.expected_orders.map((order) => {
        const exact = claim.merchant_amount_paisa === order.total_pkr * 100;
        return `<option value="${order.order_id}" ${exact ? "" : "disabled"}>
          Order #${order.order_id} · ${rs(order.total_pkr)}${exact ? "" : " (amount mismatch)"}</option>`;
      }).join("");
      const canApply = claim.status === "record_found" &&
        claim.expected_orders.some((order) => claim.merchant_amount_paisa === order.total_pkr * 100);
      return `<article class="card payment-claim">
        <div class="row spread"><b>${esc(claim.provider === "jazzcash" ? "JazzCash" :
          claim.provider === "easypaisa" ? "Easypaisa" : "Payment claim")}
          ${esc(claim.reference || "")}</b><span class="chip">${labels[claim.status]}</span></div>
        <p class="hint">${claim.screenshot_received ? "WhatsApp screenshot received" : "Reference only"}
          ${claim.source === "synthetic" ? " · Synthetic demo record" : ""}
          ${claim.merchant_amount_paisa == null ? "" : " · Merchant credit " + rs(claim.merchant_amount_paisa / 100)}
          ${claim.status === "matched" ? " · Order #" + claim.order_id : ""}</p>
        ${claim.status !== "matched" ? `<div class="actions">
          <label>Receipt image <input type="file" class="receipt-image" accept="image/jpeg,image/png"></label>
          <button data-action="read-receipt" data-message="${esc(claim.message_id)}">
            ${claim.screenshot_received ? "Read WhatsApp or selected image" : "Read selected image"}</button>
          </div>` : ""}
        ${read ? `<p class="hint">Screenshot reading · ${esc(read.provider || "Provider unclear")} ·
          ${esc(read.reference || "Reference unclear")} · ${read.amount_paisa == null ? "Amount unclear" : rs(read.amount_paisa / 100)}.
          The merchant record supplies payment evidence.</p>` : ""}
        ${claim.status !== "matched" && readCanBeApplied ? `<button data-action="accept-receipt"
          data-message="${esc(claim.message_id)}">Use detected reference</button>` : ""}
        ${claim.status === "record_found" && !canApply ?
          "<p>Amount differs, or there is no eligible order with a finalized total for this sender.</p>" : ""}
        ${canApply ? `<div class="actions"><label>Match to <select aria-label="Order to match">${options}</select></label>
          <button data-action="apply-payment" data-message="${esc(claim.message_id)}">Apply exact match</button></div>` : ""}
      </article>`;
    }).join("") || '<div class="empty">No payment claims to review.</div>');
  }

  async function renderShop() {
    const [d, payments] = await Promise.all([api("GET", "/api/shop"), api("GET", "/api/payments")]);
    renderPaymentClaims(payments.claims);
    const count = $("#draft-count");
    count.hidden = !d.drafts.length;
    count.textContent = d.drafts.length;

    const edits = {};
    $$("#drafts textarea").forEach((t) => { if (t.value !== t.dataset.orig) edits[t.dataset.id] = t.value; });
    paint("#drafts", d.drafts, () => d.drafts.length ? d.drafts.map((x) => `<div class="card draft">
        <div class="row spread"><b>To: ${esc(x.recipient_name)}</b><span class="chip ${x.recipient_kind === "group" ? "info" : "warn"}">${esc(KIND[x.kind] || x.kind)}</span></div>
        ${x.order_id ? `<small>Order #${x.order_id}</small>` : ""}
        <textarea class="draft-body" dir="auto" rows="${Math.min(10, x.body.split("\n").length + 1)}" data-id="${x.draft_id}" data-orig="${esc(x.body)}">${esc(x.body)}</textarea>
        <div class="actions">
          <button data-action="approve-draft" data-id="${x.draft_id}">${x.recipient_kind === "group" ? "Approve & copy for group" : "Approve & send"}</button>
          <button class="ghost" data-action="discard-draft" data-id="${x.draft_id}">Discard</button>
        </div></div>`).join("") : `<div class="empty">No messages waiting. Every customer reply lands here first.</div>`);
    $$("#drafts textarea").forEach((t) => { if (edits[t.dataset.id] != null) t.value = edits[t.dataset.id]; });

    const order = ["needs_clarification", "pending_review", "confirmed", "assigned", "delivered", "cancelled"];
    paint("#orders", d.orders, () => {
      if (!d.orders.length) return `<div class="empty">No orders yet - send one from the Inbox.</div>`;
      return order.map((st) => {
        const list = d.orders.filter((o) => o.status === st);
        if (!list.length) return "";
        const cards = list.map((o) => (["delivered", "cancelled"].includes(st)
          ? `<details class="collapsed card"><summary class="row spread"><span>#${o.order_id} · ${esc(o.customer_name)} · ${rs(o.total_pkr)}</span>${statusChip(o.status)}</summary>${orderCard(o, { actions: false })}</details>`
          : orderCard(o))).join("");
        return `<div class="status-group"><h3>${esc(STATUS[st][0])} (${list.length})</h3>${cards}</div>`;
      }).join("");
    });

    paint("#proposals", d.proposals, () => d.proposals.length ? d.proposals.map((p) => {
      const pr = p.pricing;
      const riders = state.boot.riders.map((r) => `<option value="${esc(r.rider_id)}">${esc(r.name)}</option>`).join("");
      const table = p.mode === "shared" ? `<table class="compare">
          <tr><td>Separate trips</td><td class="muted">${p.households} × ${rs(pr.private_fee_per_household_pkr)}</td><td>${rs(pr.separate_total_pkr)}</td></tr>
          <tr><td>Shared run cost</td><td class="muted">${rs(pr.rule.shared_run_base_pkr)} + ${rs(pr.rule.shared_per_stop_pkr)} × ${p.households}</td><td>${rs(pr.run_cost_pkr)}</td></tr>
          <tr><td>Shared fee per household</td><td class="muted">rounded up to Rs ${pr.rule.round_up_to_pkr} (${p.households} × ${rs(pr.fee_per_household_pkr)} = ${rs(pr.shared_total_pkr)} total)</td><td>${rs(pr.fee_per_household_pkr)}</td></tr>
          <tr class="save"><td>Total delivery savings</td><td class="muted">${rs(pr.separate_total_pkr)} − ${rs(pr.shared_total_pkr)}</td><td>${rs(pr.savings_pkr)}</td></tr></table>`
        : `<table class="compare"><tr><td>Private delivery</td><td></td><td>${rs(pr.fee_per_household_pkr)}</td></tr></table>`;
      return `<div class="card proposal">
        <div class="row spread"><b>${esc(p.zone_name)} · ${esc(p.slot_label)}</b><span class="chip ${p.mode === "shared" ? "ok" : ""}">${p.households} household${p.households === 1 ? "" : "s"} · ${esc(p.mode)}</span></div>
        <div class="stops-mini">${p.stops.map((s) => `<span class="chip">#${s.order_id} ${esc(s.customer_name)} · ${esc(s.area)}</span>`).join("")}</div>
        ${table}<span class="rule-label">${esc(pr.rule_label)}</span>
        <div class="actions"><select data-rider-for="${esc(p.proposal_id)}" aria-label="Rider">${riders}</select>
        <button data-action="approve-run" data-orders="${p.order_ids.join(",")}" data-proposal="${esc(p.proposal_id)}">Approve run & assign rider</button></div>
      </div>`;
    }).join("") : `<div class="empty">No confirmed orders waiting for a run.</div>`);

    paint("#runs", d.runs, () => d.runs.length ? d.runs.map((r) => {
      const pr = r.pricing;
      const pricingChip = r.mode === "shared"
        ? `<span class="chip ok">Shared ${rs(pr.shared_total_pkr)} total (${rs(pr.fee_per_household_pkr)}/household) vs ${rs(pr.separate_total_pkr)} separate · Saved ${rs(pr.savings_pkr)}</span>`
        : `<span class="chip">Private ${rs(pr.fee_per_household_pkr)}</span>`;
      const modeChip = r.manifest_mode === "s3"
        ? `<span class="chip ok">Amazon S3 (private · SSE-S3)</span>`
        : `<span class="chip">${esc(r.manifest_mode === "local" ? "local mode (demo)" : r.manifest_mode || "")}</span>`;
      return `<div class="card">
        <div class="row spread"><b>Run #${r.run_id} · ${esc(r.zone_name)} · ${esc(r.slot_label)}</b><span class="chip ${r.status === "completed" ? "done" : "run"}">${esc(r.status)}</span></div>
        <div class="row" style="margin-top:.35rem"><span class="chip">🛵 ${esc(r.rider_name)}</span><span class="chip">${r.households} stop${r.households === 1 ? "" : "s"}</span>
        ${pricingChip}</div>
        <div class="row" style="margin-top:.45rem"><span class="mono">${esc(r.manifest_ref || "")}</span>
        ${modeChip}
        ${r.manifest_ref ? `<button class="ghost small" data-action="open-manifest" data-ref="${esc(r.manifest_ref)}" data-mode="${esc(r.manifest_mode || "")}">Open manifest</button>` : ""}</div>
      </div>`;
    }).join("") : `<div class="empty">No runs approved yet.</div>`);

    paint("#events", d.events, () => d.events.map((e) => `<li><time>${clock(e.at)}</time>${esc(e.summary)}</li>`).join(""));
  }

  // ------------------------------------------------------------------ rider
  async function renderRider() {
    const sel = $("#rider-select");
    if (!sel.options.length) {
      sel.innerHTML = state.boot.riders.map((r) => `<option value="${esc(r.rider_id)}">${esc(r.name)}</option>`).join("");
      state.riderId = state.riderId || state.boot.riders[0].rider_id;
      sel.value = state.riderId;
    }
    const d = await api("GET", "/api/rider/" + encodeURIComponent(state.riderId));
    paint("#rider-runs", d.runs, () => d.runs.length ? d.runs.map((r) => `
      <div class="run-head"><div class="row spread"><b>Run #${r.run_id} · ${esc(r.slot_label)}</b><span class="chip ${r.status === "completed" ? "done" : "run"}">${esc(r.status)}</span></div>
        <small>${esc(r.zone_name)} · ${r.households} stop${r.households === 1 ? "" : "s"}</small></div>
      <div class="run-body">${r.stops.map((s) => `
        <div class="stop ${s.status}">
          <div class="stop-no">${s.status === "delivered" ? "✓" : s.stop_no}</div>
          <div>
            <div class="row spread"><b>${esc(s.customer_name)}</b><span class="muted">${esc(s.area)}${s.house ? " · House " + esc(s.house) : ""}</span></div>
            <ul>${s.items.map((i) => `<li>${esc(i.label)}</li>`).join("")}</ul>
            <span class="cash ${s.cash_to_collect_pkr ? "collect" : "none"}">${esc(s.payment_note)}</span>
            ${s.status === "delivered"
              ? `<span class="done">✓ Delivered ${clock(s.delivered_at)}</span><button class="link" data-action="deliver" data-id="${s.order_id}">Tap “delivered” again (duplicate test)</button>`
              : `<button class="big" data-action="deliver" data-id="${s.order_id}">Mark delivered</button>`}
          </div>
        </div>`).join("")}</div>`).join("")
      : `<div class="empty">No runs assigned to this rider yet. Approve a run in the Shop queue.</div>`);
  }

  // ------------------------------------------------------------------ khata
  let repayKey = uid();
  async function renderKhata() {
    const d = await api("GET", "/api/ledger");
    paint("#khata", d, () => d.customers.length ? `<div class="card"><div class="row spread"><b>Total outstanding</b><span class="bal">${rs(d.total_outstanding_pkr)}</span></div></div>` +
      d.customers.map((c) => `<div class="card">
        <div class="row spread"><div class="row"><b>${esc(c.customer_name)}</b><span class="chip">${c.entries.length} ${c.entries.length === 1 ? "ledger entry" : "ledger entries"}</span></div><span class="bal">${rs(c.balance_pkr)}</span></div>
        <table class="ledger"><thead><tr><th>When</th><th>Entry</th><th class="num">Amount</th><th class="num">Balance</th></tr></thead><tbody>
        ${c.entries.map((e) => `<tr><td>${clock(e.created_at)}</td><td>${esc(e.kind === "credit_sale" ? "Udhaar sale" : "Repayment")}<span class="sub">${esc(e.note)}</span></td>
          <td class="num">${e.amount_pkr > 0 ? "+" : "−"}${rs(Math.abs(e.amount_pkr))}</td><td class="num"><b>${rs(e.running_balance_pkr)}</b></td></tr>`).join("")}
        </tbody></table></div>`).join("")
      : `<div class="empty">No udhaar yet. Entries appear only when an approved-credit order is delivered.</div>`);
    const sel = $("#repay-customer");
    const owing = d.customers.filter((c) => c.balance_pkr > 0);
    const want = owing.map((c) => c.customer_id + ":" + c.balance_pkr).join(",");
    if (sel.dataset.ids !== want) {
      sel.dataset.ids = want;
      sel.innerHTML = owing.length ? owing.map((c) => `<option value="${esc(c.customer_id)}">${esc(c.customer_name)} - owes ${rs(c.balance_pkr)}</option>`).join("")
        : `<option value="">Nobody owes anything</option>`;
    }
  }

  // ------------------------------------------------------------------ refresh loop
  async function refresh() {
    try {
      if (state.tab === "inbox") await renderInbox();
      if (state.tab === "shop") await renderShop();
      if (state.tab === "rider") await renderRider();
      if (state.tab === "khata") await renderKhata();
      if (state.tab !== "shop") {
        const d = await api("GET", "/api/shop");
        const count = $("#draft-count");
        count.hidden = !d.drafts.length;
        count.textContent = d.drafts.length;
      }
    } catch (e) {
      console.error(e);
    }
  }

  async function act(fn, okMsg) {
    try {
      const res = await fn();
      if (okMsg) toast(typeof okMsg === "function" ? okMsg(res) : okMsg);
      state.sig = {};
      await refresh();
      return res;
    } catch (e) {
      toast(e.message, "error");
      return null;
    }
  }

  // ------------------------------------------------------------------ events
  document.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-action]");
    if (!btn) return;
    const id = btn.dataset.id;
    switch (btn.dataset.action) {
      case "quick": return sendMessage(btn.dataset.text);
      case "example": $("#msg").value = btn.dataset.text; $("#msg").focus(); return;
      case "credit": return act(() => api("POST", `/api/orders/${id}/credit`, { decision: btn.dataset.decision }),
        btn.dataset.decision === "approve" ? "Udhaar approved by shopkeeper" : "Udhaar declined - cash on delivery");
      case "mode": return act(() => api("POST", `/api/orders/${id}/delivery-mode`, { mode: btn.dataset.mode }), "Delivery mode updated");
      case "confirm": return act(() => api("POST", `/api/orders/${id}/confirm`), "Order confirmed - stock reserved, confirmation drafted");
      case "cancel":
        if (!confirm(`Cancel order #${id}?`)) return;
        return act(() => api("POST", `/api/orders/${id}/cancel`), "Order cancelled");
      case "seed": return act(() => api("POST", "/api/demo/seed-neighbors", { order_id: Number(id) }),
        (r) => r.added_order_ids.length ? `Added ${r.added_order_ids.length} seeded neighbors to the same zone and slot` : "Seeded neighbors already in this slot (no duplicates)");
      case "approve-draft": {
        const ta = $(`#drafts textarea[data-id="${id}"]`);
        const body = ta && ta.value !== ta.dataset.orig ? ta.value : undefined;
        const res = await act(() => api("POST", `/api/drafts/${id}/approve`, body !== undefined ? { body } : {}),
          (r) => r.draft.recipient_kind === "group" ? "Approved - copied for the mohalla WhatsApp group" : "Approved - sent to the demo inbox");
        if (res && res.draft.recipient_kind === "group" && navigator.clipboard) {
          navigator.clipboard.writeText(res.draft.body).catch(() => {});
        }
        return;
      }
      case "discard-draft": return act(() => api("POST", `/api/drafts/${id}/discard`), "Draft discarded");
      case "apply-payment": {
        const select = btn.closest(".payment-claim").querySelector("select");
        return act(() => api("POST", `/api/payments/claims/${encodeURIComponent(btn.dataset.message)}/apply`,
          { order_id: Number(select.value) }), "Payment reference applied to the order");
      }
      case "read-receipt": {
        const file = btn.closest(".payment-claim").querySelector(".receipt-image").files[0];
        const path = `/api/payments/claims/${encodeURIComponent(btn.dataset.message)}`;
        btn.disabled = true;
        try {
          return await act(async () => {
            let image = file;
            if (!image) {
              const response = await fetch(path + "/image");
              if (!response.ok) throw new Error((await response.json()).error);
              image = await response.blob();
            }
            const text = await window.readPaymentReceipt(image);
            return api("POST", path + "/read", {text});
          }, "Screenshot read. Review the suggested reference.");
        } finally {
          btn.disabled = false;
        }
      }
      case "accept-receipt": return act(() => api("POST",
        `/api/payments/claims/${encodeURIComponent(btn.dataset.message)}/accept-read`, {}),
        "Reference copied from the screenshot. Check the merchant record next.");
      case "approve-run": {
        const sel = document.querySelector(`select[data-rider-for="${CSS.escape(btn.dataset.proposal)}"]`);
        const orderIds = btn.dataset.orders.split(",").map(Number);
        return act(() => api("POST", "/api/runs", { order_ids: orderIds, rider_id: sel.value }),
          (r) => r.already_approved ? "Run was already approved - nothing duplicated" : `Run #${r.run.run_id} approved - manifest ${r.manifest_ref}`);
      }
      case "open-manifest": {
        try {
          const ref = btn.dataset.ref || "";
          const mode = btn.dataset.mode || (ref.startsWith("s3://") ? "s3" : "local");
          const m = await api("GET", "/api/manifests/open?ref=" + encodeURIComponent(ref));
          const isS3 = mode === "s3" || ref.startsWith("s3://");
          $("#modal-title").textContent = "Rider manifest · " + ref;
          const banner = $("#modal-banner");
          banner.className = "modal-banner " + (isS3 ? "s3" : "local");
          banner.hidden = false;
          banner.innerHTML = `<div><b>${isS3 ? "✓ Read back from Amazon S3 (server-side GetObject)" : "Local demo manifest readback (disk file)"}</b></div>
            <div class="mono">${esc(ref)}</div>
            <div class="hint">Run #${esc(m.run_id)} · ${esc(m.zone_name)} · ${esc(m.slot_label)} · ${esc(m.stops ? m.stops.length : m.households)} stops · ${rs(m.fee_per_household_pkr)}/household · Cash to collect: ${rs(m.cash_to_collect_total_pkr)} · No credit/udhaar data</div>`;
          $("#modal-body").textContent = JSON.stringify(m, null, 2);
          $("#modal").showModal();
        } catch (e) { toast(e.message, "error"); }
        return;
      }
      case "deliver": return act(() => api("POST", `/api/rider/stops/${id}/delivered`, { rider_id: state.riderId }),
        (r) => r.already_delivered ? "Already delivered - nothing changed, no duplicate charge" : "Delivered ✓");
      default: return undefined;
    }
  });

  $("#composer").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const text = $("#msg").value.trim();
    if (!text) return;
    $("#msg").value = "";
    sendMessage(text);
  });
  $("#merchant-payment-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const form = ev.currentTarget;
    const fields = Object.fromEntries(new FormData(form));
    if (await act(() => api("POST", "/api/payments/merchant-records", fields), "Merchant credit saved")) {
      form.reset();
    }
  });
  $("#sample-payment-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const form = ev.currentTarget;
    const fields = Object.fromEntries(new FormData(form));
    fields.order_id = Number(fields.order_id);
    if (await act(() => api("POST", "/api/payments/sample-claims", fields), "Synthetic receipt claim added")) {
      form.reset();
    }
  });
  $("#msg").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); $("#composer").requestSubmit(); }
  });
  $("#replay").addEventListener("click", () => state.replayMsg && sendMessage(state.replayMsg.text, true));
  $("#customer-select").addEventListener("change", (ev) => {
    state.customerId = ev.target.value;
    state.sig = {};
    refresh();
  });
  $("#new-customer").addEventListener("click", () => {
    state.customerId = "demo:guest-" + Math.random().toString(36).slice(2, 6);
    fillCustomers();
    state.sig = {};
    refresh();
  });
  $("#rider-select").addEventListener("change", (ev) => { state.riderId = ev.target.value; state.sig = {}; refresh(); });
  $("#repay-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const customer_id = $("#repay-customer").value;
    if (!customer_id) return toast("Nobody owes anything yet", "warn");
    const res = await act(() => api("POST", "/api/ledger/repayments", {
      customer_id, amount_pkr: Number($("#repay-amount").value), note: $("#repay-note").value, idempotency_key: repayKey,
    }), (r) => r.duplicate ? "Already recorded - not posted twice" : `Repayment recorded - balance ${rs(r.balance_pkr)}`);
    if (res) { repayKey = uid(); $("#repay-amount").value = ""; $("#repay-note").value = ""; }
  });
  $("#reset").addEventListener("click", async () => {
    if (!confirm("Reset all demo data back to the synthetic seed?")) return;
    await act(() => api("POST", "/api/demo/reset"), "Demo reset");
    state.lastMsg = null; state.replayMsg = null; state.lastResult = null; $("#replay").disabled = true;
    state.boot = await api("GET", "/api/bootstrap");
    state.customerId = "demo:judge";
    fillCustomers();
    state.sig = {};
    refresh();
  });
  $("#modal-close").addEventListener("click", () => $("#modal").close());

  // ------------------------------------------------------------------ boot
  async function boot() {
    state.boot = await api("GET", "/api/bootstrap");
    $("#inbox-shopname").textContent = state.boot.shop_name;
    $("#shopline").textContent = `${state.boot.shop_name} · ${state.boot.mohalla}`;
    $("#modes").textContent = `Parser: ${state.boot.modes.parser} · Manifests: ${state.boot.modes.manifest_publisher} mode · Outbound: ${state.boot.modes.outbound} mode · Intake contract v${state.boot.contracts.intake}`;
    $("#examples").innerHTML = EXAMPLES.map((t) => `<button type="button" class="example" data-action="example" data-text="${esc(t)}" dir="auto">${esc(t)}</button>`).join("");
    fillCustomers();
    setTab(location.hash.slice(1) || "inbox");
    setInterval(() => { if (!document.hidden) refresh(); }, 3000);
  }
  boot().catch((e) => toast("Could not load: " + e.message, "error"));
})();
