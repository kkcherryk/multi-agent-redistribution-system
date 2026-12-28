// Shared UI logic for the portal frontends. Each portal page sets window.PORTAL before loading this file.
(function () {
  const cfg = window.PORTAL;
  const $ = (id) => document.getElementById(id);
  const STATUS_LABEL = { active: "Waiting for NGO", assigned: "NGO assigned", collected: "Collected", delivered: "Delivered", stored: "Stored at NGO", rejected: "Rejected at pickup", disposed: "Disposed", cancelled: "Cancelled", expired: "Expired", applicant: "Not submitted", under_review: "Under review", on_hold: "On hold", verified: "Verified", declined: "Declined" };

  async function api(path, opts = {}) {
    const isForm = opts.body instanceof FormData;  // let the browser set the multipart boundary
    const res = await fetch("/api" + path, {
      credentials: "same-origin",
      headers: isForm ? {} : { "Content-Type": "application/json" },
      ...opts,
    });
    if (res.status === 204) return null;
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      let detail = body.detail;
      if (Array.isArray(detail)) detail = detail.map((d) => (d.loc || []).slice(-1)[0] + ": " + d.msg).join("; ");
      throw Object.assign(new Error(detail || "Request failed (" + res.status + ")"), { status: res.status });
    }
    return body;
  }

  function el(tag, attrs = {}, text) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // The two photos of a delivery, small, each opening in full size.
  function proofPhotos(listingId, ids) {
    const row = el("div", { class: "proof-photos" });
    ids.forEach((id, i) => {
      const url = `/api/listings/${listingId}/delivery-photos/${id}`;
      const a = el("a", { href: url, target: "_blank", rel: "noopener", "aria-label": `Delivery photo ${i + 1}` });
      a.append(el("img", { src: url, alt: `Delivery photo ${i + 1}`, loading: "lazy" }));
      row.append(a);
    });
    return row;
  }

  function statusChip(status) {
    return el("span", { class: "status " + status }, STATUS_LABEL[status] || status);
  }

  // Module 5 status marks. Verified marks carry a tick; colours come from the core service.
  function badge(b) {
    if (!b) return el("span");
    const tick = ["Verified", "Verified NGO"].includes(b.label) ? "✓ " : (b.label === "Available" ? "● " : (b.label === "Unavailable" ? "● " : ""));
    return el("span", { class: "badge " + b.color, title: b.label }, tick + b.label);
  }

  function badgeRow(badges) {
    const wrap = el("span", { class: "badges" });
    for (const key of ["verification", "availability"]) if (badges && badges[key]) wrap.append(badge(badges[key]));
    return wrap;
  }

  function showMsg(id, text, ok) {
    const m = $(id);
    m.textContent = text;
    m.className = "msg " + (ok ? "ok" : "err");
  }



  // ---- Phase 10: notification bell (polls every 30 s while signed in)
  let bellTimer = null;
  let showUnreadOnEntry = false;
  function setInboxOpen(open) {
    showUnreadOnEntry = false;
    $("inbox").classList.toggle("hidden", !open);
    $("bell").setAttribute("aria-expanded", String(open));
  }
  function ago(iso) {
    const s = Math.max(0, (Date.now() - new Date(iso)) / 1000);
    if (s < 60) return "just now";
    if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    return new Date(iso).toLocaleDateString();
  }
  function ensureBell() {
    if ($("bell")) return;
    const wrap = el("div", { class: "bell-wrap" });
    const btn = el("button", { id: "bell", type: "button", "aria-label": "Notifications", "aria-expanded": "false" }, "");
    btn.insertAdjacentHTML("afterbegin", '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 1.8h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/></svg>');
    const box = el("div", { id: "inbox", class: "hidden", role: "dialog", "aria-label": "Notifications" });
    wrap.append(btn, box);
    (document.querySelector("header .acct") || $("logout")).before(wrap);
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const opening = box.classList.contains("hidden");
      setInboxOpen(opening);
      if (opening) await loadInbox();
    });
    document.addEventListener("click", (e) => {
      if (!wrap.contains(e.target) && !box.classList.contains("hidden")) setInboxOpen(false);
    });
  }
  function renderBell(data) {
    const btn = $("bell");
    btn.querySelector(".count")?.remove();
    if (data.unread) btn.append(el("span", { class: "count" }, data.unread > 99 ? "99+" : String(data.unread)));
    btn.setAttribute("aria-label", `Notifications (${data.unread} unread)`);
    const box = $("inbox");
    if (showUnreadOnEntry) setInboxOpen(data.unread > 0);
    box.replaceChildren();
    const head = el("div", { class: "inbox-head" });
    const all = el("button", { type: "button", class: "small" }, "Mark all read");
    all.disabled = !data.unread;
    all.addEventListener("click", async (e) => {
      e.stopPropagation();
      renderBell(await api("/notifications/read", { method: "POST", body: JSON.stringify({ ids: null }) }));
    });
    head.append(el("strong", {}, "Notifications"), all);
    box.append(head);
    if (!data.items.length) box.append(el("p", { class: "note" }, "Nothing yet. You will see updates about your food, pickups and account here."));
    for (const n of data.items) {
      const row = el("div", { class: "notice" + (n.read ? "" : " unread") });
      row.append(el("strong", {}, n.title));
      if (n.body) row.append(el("div", {}, n.body));
      row.append(el("div", { class: "when" }, ago(n.created_at)));
      box.append(row);
    }
  }
  async function loadInbox() {
    try { renderBell(await api("/notifications")); } catch { /* signed out or core down: keep the last view */ }
  }
  function startBell() {
    ensureBell();
    if (bellTimer === null) showUnreadOnEntry = window.matchMedia("(max-width: 900px)").matches;
    $("bell").parentElement.classList.remove("hidden");
    loadInbox();
    clearInterval(bellTimer);
    bellTimer = setInterval(loadInbox, 30000);
  }
  function stopBell() {
    clearInterval(bellTimer);
    bellTimer = null;
    if ($("bell")) setInboxOpen(false);
    if ($("bell")) $("bell").parentElement.classList.add("hidden");
  }

  function renderProfile(acc) {
    $("auth").classList.add("hidden");
    $("dashboard").classList.remove("hidden");
    $("logout").classList.remove("hidden");
    $("welcome").textContent = "Welcome, " + acc.display_name;
    const dl = $("profile");
    dl.replaceChildren();
    const rows = [["Role", acc.role], ["Email", acc.email], ["Phone", acc.phone || "-"], ["Application", "status"],
                  ["Member since", new Date(acc.created_at).toLocaleString()]];
    if (acc.badges && Object.keys(acc.badges).length) rows.splice(4, 0, ["Status marks", "badges"]);
    for (const [k, v] of rows) {
      dl.append(el("dt", {}, k));
      const dd = el("dd");
      if (v === "status") dd.append(statusChip(acc.status));
      else if (v === "badges") dd.append(badgeRow(acc.badges));
      else dd.textContent = v;
      dl.append(dd);
    }
    startBell();
    if (window.FRSApp) window.FRSApp.signedIn(ui);
    if (cfg.onSignedIn) cfg.onSignedIn(acc, ui);
  }

  function trustPanel(t) {
    const box = el("div", { class: "trust-summary" });
    box.append(el("strong", {}, `Trust ${t.score}/100 \u00b7 ${t.level}`),
      el("div", { class: "meta" }, `Success streak ${t.streak} \u00b7 Next success +${t.next_reward}`));
    if (t.pending) box.append(el("div", { class: "meta" }, `Awaiting review: ${t.pending}`));
    if (t.history.length) {
      const details = el("details", {});
      details.append(el("summary", {}, "Trust history"));
      for (const h of t.history) {
        const change = h.delta > 0 ? "+" + h.delta : String(h.delta);
        details.append(el("p", {}, `${h.previous} \u2192 ${h.score} (${change}) \u00b7 ${h.reason}`),
          el("div", { class: "meta" }, `${new Date(h.created_at).toLocaleString()} \u00b7 ${h.source} \u00b7 Streak ${h.streak} \u00b7 ${h.listing_id.slice(0, 8)}`));
      }
      box.append(details);
    }
    return box;
  }

  const ui = { api, el, proofPhotos, trustPanel, statusChip, badge, badgeRow, showMsg, refreshInbox: loadInbox,
               refreshMe: async () => renderProfile(await api("/me")),
               signedIn: (acc) => renderProfile(acc) };
  window.FRS = ui;

  function renderSignedOut() {
    $("auth").classList.remove("hidden");
    $("dashboard").classList.add("hidden");
    $("logout").classList.add("hidden");
    stopBell();
  }

  async function init() {
    document.title = cfg.title;
    api("/portal").then((info) => { document.querySelectorAll("#home,.brand-link").forEach((a) => { a.href = info.landing_url; }); }).catch(() => {});
    // sign-in, registration, Google, SMS codes and password resets live in signin.js

    $("logout").addEventListener("click", async () => {
      if (window.FRSApp) await window.FRSApp.signOut();
      await api("/logout", { method: "POST" }).catch(() => {});
      renderSignedOut();
    });

    // The free server sleeps when unused and can take a minute to answer, so never leave the page empty:
    // with no saved session the form shows at once, otherwise after a short wait.
    if (window.FRS_DEPLOY && !window.FRS_DEPLOY.hasSession()) return renderSignedOut();
    const signedInHere = () => !$("dashboard").classList.contains("hidden");  // through the form, while we waited
    const late = setTimeout(renderSignedOut, 1500);
    try {
      const me = await api("/me");
      clearTimeout(late);
      if (!signedInHere()) renderProfile(me);
    } catch {
      clearTimeout(late);
      if (!signedInHere()) renderSignedOut();
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
