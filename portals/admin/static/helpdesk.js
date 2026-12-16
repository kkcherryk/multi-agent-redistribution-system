// Host portal: Help requests from NGOs and restaurants. The host finds another NGO, cancels the order or replies.
(function () {
  const $ = (id) => document.getElementById(id);
  const fmt = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const ROLE = { ngo: "NGO", restaurant: "Restaurant" };
  const DONE = { find_ngo: "Found another NGO", cancel: "Order cancelled", resolved: "Solved" };
  const CHANGEABLE = ["active", "assigned"];
  let ui, timer = null;

  function person(label, p) {
    const d = ui.el("div", { class: "meta" }, `${label}: ${p.name || "-"}`);
    if (p.phone) {
      d.append(" · ");
      d.append(ui.el("a", { href: "tel:" + p.phone.replace(/\s+/g, "") }, p.phone));
    }
    return d;
  }

  function card(t) {
    const c = ui.el("div", { class: "card" });
    const head = ui.el("div", { class: "row" });
    head.append(ui.el("strong", {}, t.issue_label),
                ui.el("span", { class: "pill" }, t.status === "open" ? "Open" : (DONE[t.resolution] || "Closed")));
    c.append(head);
    c.append(ui.el("div", {}, `${t.request_label}${t.delay_minutes ? ` (about ${t.delay_minutes} min)` : ""}`));
    if (t.details) c.append(ui.el("p", { style: "margin:6px 0" }, `"${t.details}"`));
    c.append(person(`Asked by (${ROLE[t.role] || t.role})`, t.raised_by));
    if (t.food) {
      const o = ui.el("div", { class: "meta" }, `Order: ${t.food} · `);
      o.append(ui.statusChip(t.listing_status));
      c.append(o);
      if (t.restaurant) c.append(person("Restaurant", t.restaurant));
      if (t.ngo) c.append(person(`NGO (${t.ngo.pickup_status.replace("_", " ")})`, t.ngo));
    } else {
      c.append(ui.el("div", { class: "meta" }, "Not about a specific order"));
    }
    c.append(ui.el("div", { class: "meta" }, fmt(t.created_at)));

    if (t.status !== "open") {
      if (t.host_note) c.append(ui.el("div", { class: "meta" }, `Your reply: ${t.host_note}`));
      return c;
    }
    const noteId = "hd-note-" + t.id;
    const note = ui.el("textarea", { id: noteId, rows: "2", maxlength: "500", placeholder: "Reply to them (optional)" });
    c.append(ui.el("label", { for: noteId }, "Reply"), note);
    const row = ui.el("div", { class: "row", style: "margin-top:8px" });
    const msg = ui.el("div", { class: "msg" });
    const canChange = t.food && CHANGEABLE.includes(t.listing_status) &&
      !(t.ngo && t.ngo.pickup_status === "collected");
    const actions = [];
    if (canChange) actions.push(["find_ngo", "Find another NGO", "primary"], ["cancel", "Cancel order", "danger"]);
    actions.push(["resolved", "Mark solved", ""]);
    for (const [action, label, cls] of actions) {
      const b = ui.el("button", { type: "button", class: cls }, label);
      b.style.width = "auto"; b.style.marginTop = "0";
      b.addEventListener("click", async () => {
        if (action === "cancel" && !confirm("Cancel this order? The restaurant and NGO will be told.")) return;
        if (action === "find_ngo" && t.ngo && !confirm(`Take this pickup away from ${t.ngo.name} and offer it to other NGOs?`)) return;
        row.querySelectorAll("button").forEach((x) => { x.disabled = true; });
        try {
          await ui.api(`/help/${t.id}/resolve`, { method: "POST", body: JSON.stringify({ action, note: note.value.trim() || null }) });
          $("help-msg").textContent = { find_ngo: "Nearby NGOs were alerted and the Backup agent is looking for a collector.",
                                        cancel: "Order cancelled. The restaurant was told it can post again.",
                                        resolved: "Marked solved. They were told." }[action];
          $("help-msg").className = "msg ok";
          await load();
        } catch (e) {
          msg.textContent = e.message; msg.className = "msg err";
          row.querySelectorAll("button").forEach((x) => { x.disabled = false; });
        }
      });
      row.append(b);
    }
    c.append(row, msg);
    return c;
  }

  function setCount(n) {
    const el = $("help-count");
    if (el) el.textContent = n ? `(${n})` : "";
  }

  async function load() {
    const status = $("help-filter").value;
    const d = await ui.api("/help" + (status ? "?status=" + status : ""));
    setCount(d.open);
    const list = $("help-list");
    list.replaceChildren();
    if (!d.tickets.length) list.append(ui.el("p", { class: "note" }, status === "open" ? "No open help requests." : "No help requests yet."));
    d.tickets.forEach((t) => list.append(card(t)));
  }

  window.FRSHelpDesk = {
    async show(helpers) {
      ui = helpers;
      if (!$("help-filter").dataset.wired) {
        $("help-filter").dataset.wired = "1";
        $("help-filter").addEventListener("change", () => load().catch(() => {}));
      }
      $("help-msg").textContent = "";
      await load().catch((e) => { $("help-list").replaceChildren(ui.el("p", { class: "msg err" }, e.message)); });
      clearInterval(timer);
      timer = setInterval(() => {
        if ($("tab-help").classList.contains("hidden")) return;
        if (document.activeElement && document.activeElement.tagName === "TEXTAREA") return;  // don't wipe a reply being typed
        load().catch(() => {});
      }, 30000);
    },
    async count(helpers) {
      ui = helpers;
      try { setCount((await ui.api("/help?status=open")).open); } catch { /* host only */ }
    },
  };
})();
