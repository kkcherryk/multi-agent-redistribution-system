// Help button (top right) for the restaurant and NGO portals: report a problem with an order to the support team.
// NGO: running late / can't come (pickup goes to another NGO) / help from the team.
// Restaurant: help from the team / ask to cancel the order. The host answers in the Help tab.
(function () {
  const $ = (id) => document.getElementById(id);
  const CSS = `
#help-btn{display:inline-flex;align-items:center;gap:6px;height:40px;padding:0 14px;font-weight:600}
#help-btn svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.frs-help{position:fixed;inset:0;z-index:9000;display:flex;align-items:flex-start;justify-content:center;background:rgba(18,32,26,.35);overflow:auto;padding:5vh 12px}
.frs-help .sheet{background:#fff;color:#1d2420;border-radius:16px;width:min(520px,100%);padding:20px 22px;box-shadow:0 12px 40px rgba(0,0,0,.18)}
.frs-help .head{display:flex;justify-content:space-between;align-items:center;gap:8px}
.frs-help h2{margin:0;font-size:1.25rem}
.frs-help .x{width:auto;margin:0;padding:4px 10px}
.frs-help label.q{display:block;font-weight:600;margin:16px 0 6px}
.frs-help .chips{display:flex;flex-wrap:wrap;gap:8px}
.frs-help .chips label{margin:0;display:inline-flex;align-items:center;gap:6px;border:1px solid #cfd8d2;border-radius:999px;padding:6px 12px;cursor:pointer;font-size:.92rem;background:#fff}
.frs-help .chips input{margin:0;width:auto}
.frs-help .chips label:has(input:checked){border-color:#1a7f37;background:#e3f4e8;color:#0f5a27}
.frs-help .opts label{margin:6px 0 0;display:flex;gap:8px;align-items:flex-start;padding:8px 10px;border:1px solid #dfe3dc;border-radius:10px;cursor:pointer}
.frs-help .opts label:has(input:checked){border-color:#1a7f37;background:#f2faf4}
.frs-help .opts input{width:auto;margin-top:3px}
.frs-help .opts small{display:block;color:#5d675f}
.frs-help .send{margin-top:16px;width:100%}
.frs-help .past{margin-top:18px;border-top:1px solid #dfe3dc;padding-top:10px}
.frs-help .past .t{padding:8px 0;border-bottom:1px solid #eef1ec;font-size:.9rem}
.frs-help .past .t:last-child{border-bottom:0}
.frs-help .tag{display:inline-block;font-size:.75rem;font-weight:700;border-radius:999px;padding:2px 8px;margin-left:6px}
body:not(.app) #help-btn{display:none}
@media (max-width:480px){#help-btn{width:40px;padding:0;justify-content:center;border-radius:50%}#help-btn .help-word{display:none}}
.frs-help .tag.open{background:#fff4d6;color:#7a5200}.frs-help .tag.resolved{background:#e3f4e8;color:#0f5a27}`;
  const HELP_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M9.6 9.3a2.5 2.5 0 1 1 3.3 2.4c-.6.3-.9.7-.9 1.4M12 16.6h.01"/></svg>';
  const RESOLUTION = { find_ngo: "Team is finding another NGO", cancel: "Order cancelled by the team", resolved: "Solved" };
  const fmt = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  let uid = 0;

  function h(tag, attrs, text) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) n.setAttribute(k, v);
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function radios(name, items, cls) {
    const box = h("div", { class: cls, role: "radiogroup" });
    for (const it of items) {
      const l = h("label");
      const r = h("input", { type: "radio", name, value: it.value });
      l.append(r);
      if (it.hint) { const s = h("span", {}, it.label); s.append(h("small", {}, it.hint)); l.append(s); }
      else l.append(document.createTextNode(it.label));
      box.append(l);
    }
    return box;
  }
  const picked = (box) => { const r = box.querySelector("input:checked"); return r ? r.value : null; };
  const pick = (box, v) => { const r = box.querySelector(`input[value="${v}"]`); if (r) r.checked = true; };

  async function open() {
    const ui = window.FRS;
    const role = document.body.dataset.portal;
    document.querySelector(".frs-help")?.remove();
    const wrap = h("div", { class: "frs-help", role: "dialog", "aria-modal": "true", "aria-labelledby": "frs-help-t" });
    const sheet = h("div", { class: "sheet" });
    const head = h("div", { class: "head" });
    const x = h("button", { type: "button", class: "x", "aria-label": "Close" }, "✕");
    head.append(h("h2", { id: "frs-help-t" }, "Need help?"), x);
    const body = h("div");
    body.append(h("p", { class: "note" }, "Loading…"));
    sheet.append(head, body);
    wrap.append(sheet);
    document.body.append(wrap);
    const before = document.activeElement;
    const close = () => { wrap.remove(); document.removeEventListener("keydown", onKey); if (before && before.focus) before.focus(); };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", onKey);
    x.addEventListener("click", close);
    wrap.addEventListener("click", (e) => { if (e.target === wrap) close(); });
    x.focus();

    let data;
    try { data = await ui.api("/help"); } catch (e) { body.replaceChildren(h("p", { class: "msg err" }, e.message)); return; }
    body.replaceChildren();
    body.append(h("p", { class: "note" }, role === "ngo"
      ? "Tell the support team what happened. If you can't make it, we'll find another NGO for the food."
      : "Tell the support team what happened with your pickup. We'll sort it out with the NGO."));

    // which order
    const orderId = "hp-" + (++uid);
    const order = h("select", { id: orderId });
    for (const o of data.orders) {
      const who = o.other_party ? ` - ${o.other_party}` : (role === "restaurant" ? " - waiting for NGO" : "");
      order.append(h("option", { value: o.listing_id }, o.food + who));
    }
    order.append(h("option", { value: "" }, "Not about an order"));
    body.append(h("label", { class: "q", for: orderId }, "Which order?"), order);

    // what happened
    const issues = radios("hp-issue", data.issues.map((i) => ({ value: i.code, label: i.label })), "chips");
    body.append(h("label", { class: "q" }, "What happened?"), issues);

    // what do you need
    const HINT = { late: "The restaurant is told your new arrival time. You keep the pickup.",
                   cant_come: "You give the pickup back. Nearby NGOs are alerted right away.",
                   need_help: "The support team looks into it and replies under the bell.",
                   cancel: "The support team cancels the order and tells the NGO." };
    const needs = radios("hp-need", data.requests.map((r) => ({ value: r.code, label: r.label, hint: HINT[r.code] })), "opts");
    const delayId = "hp-" + (++uid);
    const delay = h("select", { id: delayId });
    for (const m of data.delays) delay.append(h("option", { value: String(m) }, `About ${m} minutes late`));
    delay.value = "30";
    const delayRow = h("div", { class: "hidden" });
    delayRow.append(h("label", { class: "q", for: delayId }, "How late?"), delay);
    body.append(h("label", { class: "q" }, "What do you need?"), needs, delayRow);

    const detId = "hp-" + (++uid);
    const details = h("textarea", { id: detId, rows: "2", maxlength: "500", placeholder: "Add details (needed for Other)" });
    const detLabel = h("label", { class: "q", for: detId }, "Details (optional)");
    body.append(detLabel, details);

    const send = h("button", { type: "button", class: "primary send" }, "Send to support team");
    const msg = h("div", { class: "msg", role: "status" });
    body.append(send, msg);

    const sync = () => {
      const noOrder = !order.value;
      needs.querySelectorAll("input").forEach((r) => {
        const needsOrder = r.value !== "need_help";
        r.disabled = noOrder && needsOrder;
        if (r.disabled && r.checked) pick(needs, "need_help");
      });
      delayRow.classList.toggle("hidden", picked(needs) !== "late");
      const other = picked(issues) === "other";
      detLabel.textContent = other ? "Tell us what happened" : "Details (optional)";
      send.textContent = picked(needs) === "cant_come" ? "Give back pickup and get help" : "Send to support team";
    };
    issues.addEventListener("change", () => {
      const it = data.issues.find((i) => i.code === picked(issues));
      if (it) pick(needs, it.suggest);
      sync();
    });
    needs.addEventListener("change", sync);
    order.addEventListener("change", sync);
    pick(needs, "need_help");
    sync();

    send.addEventListener("click", async () => {
      msg.className = "msg"; msg.textContent = "";
      const issue = picked(issues), request = picked(needs);
      if (!issue) { msg.textContent = "Choose what happened."; msg.className = "msg err"; return; }
      if (issue === "other" && details.value.trim().length < 5) {
        msg.textContent = "Tell us what happened (a few words) when you choose Other."; msg.className = "msg err"; details.focus(); return;
      }
      if (request === "cant_come" && !confirm("Give this pickup back so another NGO can collect it?")) return;
      send.disabled = true;
      try {
        await ui.api("/help", { method: "POST", body: JSON.stringify({
          listing_id: order.value || null, issue, request, details: details.value.trim() || null,
          delay_minutes: request === "late" ? Number(delay.value) : null }) });
        const done = { late: "Sent. The restaurant knows you're running late.",
                       cant_come: "Pickup given back. Nearby NGOs are being alerted, and the support team was told.",
                       need_help: "Sent. The support team will reply under the bell.",
                       cancel: "Sent. The support team will cancel the order and let you know." }[request];
        body.replaceChildren(h("div", { class: "callout ok" }, done));
        const ok = h("button", { type: "button", class: "primary send" }, "Done");
        ok.addEventListener("click", close);
        body.append(ok);
        ok.focus();
        if (window.FRSFeedReload) window.FRSFeedReload().catch(() => {});
        if (ui.refreshInbox) ui.refreshInbox();
      } catch (e) { msg.textContent = e.message; msg.className = "msg err"; send.disabled = false; }
    });

    // recent requests
    if (data.tickets.length) {
      const past = h("div", { class: "past" });
      past.append(h("strong", {}, "Your recent requests"));
      for (const t of data.tickets.slice(0, 5)) {
        const row = h("div", { class: "t" });
        const top = h("div");
        top.append(h("b", {}, t.issue_label), h("span", { class: "tag " + t.status }, t.status === "open" ? "Open" : "Answered"));
        row.append(top, h("div", { class: "meta" }, `${t.food || "General"} · ${t.request_label} · ${fmt(t.created_at)}`));
        if (t.status !== "open") {
          row.append(h("div", {}, (RESOLUTION[t.resolution] || "Answered") + (t.host_note ? ` - "${t.host_note}"` : "")));
        }
        past.append(row);
      }
      body.append(past);
    }
  }

  function ensureButton() {
    if ($("help-btn") || !document.body.classList.contains("app")) return;
    const right = document.querySelector("header > div:last-child");
    if (!right) return;
    if (!$("frs-help-css")) {
      const st = h("style", { id: "frs-help-css" }); st.textContent = CSS; document.head.append(st);
    }
    const b = h("button", { id: "help-btn", type: "button", "aria-haspopup": "dialog" });
    b.innerHTML = HELP_ICON;
    b.append(h("span", { class: "help-word" }, "Help"));
    b.setAttribute("aria-label", "Help");
    b.addEventListener("click", open);
    right.prepend(b);
  }

  function start() {
    new MutationObserver(ensureButton).observe(document.body, { attributes: true, attributeFilter: ["class"] });
    ensureButton();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
  window.FRSHelp = { open };
})();
