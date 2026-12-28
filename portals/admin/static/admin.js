// Host / Admin console: verification queue with evidence viewer, NGO agent directory, accounts, activity.
(function () {
  let ui;
  const $ = (id) => document.getElementById(id);
  const FIELD_LABELS = {
    restaurant_name: "Restaurant", applicant_name: "Applicant", licence_number: "Licence no.",
    ngo_name: "NGO", ngo_registration_id: "NGO registration ID", representative_name: "Representative",
    address: "Address", latitude: "Location", longitude: "Longitude", additional_info: "Additional info",
  };

  function td(content) {
    const cell = ui.el("td");
    if (content instanceof Node) cell.append(content); else cell.textContent = content ?? "-";
    return cell;
  }

  function mapLink(p) {
    if (!p) return "-";
    const url = `https://www.openstreetmap.org/?mlat=${encodeURIComponent(p.latitude)}&mlon=${encodeURIComponent(p.longitude)}#map=17/${p.latitude}/${p.longitude}`;
    return ui.el("a", { href: url, target: "_blank", rel: "noopener" }, `${p.latitude.toFixed(4)}, ${p.longitude.toFixed(4)}`);
  }

  function applicationCard(item) {
    const acc = item.account;
    const card = ui.el("div", { class: "card" });
    const head = ui.el("div", { class: "row" });
    head.append(ui.el("strong", {}, acc.display_name), ui.el("span", { class: "note" }, acc.role.toUpperCase()),
                ui.statusChip(acc.status), ui.badgeRow(acc.badges));
    card.append(head, ui.el("p", { class: "note" }, `${acc.email} · ${acc.phone || "no phone"}`));

    if (item.profile) {
      const dl = ui.el("dl");
      for (const [k, v] of Object.entries(item.profile)) {
        if (!(k in FIELD_LABELS) || v === null || v === "") continue;
        dl.append(ui.el("dt", {}, FIELD_LABELS[k]));
        const dd = ui.el("dd");
        if (k === "latitude") { dd.append(mapLink(item.profile)); dl.append(dd); continue; }
        if (k === "longitude") { dl.lastChild.remove(); continue; }
        dd.textContent = v;
        dl.append(dd);
      }
      card.append(dl);
    } else {
      card.append(ui.el("p", { class: "note" }, "No profile details yet."));
    }

    const thumbs = ui.el("div", { class: "thumbs" });
    for (const d of item.documents) {
      const label = (item.requirements[d.kind] || {}).label || d.kind;
      const a = ui.el("a", { href: "/api/documents/" + d.id, target: "_blank", rel: "noopener", title: d.filename });
      if (d.content_type.startsWith("image/")) a.append(ui.el("img", { src: "/api/documents/" + d.id, alt: label }));
      a.append(ui.el("div", {}, label + (d.content_type === "application/pdf" ? " (PDF)" : "")));
      if (d.kind !== "representative_id") { thumbs.append(a); continue; }
      // ID expiry: what the AI read, and a way to set or correct it after looking at the picture
      const box = ui.el("div", { class: "id-exp" });
      const day = (s) => new Date(s + "T00:00:00").toLocaleDateString("en-GB");
      const expired = d.expires_on && new Date(d.expires_on + "T23:59:59") < new Date();
      box.append(a, ui.el("div", { class: "note" + (expired || d.expiry_status === "unreadable" ? " id-exp-bad" : "") }, {
        found: d.expires_on && `Valid until ${day(d.expires_on)} (read by AI)${expired ? " - EXPIRED" : ""}`,
        host: d.expires_on && `Valid until ${day(d.expires_on)}${expired ? " - EXPIRED" : ""}`,
        none: "No expiry date", unreadable: "AI could not read the expiry date - please set it",
      }[d.expiry_status] || "Expiry date not checked"));
      const date = ui.el("input", { type: "date", value: d.expires_on || "", "aria-label": "Expiry date" });
      const saveBtn = ui.el("button", { type: "button", class: "small" }, "Save date");
      const noneBtn = ui.el("button", { type: "button", class: "small" }, "No expiry");
      const m = ui.el("div", { class: "msg" });
      const put = async (body) => {
        try { await ui.api(`/documents/${d.id}/expiry`, { method: "PUT", body: JSON.stringify(body) }); loadQueue().catch(() => {}); }
        catch (e) { m.textContent = e.message; m.className = "msg err"; }
      };
      saveBtn.addEventListener("click", () => date.value ? put({ expires_on: date.value }) : (m.textContent = "Pick a date first.", m.className = "msg err"));
      noneBtn.addEventListener("click", () => put({ no_expiry: true }));
      const r = ui.el("div", { class: "row id-exp-row" });
      r.append(date, saveBtn, noneBtn);
      box.append(r, m);
      thumbs.append(box);
    }
    card.append(thumbs);
    if (item.missing.length) card.append(ui.el("div", { class: "callout err" }, "Missing: " + item.missing.join(", ")));

    if (item.reviews.length) {
      const hist = ui.el("details");
      hist.append(ui.el("summary", {}, `Review history (${item.reviews.length})`));
      for (const r of item.reviews) {
        hist.append(ui.el("div", { class: "note" },
          `${new Date(r.created_at).toLocaleString()} - ${r.decision}: ${r.from_status} → ${r.to_status}${r.note ? " - " + r.note : ""}`));
      }
      card.append(hist);
    }

    if (acc.status !== "applicant") {
      const note = ui.el("textarea", { rows: "2", maxlength: "2000", placeholder: "Message to the applicant (required to hold or decline)" });
      const row = ui.el("div", { class: "row", style: "margin-top:8px" });
      const msg = ui.el("div", { class: "msg" });
      for (const [decision, label] of [["verify", "Verify"], ["hold", "Put on hold / ask for info"], ["decline", "Decline"]]) {
        const target = { verify: "verified", hold: "on_hold", decline: "declined" }[decision];
        if (target === acc.status) continue;
        const b = ui.el("button", { type: "button", class: decision === "decline" ? "danger" : "" }, label);
        b.addEventListener("click", async () => {
          try {
            await ui.api(`/accounts/${acc.id}/review`, { method: "POST", body: JSON.stringify({ decision, note: note.value || null }) });
            await loadAll();
          } catch (e) { msg.textContent = e.message; msg.className = "msg err"; }
        });
        row.append(b);
      }
      card.append(note, row, msg);
    }
    return card;
  }

  // A document somebody wants to change: current file and new file side by side
  function editCard(e) {
    const card = ui.el("div", { class: "card doc-edit" });
    const head = ui.el("div", { class: "row" });
    head.append(ui.el("strong", {}, e.account.display_name), ui.el("span", { class: "note" }, e.account.role.toUpperCase()),
                ui.el("span", { class: "note" }, `${e.label} - asked ${new Date(e.created_at).toLocaleString()}`));
    const pair = ui.el("div", { class: "thumbs" });
    for (const [title, d, id] of [["Current file", e.current, e.current.id], ["New file", e, e.id]]) {
      const a = ui.el("a", { href: "/api/documents/" + id, target: "_blank", rel: "noopener", title: d.filename });
      a.append(ui.el("strong", {}, title));
      if (d.content_type.startsWith("image/")) a.append(ui.el("img", { src: "/api/documents/" + id, alt: title }));
      a.append(ui.el("div", { class: "doc-edit-name" }, d.filename));
      pair.append(a);
    }
    card.append(head, pair);
    const msg = ui.el("div", { class: "msg", role: "status" });
    let date, none;
    if (e.needs_expiry) {
      const row = ui.el("div", { class: "row" });
      date = ui.el("input", { type: "date", value: e.expires_on || "", "aria-label": "Expiry date of the new ID", style: "width:auto" });
      none = ui.el("input", { type: "checkbox", style: "width:auto" });
      none.checked = e.expiry_status === "none";
      const lab = ui.el("label", { class: "row", style: "margin:0" });
      lab.append(none, document.createTextNode("No expiry date"));
      row.append(ui.el("span", { class: "note" }, "ID valid until"), date, lab);
      card.append(row);
    }
    const note = ui.el("textarea", { rows: "2", maxlength: "2000", placeholder: "Reason (required to decline)", "aria-label": "Reason" });
    const row = ui.el("div", { class: "row", style: "margin-top:8px" });
    const buttons = [["Accept change", true], ["Decline change", false]].map(([label, accept]) => {
      const b = ui.el("button", { type: "button", class: accept ? "" : "danger" }, label);
      b.addEventListener("click", async () => {
        const body = { accept, note: note.value.trim() || null };
        if (accept && date) Object.assign(body, none.checked ? { no_expiry: true } : { expires_on: date.value || null });
        buttons.forEach((x) => { x.disabled = true; });
        try {
          await ui.api(`/document-edits/${e.id}/decision`, { method: "POST", body: JSON.stringify(body) });
          await loadQueue();
        } catch (err) { buttons.forEach((x) => { x.disabled = false; }); msg.textContent = err.message; msg.className = "msg err"; }
      });
      return b;
    });
    row.append(...buttons);
    card.append(note, row, msg);
    return card;
  }

  let waiting = { apps: 0, edits: 0 };
  async function loadEdits() {
    const edits = await ui.api("/document-edits");
    const box = $("doc-edits");
    box.replaceChildren();
    if (edits.length) box.append(ui.el("h2", {}, `Document changes waiting for you (${edits.length})`));
    edits.forEach((e) => box.append(editCard(e)));
    waiting.edits = edits.length;
  }

  async function loadQueue() {
    await Promise.all([loadApplications(), loadEdits()]);
    const n = waiting.apps + waiting.edits;
    $("queue-count").textContent = n ? `(${n})` : "";
  }

  async function loadApplications() {
    const status = $("queue-status").value;
    const items = await ui.api("/review-queue?status=" + encodeURIComponent(status));
    const q = $("queue");
    q.replaceChildren();
    if (!items.length) q.append(ui.el("p", { class: "note" }, "Nothing here."));
    items.forEach((it) => q.append(applicationCard(it)));
    if (status === "under_review") waiting.apps = items.length;
  }

  async function loadAgents() {
    const rows = await ui.api("/ngo-directory");
    const tb = $("agents");
    tb.replaceChildren();
    for (const r of rows) {
      const tr = ui.el("tr");
      tr.append(td(r.account.display_name), td(r.profile && r.profile.representative_name), td(r.account.phone),
                td(ui.badge(r.account.badges.verification)), td(ui.badge(r.account.badges.availability)),
                td(r.needs && r.needs.needed !== null ? `${r.needs.left} of ${r.needs.needed} left` : "Not stated"),
                td(mapLink(r.profile)));
      tb.append(tr);
    }
    if (!rows.length) {
      const tr = ui.el("tr");
      tr.append(td("No NGO agents yet."));
      tb.append(tr);
    }
  }

  async function loadAccounts() {
    const [accounts, events] = await Promise.all([ui.api("/accounts"), ui.api("/events?limit=40")]);
    const byId = Object.fromEntries(accounts.map((a) => [a.id, a.display_name]));
    const tb = $("accounts");
    tb.replaceChildren();
    for (const a of accounts) {
      const tr = ui.el("tr");
      tr.append(td(a.display_name), td(a.role), td(a.email), td(ui.statusChip(a.status)), td(ui.badgeRow(a.badges)),
                td(new Date(a.created_at).toLocaleString()));
      tb.append(tr);
    }
    const te = $("events");
    te.replaceChildren();
    for (const ev of events) {
      const tr = ui.el("tr");
      tr.append(td(new Date(ev.created_at).toLocaleString()), td(ev.type), td(ev.portal),
                td(byId[ev.subject_id] || ev.subject_id));
      te.append(tr);
    }
  }

  function outcome(l) {
    const parts = [];
    if (l.inspection) parts.push(l.inspection.outcome === "rejected" ? `rejected: ${l.inspection.notes}`
      : `collected ${l.inspection.actual_quantity}/${l.inspection.listed_quantity}`);
    for (const h of l.handovers || []) {
      parts.push(h.kind === "delivered" || h.kind === "distributed" ? `${h.kind} ${h.quantity} → ${h.recipient ? h.recipient.name : "?"}`
        : h.kind === "disposed" ? `disposed (${h.notes})` : `${h.kind} ${h.quantity}`);
    }
    return parts.join("; ") || "-";
  }

  function outcomeCell(l) {
    const c = td(outcome(l));
    for (const h of l.handovers || []) if (h.photos && h.photos.length) c.append(ui.proofPhotos(l.id, h.photos));
    return c;
  }

  async function loadStorage() {
    const rows = await ui.api("/storage");
    const tb = $("storage");
    tb.replaceChildren();
    for (const s of rows) {
      const tr = ui.el("tr");
      const st = s.expired ? "expired - dispose" : s.status.replace("_", " ");
      tr.append(td(s.ngo_name), td(s.food_type), td(`${s.remaining_quantity} / ${s.stored_quantity} ${s.unit}`),
                td(s.location), td(new Date(s.expires_at).toLocaleString([], { dateStyle: "short", timeStyle: "short" })), td(st));
      tb.append(tr);
    }
    if (!rows.length) {
      const tr = ui.el("tr");
      tr.append(td("Nothing stored."));
      tb.append(tr);
    }
  }

  async function loadListings() {
    const rows = await ui.api("/listings");
    const tb = $("listings");
    tb.replaceChildren();
    const fmt = (iso) => new Date(iso).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
    for (const l of rows) {
      const tr = ui.el("tr");
      const food = ui.el("a", { href: `/api/listings/${l.id}/photo`, target: "_blank", rel: "noopener" }, l.food_type);
      const a = l.assignment;
      tr.append(td(fmt(l.created_at)), td(l.restaurant.name), td(food), td(`${l.quantity} ${l.unit}`),
                td(fmt(l.expires_at)), td(ui.statusChip(l.status)), td(String(l.notified_agents)),
                td(a ? `${a.representative_name} (${a.ngo_name})` : "-"), outcomeCell(l));
      const actionCell = ui.el("td");
      if (l.status === "active") {
        const esc = ui.el("button", { type: "button", class: "small", title: "Ask a backup collector now" }, "Escalate");
        esc.addEventListener("click", async () => {
          esc.disabled = true;
          try { const r = await ui.api(`/listings/${l.id}/escalate`, { method: "POST" }); esc.textContent = r.stage.replace("_", " "); }
          catch (e) { alert(e.message); esc.disabled = false; }
        });
        actionCell.append(esc);
      }
      if (l.inspection && l.inspection.outcome !== "rejected")
        actionCell.append(ui.el("a", { href: `/api/listings/${l.id}/record`, download: "donation-record.html" }, "Record"));
      tr.append(actionCell);
      tb.append(tr);
    }
    if (!rows.length) {
      const tr = ui.el("tr");
      tr.append(td("No food listings yet."));
      tb.append(tr);
    }
  }

  async function loadAll() {
    await Promise.all([loadQueue(), loadAgents(), loadAccounts(), loadListings(), loadStorage(),
                       window.FRSHelpDesk ? window.FRSHelpDesk.count(ui) : null]);
  }

  function showTab(name) {
    for (const b of document.querySelectorAll("#admin-tabs button")) b.classList.toggle("active", b.dataset.tab === name);
    for (const t of ["overview", "help", "ai", "ask", "map", "queue", "listings", "agents-ai", "trust", "simulation", "storage", "agents", "receivers", "accounts", "events", "privacy"]) $("tab-" + t).classList.toggle("hidden", t !== name);
    if (name === "queue") loadQueue().catch((e) => console.error(e));  // show requests that came in since the page opened
    if (name === "overview" && window.FRSOverview) window.FRSOverview.show(ui, showTab);
    if (name === "simulation" && window.FRSSimulation) window.FRSSimulation.show(ui);
    if (name === "help" && window.FRSHelpDesk) window.FRSHelpDesk.show(ui);
    if (name === "ai" && window.FRSAi) window.FRSAi.show(ui);
    if (name === "ask" && window.FRSAsk) window.FRSAsk.show(ui);
    if (name === "trust" && window.FRSTrust) window.FRSTrust.show(ui);
    if (name === "receivers" && window.FRSReceivers) window.FRSReceivers.show(ui).catch((e) => alert(e.message));
    if (name === "privacy" && window.FRSPrivacy) window.FRSPrivacy.show(ui);
    if (name === "agents-ai" && window.FRSAgents) window.FRSAgents.show(ui);
    if (name === "agents-ai" && window.FRSRisk) window.FRSRisk.show(ui);
    if (name === "agents-ai" && window.FRSLearned) window.FRSLearned.show(ui);
    if (window.FRSMap) { if (name === "map") window.FRSMap.show(ui); else window.FRSMap.hide(); }
  }

  window.PORTAL.onSignedIn = (acc, helpers) => {
    ui = helpers;
    if (!window.__adminWired) {
      window.__adminWired = true;
      document.querySelectorAll("#admin-tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
      $("queue-status").addEventListener("change", () => loadQueue());
      if (window.FRSOverview) window.FRSOverview.show(ui, showTab);  // the page that opens first
    }
    if (window.FRSChat) window.FRSChat.init(ui, acc);
    loadAll().catch((e) => console.error(e));
  };
})();
