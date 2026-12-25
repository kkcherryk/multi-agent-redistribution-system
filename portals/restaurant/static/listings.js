// Restaurant portal, Phase 3: post surplus food and track listings (Module 6).
(function () {
  window.PORTAL.extras = window.PORTAL.extras || [];
  let timer = null;

  function localInput(date) {
    const d = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
    return d.toISOString().slice(0, 16);
  }
  const fmt = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const LABEL = { veg: "Veg", non_veg: "Non-veg", mixed: "Mixed" };

  // Show the "Pickup accepted" popup once per listing, for pickups accepted in the last 12 hours.
  const SEEN_KEY = "frs-celebrated-pickups";
  function celebrateNewPickups(items) {
    if (!window.FRSCelebrate) return;
    let seen;
    try { seen = new Set(JSON.parse(localStorage.getItem(SEEN_KEY) || "[]")); } catch { seen = new Set(); }
    const fresh = items.filter((it) => it.status === "assigned" && it.assignment && !seen.has(it.id) &&
      Date.now() - new Date(it.assignment.accepted_at) < 12 * 3600 * 1000);
    if (!fresh.length) return;
    fresh.forEach((it) => seen.add(it.id));
    try { localStorage.setItem(SEEN_KEY, JSON.stringify([...seen].slice(-200))); } catch { /* private mode: popup may repeat */ }
    const it = fresh[fresh.length - 1];
    const more = fresh.length > 1 ? ` (+${fresh.length - 1} more pickup${fresh.length > 2 ? "s" : ""} accepted)` : "";
    window.FRSCelebrate.show({
      title: "Pickup accepted",
      text: `${it.assignment.ngo_name} will collect your ${it.food_type} (${it.quantity} ${it.unit}). ` +
        `${it.assignment.representative_name} is the collector.${more}`,
      icon: "truck", badge: "NGO assigned",
    });
  }

  window.PORTAL.extras.push((acc, ui) => {
    const root = document.getElementById("food");
    root.replaceChildren();
    if (acc.status !== "verified") return;  // only verified restaurants may post (Module 6)

    // ---- post form
    const panel = ui.el("div", { class: "panel" });
    panel.append(ui.el("h2", {}, "Post surplus food"));
    const need = ui.el("p", { class: "note" });
    panel.append(need);
    ui.api("/needs-nearby").then((n) => {
      if (n.meals) need.textContent = `NGOs near you still need about ${n.meals} meals today.`;
    }).catch(() => {});
    const f = ui.el("form", { class: "grid2" });
    const field = (label, input, wide) => {
      const w = ui.el("div", wide ? { style: "grid-column:1/-1" } : {});
      w.append(ui.el("label", { for: input.id }, label), input);
      f.append(w);
      return input;
    };
    const select = (id, opts) => {
      const s = ui.el("select", { id, name: id });
      for (const [v, t] of opts) s.append(ui.el("option", { value: v }, t));
      return s;
    };
    field("Food (e.g. Veg biryani)", ui.el("input", { id: "food_type", name: "food_type", required: "", maxlength: "120" }), true);
    field("Quantity", ui.el("input", { id: "quantity", name: "quantity", type: "number", min: "0.1", step: "0.1", required: "" }));
    field("Unit", select("unit", [["portions", "Portions"], ["kg", "Kilograms"]]));
    field("Type", select("dietary", [["veg", "Veg"], ["non_veg", "Non-veg"], ["mixed", "Mixed"]]));
    field("Condition", select("condition", [["fresh", "Fresh"], ["good", "Good"], ["fair", "Fair"]]));
    const prep = field("Prepared at", ui.el("input", { id: "prepared_at", name: "prepared_at", type: "datetime-local", required: "" }));
    const exp = field("Best before (expiry)", ui.el("input", { id: "expires_at", name: "expires_at", type: "datetime-local", required: "" }));
    prep.value = localInput(new Date());
    exp.value = localInput(new Date(Date.now() + 4 * 3600 * 1000));
    field("Description (optional)", ui.el("textarea", { id: "description", name: "description", rows: "2", maxlength: "1000" }), true);
    field("Pickup notes (optional)", ui.el("input", { id: "pickup_notes", name: "pickup_notes", maxlength: "500", placeholder: "e.g. ask for Ramesh at the back door" }), true);
    // food photo: drag a picture onto the box (or click / tap to choose); it is sent with the form
    const TYPES = ["image/jpeg", "image/png", "image/webp"], MAX = 5 * 1024 * 1024;
    const touch = matchMedia("(hover: none) and (pointer: coarse)").matches;
    let photo = null, preview = null;
    const pw = ui.el("div", { style: "grid-column:1/-1" });
    const pin = ui.el("input", { id: "photo", type: "file", accept: TYPES.join(","), class: "dz-input" });
    const zone = ui.el("label", { class: "dropzone", for: "photo", tabindex: "0" });
    const ptitle = touch ? "Tap to choose a food photo" : "Drag and drop a food photo here";
    const pmsg = ui.el("div", { class: "msg" });
    const showPhoto = () => {
      if (preview) URL.revokeObjectURL(preview);
      preview = photo ? URL.createObjectURL(photo) : null;
      zone.classList.toggle("has-file", !!photo);
      zone.innerHTML = photo
        ? `<img class="dz-preview" alt="Chosen food photo"><span class="dz-title"></span><span class="dz-sub">${touch ? "Tap" : "Drop another photo or click"} to change</span>`
        : `<svg class="dz-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/></svg>
           <span class="dz-title"></span><span class="dz-sub">${touch ? "" : "or <u>click to browse</u> &middot; "}JPG, PNG or WebP &middot; up to 5 MB</span>`;
      zone.querySelector(".dz-title").textContent = photo ? photo.name : ptitle;
      if (photo) zone.querySelector(".dz-preview").src = preview;
      zone.prepend(pin);
    };
    const takePhoto = (list) => {
      const file = list && list[0];
      if (!file) return;
      pmsg.className = "msg err";
      if (!TYPES.includes(file.type)) { pmsg.textContent = "Please choose a JPG, PNG or WebP picture."; return; }
      if (file.size > MAX) { pmsg.textContent = "That photo is larger than 5 MB. Please choose a smaller one."; return; }
      pmsg.textContent = ""; pmsg.className = "msg";
      photo = file; showPhoto();
    };
    pin.addEventListener("change", () => { takePhoto(pin.files); pin.value = ""; });
    zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pin.click(); } });
    let depth = 0;
    zone.addEventListener("dragenter", (e) => { e.preventDefault(); depth++; zone.classList.add("is-over"); });
    zone.addEventListener("dragover", (e) => { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; });
    zone.addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; zone.classList.remove("is-over"); } });
    zone.addEventListener("drop", (e) => { e.preventDefault(); depth = 0; zone.classList.remove("is-over"); takePhoto(e.dataTransfer.files); });
    showPhoto();
    pw.append(ui.el("label", { for: "photo" }, "Food photo"), zone, pmsg);
    f.append(pw);
    // food safety: the server refuses a post without this confirmation
    const safe = ui.el("label", { class: "safety-check", style: "grid-column:1/-1" });
    const safeBox = ui.el("input", { type: "checkbox", id: "safety_confirmed", required: "" });
    safe.append(safeBox, ui.el("span", {}, "I confirm this food is safe to give: not expired, not partly eaten or served from customers' plates, not spoiled, and not contaminated by chemicals, pests or anything else."));
    f.append(safe);
    const btn = ui.el("button", { type: "submit", class: "primary", style: "grid-column:1/-1" }, "Post food");
    const msg = ui.el("div", { class: "msg", style: "grid-column:1/-1" });
    f.append(btn, msg);
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const data = {
        food_type: f.food_type.value, quantity: Number(f.quantity.value), unit: f.unit.value,
        dietary: f.dietary.value, condition: f.condition.value,
        prepared_at: new Date(f.prepared_at.value).toISOString(), expires_at: new Date(f.expires_at.value).toISOString(),
        description: f.description.value || null, pickup_notes: f.pickup_notes.value || null,
        safety_confirmed: safeBox.checked,
      };
      if (!photo) { pmsg.textContent = "Please add a photo of the food."; pmsg.className = "msg err"; zone.focus(); return; }
      const fd = new FormData();
      fd.append("data", JSON.stringify(data));
      fd.append("photo", photo, photo.name);
      btn.disabled = true;
      try {
        await ui.api("/listings", { method: "POST", body: fd });
        f.food_type.value = f.quantity.value = f.description.value = f.pickup_notes.value = "";
        photo = null; showPhoto(); safeBox.checked = false;
        msg.textContent = "Posted. Nearby NGO agents have been alerted.";
        msg.className = "msg ok";
        await loadList();
      } catch (err) { msg.textContent = err.message; msg.className = "msg err"; }
      btn.disabled = false;
    });
    panel.append(f);

    // ---- my listings
    const listPanel = ui.el("div", { class: "panel" });
    listPanel.append(ui.el("h2", {}, "My food listings"));
    const list = ui.el("div");
    listPanel.append(list);
    root.append(panel, listPanel);

    async function loadList() {
      const items = await ui.api("/listings");
      celebrateNewPickups(items);
      list.replaceChildren();
      if (items.some((x) => x.inspection && x.inspection.outcome !== "rejected"))
        list.append(ui.el("a", { href: "/api/donation-records", download: "donation-records.csv" }, "Download all donation records"));
      if (!items.length) list.append(ui.el("p", { class: "note" }, "You haven't posted any food yet."));
      for (const it of items) {
        const card = ui.el("div", { class: "listing" });
        card.append(ui.el("img", { src: `/api/listings/${it.id}/photo`, alt: it.food_type }));
        const body = ui.el("div");
        const h = ui.el("h3", {}, `${it.food_type} - ${it.quantity} ${it.unit}`);
        body.append(h, ui.statusChip(it.status));
        body.append(ui.el("div", { class: "meta" },
          `${LABEL[it.dietary]} · ${it.condition} · prepared ${fmt(it.prepared_at)} · best before ${fmt(it.expires_at)}`));
        if (it.assignment) {
          const a = it.assignment;
          body.append(ui.el("div", { class: "callout ok" },
            `Collector: ${a.representative_name} (${a.ngo_name}) - accepted ${fmt(a.accepted_at)}`));
          if (a.pickup_number) {
            const n = ui.el("div", { class: "pin-card" });
            n.append(ui.el("div", { class: "note" }, "Your pickup number"),
              ui.el("div", { class: "pin", translate: "no" }, `${a.pickup_number.slice(0, 3)} ${a.pickup_number.slice(3)}`),
              ui.el("div", { class: "note" }, a.arrived_at ? "✓ The NGO entered your number and is checking the food"
                : "Tell it only to the person who comes to collect the food. It is your permanent number."));
            body.append(n);
          }
          if (["assigned", "collected"].includes(it.status)) body.append(window.FRSContact.box(ui, {
            listingId: it.id, name: a.ngo_name, person: a.representative_name, phone: a.phone, trust: a.trust, unread: it.chat_unread }));
        }
        if (it.inspection) {
          const i = it.inspection;
          body.append(ui.el("div", { class: "meta" }, i.outcome === "rejected"
            ? `Rejected at pickup: ${i.notes}`
            : `Collected ${i.actual_quantity} of ${i.listed_quantity} ${it.unit} (${i.observed_condition})${i.notes ? " - " + i.notes : ""}`));
        }
        for (const h of it.handovers || []) {
          const where = { delivered: `Delivered to ${h.recipient ? h.recipient.name : "recipient"}`,
                          stored: "Stored at the NGO for later", distributed: `Given from NGO storage to ${h.recipient ? h.recipient.name : "recipient"}`,
                          disposed: "Disposed by the NGO" }[h.kind];
          body.append(ui.el("div", { class: "meta" }, `${where} - ${h.quantity} ${it.unit}, ${fmt(h.created_at)}`));
          if (h.recipient) body.append(ui.el("div", { class: "meta" }, h.confirmed_by_code ? "✓ Confirmed by the receiver's code" : "Not confirmed by a code"));
          if (h.disputed) body.append(ui.el("div", { class: "msg err" }, "The receiver says this did not arrive"));
          if (h.photos && h.photos.length) body.append(ui.proofPhotos(it.id, h.photos));
        }
        if (it.inspection && it.inspection.outcome !== "rejected") body.append(ui.el("a", { href: `/api/listings/${it.id}/record`, download: "donation-record.html" }, "Download donation record"));
        if (it.status === "active") {
          const c = ui.el("button", { type: "button", class: "small danger" }, "Cancel listing");
          c.addEventListener("click", async () => {
            if (!confirm("Cancel this food listing?")) return;
            try { await ui.api(`/listings/${it.id}/cancel`, { method: "POST" }); await loadList(); }
            catch (err) { alert(err.message); }
          });
          body.append(c);
        }
        card.append(body);
        list.append(card);
      }
    }
    loadList().catch((e) => list.replaceChildren(ui.el("p", { class: "msg err" }, e.message)));
    clearInterval(timer);
    window.addEventListener("frs-pickup-ended", () => loadList().catch(() => {}));
    timer = setInterval(() => loadList().catch(() => {}), 20000);  // pick up "NGO assigned" without reloading
  });
})();
