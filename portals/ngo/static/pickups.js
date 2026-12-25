// NGO portal, Phase 4: pickup steps, food check, delivery, storage and recipients (Modules 8 and 9).
(function () {
  const KIND = { orphanage: "Orphanage", shelter: "Shelter / homeless", old_age_home: "Old-age home",
                 community_kitchen: "Community kitchen", slum_community: "Slum community", other: "Other" };
  const fmt = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  let recipients = [];

  let uid = 0;  // label <-> control association, so labels work for screen readers and clicks
  function input(ui, attrs, label) {
    const id = "pk-" + (++uid);
    const w = ui.el("div");
    const own = Object.fromEntries(Object.entries(attrs).filter(([k]) => k !== "tag"));
    const i = ui.el(attrs.tag || "input", { ...own, id });
    w.append(ui.el("label", { for: id }, label), i);
    return [w, i];
  }

  // A small map to mark a place: tap the map, drag the pin, or use the phone's current location.
  function placePicker(ui, start) {
    const box = ui.el("div", { class: "rp-picker", style: "grid-column:1/-1" });
    const here = ui.el("button", { type: "button", class: "small" }, "Use my current location");
    const status = ui.el("span", { class: "note" }, "Tap the map to mark the place, then drag the pin to adjust.");
    const row = ui.el("div", { class: "row" });
    row.append(here, status);
    const mapEl = ui.el("div", { class: "rp-map" });
    box.append(ui.el("label", {}, "Location on the map (for route planning)"), row, mapEl);
    let pos = start || null, map = null, marker = null;
    const set = (ll) => {
      pos = [Number(ll[0].toFixed(6)), Number(ll[1].toFixed(6))];
      if (!marker) { marker = L.marker(pos, { draggable: true }).addTo(map); marker.on("dragend", () => { const p = marker.getLatLng(); set([p.lat, p.lng]); }); }
      else marker.setLatLng(pos);
      status.textContent = "Place marked.";
    };
    const open = () => {
      if (map || !window.L) return;
      map = L.map(mapEl, { scrollWheelZoom: false }).setView(pos || [12.9716, 77.5946], pos ? 16 : 12);
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(map);
      if (pos) set(pos);
      map.on("click", (e) => set([e.latlng.lat, e.latlng.lng]));
      if (!pos && navigator.geolocation) navigator.geolocation.getCurrentPosition((p) => { if (!marker) map.setView([p.coords.latitude, p.coords.longitude], 15); }, () => {});
      setTimeout(() => map.invalidateSize(), 60);
    };
    here.addEventListener("click", () => {
      open();
      if (!navigator.geolocation) { status.textContent = "Location is not available here - tap the map instead."; return; }
      status.textContent = "Getting your location…";
      navigator.geolocation.getCurrentPosition((p) => { set([p.coords.latitude, p.coords.longitude]); map.setView(pos, 17); },
        () => { status.textContent = "Couldn't get your location - tap the map instead."; }, { enableHighAccuracy: true, timeout: 15000 });
    });
    requestAnimationFrame(() => setTimeout(open, 0));
    return { el: box, value: () => pos, reset: () => { pos = null; if (marker) { marker.remove(); marker = null; } status.textContent = "Tap the map to mark the place, then drag the pin to adjust."; } };
  }

  function select(ui, options, label) {
    const id = "pk-" + (++uid);
    const s = ui.el("select", { id });
    for (const [v, t] of options) s.append(ui.el("option", { value: v }, t));
    const w = ui.el("div");
    w.append(ui.el("label", { for: id }, label), s);
    return [w, s];
  }

  // The receiver's 6-digit code. Shown only for receivers that have one; scanning works where the browser can read QR codes.
  function codeField(ui, rec) {
    const [box, code] = input(ui, { inputmode: "numeric", autocomplete: "off", maxlength: "7", placeholder: "6 digits" }, "Receiver's code");
    const hint = ui.el("div", { class: "note" }, "Ask them to open their page. The code changes every minute.");
    const none = ui.el("div", { class: "note", style: "grid-column:1/-1" }, "This receiver has no delivery code yet, so the delivery will be marked as not confirmed.");
    box.append(hint);
    if ("BarcodeDetector" in window && navigator.mediaDevices) {
      const scan = ui.el("button", { type: "button", class: "small" }, "Scan the code");
      scan.addEventListener("click", () => scanCode(ui, (v) => { code.value = v; }));
      hint.before(scan);
    }
    const sync = () => {
      const r = recipients.find((x) => String(x.id) === rec.value);
      box.hidden = !(r && r.code_on); none.hidden = !r || r.code_on; code.value = "";
    };
    rec.addEventListener("change", sync);
    sync();
    return { parts: [box, none], value: () => (box.hidden ? null : code.value) };
  }

  async function scanCode(ui, done) {
    let stream = null, over = false;
    const d = ui.el("dialog", { class: "disposal", "aria-label": "Scan the code" });
    const video = ui.el("video", { playsinline: "", muted: "", style: "width:100%;border-radius:10px;background:#111" });
    const note = ui.el("p", { class: "note" }, "Point the camera at the code on the receiver's phone.");
    const cancel = ui.el("button", { type: "button" }, "Cancel");
    cancel.addEventListener("click", () => d.close());
    d.addEventListener("close", () => { over = true; if (stream) stream.getTracks().forEach((t) => t.stop()); d.remove(); });
    d.append(video, note, cancel);
    document.body.append(d);
    d.showModal();
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
      if (over) { stream.getTracks().forEach((t) => t.stop()); return; }
      video.srcObject = stream;
      await video.play();
      const reader = new BarcodeDetector({ formats: ["qr_code"] });
      while (!over) {
        const found = (await reader.detect(video)).find((x) => /^\d{6}$/.test(x.rawValue));
        if (found) { done(found.rawValue); d.close(); return; }
        await new Promise((r) => setTimeout(r, 250));
      }
    } catch { note.textContent = "The camera could not be opened. Type the 6 digits instead."; }
  }

  // "Food delivered" popup with ribbons, shown after the server has saved the handover.
  // The list of recipients. With none added yet it says so, and a button opens the form to add one
  // (an empty list would only open as a thin line).
  function recipientPicker(ui, options, label) {
    const [rw, rec] = select(ui, options.length ? options : [["", "No recipients yet."]], label);
    if (!options.length) {
      rec.disabled = true;
      const add = ui.el("button", { type: "button", class: "small", style: "margin-top:8px" }, "Add recipient");
      add.addEventListener("click", () => {
        const first = document.querySelector("#recipient-form input");
        if (!first) return;
        first.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
        first.focus({ preventScroll: true });
      });
      rw.append(add);
    }
    return [rw, rec];
  }

  const kmBetween = (a, b, c, d) => {
    const rad = Math.PI / 180, x = (d - b) * rad * Math.cos((a + c) / 2 * rad), y = (c - a) * rad;
    return 6371 * Math.hypot(x, y);
  };
  // Nearest place to the restaurant first, the same one the suggested route goes to; places not on the map come last.
  function nearestFirst(it) {
    const far = (r) => (r.location_ok ? kmBetween(it.latitude, it.longitude, r.latitude, r.longitude) : Infinity);
    return [...recipients].sort((a, b) => { const x = far(a), y = far(b); return x === y ? 0 : x - y; });
  }

  // Address and directions of the chosen place. The floating map follows the choice.
  function placeLine(ui, rec, it) {
    const line = ui.el("div", { class: "note", style: "margin-top:6px;overflow-wrap:anywhere" });
    const draw = () => {
      line.replaceChildren();
      const r = recipients.find((x) => String(x.id) === rec.value);
      if (!r) return null;
      const to = r.location_ok ? `${r.latitude},${r.longitude}` : r.address;
      line.append(ui.el("span", { translate: "no" }, r.address), " · ",
        ui.el("a", { href: "https://www.google.com/maps/dir/?api=1&destination=" + encodeURIComponent(to), target: "_blank", rel: "noopener" }, "Get directions"));
      return r;
    };
    rec.addEventListener("change", () => {
      const r = draw();
      if (r && r.location_ok && window.FRSNav)
        window.FRSNav.show({ id: it.id, step: "drop", lat: r.latitude, lon: r.longitude, name: r.name });
    });
    draw();
    return line;
  }

  // Phone photos are large, so they are made smaller first. This also removes the place stored inside the photo.
  async function smaller(file) {
    const img = await createImageBitmap(file).catch(() => { throw new Error("That file is not a photo. Use a JPEG, PNG or WEBP picture."); });
    const k = Math.min(1, 1280 / Math.max(img.width, img.height)), c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(img.width * k)); c.height = Math.max(1, Math.round(img.height * k));
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    if (img.close) img.close();
    return new Promise((ok, no) => c.toBlob((b) => (b ? ok(b) : no(new Error("The photo could not be read."))), "image/jpeg", 0.8));
  }

  // The two photos every delivery needs. On a phone each box opens the camera.
  function deliveryPhotos(ui) {
    const shots = [null, null];
    const box = ui.el("div", { class: "proof", role: "group", "aria-label": "2 photos of the delivery" });
    box.append(ui.el("strong", {}, "Take 2 photos of the delivery"));
    const row = ui.el("div", { class: "proof-row" }), msg = ui.el("div", { class: "msg err", role: "alert" });
    shots.forEach((_, i) => {
      const pick = ui.el("label", { class: "proof-pick" });
      const file = ui.el("input", { type: "file", accept: "image/jpeg,image/png,image/webp", capture: "environment" });
      const text = ui.el("span", {}, `Photo ${i + 1}`), pic = ui.el("img", { alt: "" });
      pic.hidden = true;
      pick.append(file, pic, text);
      file.addEventListener("change", async () => {
        if (!file.files[0]) return;
        msg.textContent = "";
        try {
          shots[i] = await smaller(file.files[0]);
          if (pic.src) URL.revokeObjectURL(pic.src);
          pic.src = URL.createObjectURL(shots[i]); pic.hidden = false;
          text.textContent = "Change"; file.setAttribute("aria-label", `Change photo ${i + 1}`);
          pick.classList.add("done");
        } catch (e) { msg.textContent = e.message; }
        file.value = "";
      });
      row.append(pick);
    });
    box.append(row, ui.el("div", { class: "note" }, "Show the food at the place. Please keep children's faces out of the photos."), msg);
    return { el: box, async send(listingId) {
      if (shots.some((s) => !s)) throw new Error("Take 2 photos of the delivery before you submit it.");
      const fd = new FormData();
      shots.forEach((s, i) => fd.append("photos", s, `delivery-${i + 1}.jpg`));
      await ui.api(`/listings/${listingId}/delivery-photos`, { method: "POST", body: fd });
    } };
  }

  function celebrateDelivery(recipientId, what) {
    if (!window.FRSCelebrate) return;
    const r = recipients.find((x) => String(x.id) === String(recipientId));
    window.FRSCelebrate.show({
      title: "Food delivered",
      text: `${what} reached ${r ? r.name : "the recipient"}. Thank you for making sure it didn't go to waste.`,
      icon: "heart", badge: "Delivered",
    });
  }

  async function post(ui, path, body) {
    return ui.api(path, { method: "POST", body: JSON.stringify(body || {}) });
  }

  function summary(ui, it) {
    const box = ui.el("div", { class: "meta" });
    if (it.inspection) {
      const i = it.inspection;
      box.append(ui.el("div", {}, `Food check: ${i.outcome} - ${i.actual_quantity} of ${i.listed_quantity} ${it.unit}, ${i.observed_condition}` +
        (i.notes ? ` (${i.notes})` : "")));
    }
    for (const h of it.handovers || []) {
      const to = h.recipient ? `${h.recipient.name}` : "";
      const text = { delivered: `Delivered ${h.quantity} ${it.unit} to ${to}, received by ${h.received_by}`,
                     stored: `Stored ${h.quantity} ${it.unit} at the NGO`,
                     distributed: `Gave ${h.quantity} ${it.unit} from storage to ${to}, received by ${h.received_by}`,
                     disposed: `Disposed: ${h.notes}` }[h.kind];
      box.append(ui.el("div", {}, `${fmt(h.created_at)} - ${text}`));
      if (h.recipient) box.append(ui.el("div", {}, h.confirmed_by_code ? "✓ Confirmed by the receiver's code" : "Not confirmed by a code"));
      if (h.disputed) box.append(ui.el("div", { class: "msg err" }, "The receiver says this did not arrive"));
      if (h.photos && h.photos.length) box.append(ui.proofPhotos(it.id, h.photos));
    }
    if (it.inspection && it.inspection.outcome !== "rejected") box.append(ui.el("a", { href: `/api/listings/${it.id}/record`, download: "donation-record.html" }, "Download donation record"));
    return box;
  }

  // Renders the action area for one pickup according to its assignment status.
  function disposalDialog(ui, food, save, onSaved) {
    const dialog = ui.el("dialog", { class: "disposal", "aria-labelledby": "disposal-title" });
    const form = ui.el("form", {});
    const reason = ui.el("textarea", { id: "disposal-reason", rows: "2", maxlength: "500",
      placeholder: "Type a reason or select one or more below" });
    const error = ui.el("div", { class: "msg err", role: "alert" });
    const choices = ui.el("fieldset", { class: "disposal-reasons", "aria-label": "Common disposal reasons" });
    const selected = new Set();
    for (const label of ["Spoilt", "Foul smell", "Visible mould", "Contaminated", "Expired", "Damaged packaging"]) {
      const choice = ui.el("button", { type: "button", "aria-pressed": "false" }, label);
      choice.addEventListener("click", () => {
        if (selected.has(label)) selected.delete(label);
        else selected.add(label);
        choice.setAttribute("aria-pressed", String(selected.has(label)));
        error.textContent = "";
      });
      choices.append(choice);
    }
    const buttons = ui.el("div", { class: "disposal-actions" });
    const cancel = ui.el("button", { type: "button" }, "Cancel");
    const confirm = ui.el("button", { type: "submit" }, "Record as disposed");
    buttons.append(cancel, confirm);
    form.append(ui.el("h2", { id: "disposal-title" }, "Record disposal"),
      ui.el("strong", {}, food), ui.el("label", { for: reason.id }, "Why was this food disposed of?"),
      reason, choices, error, buttons);
    dialog.append(form);
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => { if (confirm.disabled) event.preventDefault(); });
    dialog.addEventListener("close", () => dialog.remove());
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (confirm.disabled) return;
      const record = [...selected, reason.value.trim()].filter(Boolean).join(", ");
      if (!record || record.length > 500) {
        error.textContent = record ? "Shorten the combined reason to 500 characters." : "Select or type a reason for disposal.";
        reason.focus();
        return;
      }
      error.textContent = "";
      choices.disabled = cancel.disabled = confirm.disabled = reason.readOnly = true;
      confirm.textContent = "Saving…";
      try {
        await save(record);
      } catch (e) {
        error.textContent = e.message;
        choices.disabled = cancel.disabled = confirm.disabled = reason.readOnly = false;
        confirm.textContent = "Record as disposed";
        return;
      }
      dialog.close();
      await onSaved();
    });
    document.body.append(dialog);
    dialog.showModal();
  }

  function actions(ui, it, reload) {
    const wrap = ui.el("div", { style: "margin-top:8px" });
    const msg = ui.el("div", { class: "msg" });
    const run = (fn) => async () => {
      try { await fn(); await reload(); } catch (e) { msg.textContent = e.message; msg.className = "msg err"; }
    };
    const status = it.assignment ? it.assignment.status : null;
    const base = `/pickups/${it.id}`;

    if (status === "accepted" || status === "en_route") {
      const row = ui.el("div", { class: "row" });
      if (status === "accepted") {
        const go = ui.el("button", { type: "button", class: "primary", style: "width:auto;margin-top:0" }, "I'm on my way");
        go.addEventListener("click", run(() => post(ui, `${base}/start`)));
        row.append(go);
      }
      const back = ui.el("button", { type: "button", class: "small danger" }, "Give back pickup");
      back.addEventListener("click", run(async () => {
        const reason = prompt("Why are you giving this pickup back? (optional)") ;
        if (reason === null) throw new Error("Cancelled.");
        return post(ui, `${base}/release`, { reason });
      }));
      row.append(back);
      wrap.append(row);

      if (!it.assignment.arrived_at) {  // first the restaurant's own number, then the food check
        const ask = ui.el("form", { class: "card", style: "margin-top:10px" });
        ask.append(ui.el("strong", {}, "At the restaurant"),
          ui.el("p", { class: "note" }, "Ask the restaurant for their 6-digit number and enter it here. Then you can check the food."));
        const [w, num] = input(ui, { inputmode: "numeric", autocomplete: "off", maxlength: "7", placeholder: "6 digits", required: "" }, "Restaurant's number");
        const yes = ui.el("button", { type: "submit", class: "primary", style: "width:auto;margin-top:10px" }, "Confirm number");
        ask.append(w, yes);
        ask.addEventListener("submit", async (e) => {
          e.preventDefault();
          yes.disabled = true;
          await run(() => post(ui, `${base}/arrive`, { number: num.value }))();
          yes.disabled = false;
        });
        wrap.append(ask, msg);
        return wrap;
      }

      // Food check at the restaurant (Module 8)
      const form = ui.el("div", { class: "card", style: "margin-top:10px" });
      form.append(ui.el("strong", {}, "Food check at the restaurant"), ui.el("div", { class: "note" }, "✓ Restaurant's number confirmed"));
      const g = ui.el("div", { class: "grid2" });
      const [qw, qty] = input(ui, { type: "number", min: "0", step: "0.1", value: String(it.quantity) }, `Quantity you received (${it.unit})`);
      const [cw, cond] = select(ui, [["good", "Good"], ["fresh", "Fresh"], ["fair", "Fair"], ["spoiled", "Spoiled"]], "Condition you observed");
      const [nw, notes] = input(ui, { tag: "textarea", rows: "2", maxlength: "1000" }, "Notes (needed if quantity is less, or to reject)");
      nw.style.gridColumn = "1/-1";
      g.append(qw, cw, nw);
      const r2 = ui.el("div", { class: "row" });
      const ok = ui.el("button", { type: "button", class: "primary", style: "width:auto;margin-top:0" }, "Food checked - collect");
      const no = ui.el("button", { type: "button", class: "danger" }, "Reject food");
      ok.addEventListener("click", run(() => post(ui, `${base}/inspection`, { decision: "collect", actual_quantity: Number(qty.value), observed_condition: cond.value, notes: notes.value || null })));
      no.addEventListener("click", run(() => post(ui, `${base}/inspection`, { decision: "reject", actual_quantity: Number(qty.value) || 0, observed_condition: cond.value, notes: notes.value || null })));
      r2.append(ok, no);
      form.append(g, r2);
      wrap.append(form);
    } else if (status === "collected") {
      const form = ui.el("div", { class: "card" });
      form.append(ui.el("strong", {}, "Hand over the food"));
      if (!recipients.length) form.append(ui.el("p", { class: "note" }, "Add a recipient below (orphanage, shelter, old-age home…) to deliver food, or store it at the NGO."));
      const g = ui.el("div", { class: "grid2" });
      const [rw, rec] = recipientPicker(ui, nearestFirst(it).map((r) => [r.id, `${r.name} (${KIND[r.kind]})`]), "Recipient");
      rw.append(placeLine(ui, rec, it));
      const [bw, by] = input(ui, { maxlength: "120", placeholder: "Name of the person who received it" }, "Received by");
      const proof = codeField(ui, rec), photos = deliveryPhotos(ui);
      g.append(rw, bw, ...proof.parts);
      if (recipients.length) g.append(photos.el);
      const deliver = ui.el("button", { type: "button", class: "primary", style: "width:auto;margin-top:8px" }, "Confirm delivery");
      deliver.disabled = !recipients.length;
      deliver.addEventListener("click", run(async () => {
        const qty = it.inspection ? it.inspection.actual_quantity : it.quantity;
        if (by.value.trim().length < 2) throw new Error("Enter the name of the person who received the food.");
        await photos.send(it.id);
        await post(ui, `${base}/deliver`, { recipient_id: rec.value, received_by: by.value, code: proof.value() });
        celebrateDelivery(rec.value, `${it.food_type} (${qty} ${it.unit})`);
      }));
      const row = ui.el("div", { class: "row", style: "margin-top:8px" });
      const store = ui.el("button", { type: "button" }, "Store at NGO for later");
      store.addEventListener("click", run(() => post(ui, `${base}/store`, {})));
      const dispose = ui.el("button", { type: "button", class: "small danger" }, "Record as disposed");
      dispose.addEventListener("click", () => disposalDialog(ui, it.food_type,
        reason => post(ui, `${base}/dispose`, { reason }),
        () => reload().catch(e => { msg.textContent = e.message; msg.className = "msg err"; })));
      row.append(store, dispose);
      form.append(g, deliver, row);
      wrap.append(form);
    }
    wrap.append(msg);
    return wrap;
  }

  // Public API used by feed.js to draw "My pickups".
  window.FRSPickups = {
    busyStatuses: ["assigned", "collected"],
    async refreshRecipients(ui) { recipients = await ui.api("/recipients"); return recipients; },
    render(ui, container, items, reload, mapLink) {
      container.replaceChildren();
      const current = items.filter((x) => ["assigned", "collected"].includes(x.status));
      const past = items.filter((x) => !["assigned", "collected"].includes(x.status));
      if (!current.length) container.append(ui.el("p", { class: "note" }, "No pickup in progress. Accept food below."));
      for (const it of current) container.append(card(ui, it, reload, mapLink, true));
      // Floating direction map: to the restaurant until the food is collected, then to the drop-off (set once
      // the route arrives in card()).
      const trip = current[0];
      if (window.FRSNav) {
        if (!trip) window.FRSNav.hide();
        else if (trip.status !== "collected") window.FRSNav.show({ id: trip.id, step: "collect", lat: trip.latitude,
                                                                   lon: trip.longitude, name: trip.restaurant.name });
      }
      if (past.length) {
        container.append(ui.el("a", { href: "/api/donation-records", download: "donation-records.csv" }, "Download all donation records"));
        const d = ui.el("details");
        d.append(ui.el("summary", {}, `Past pickups (${past.length})`));
        for (const it of past) d.append(card(ui, it, reload, mapLink, false));
        container.append(d);
      }
    },
  };

  function card(ui, it, reload, mapLink, live) {
    const c = ui.el("div", { class: "listing" });
    c.append(ui.el("img", { src: `/api/listings/${it.id}/photo`, alt: it.food_type }));
    const b = ui.el("div");
    const step = it.assignment && it.assignment.status === "en_route" ? "On the way" : null;
    b.append(ui.el("h3", {}, `${it.food_type} - ${it.quantity} ${it.unit}`), ui.statusChip(it.status));
    if (step) b.append(ui.el("span", { class: "pill" }, step));
    const r = it.restaurant;
    const meta = ui.el("div", { class: "meta" });
    meta.append(`${r.name}, ${r.address} (`, mapLink(ui, it.latitude, it.longitude, "map"),
                ")");
    b.append(meta, ui.el("div", { class: "meta" }, `Best before ${fmt(it.expires_at)}${it.pickup_notes ? " · " + it.pickup_notes : ""}`));
    b.append(summary(ui, it));
    if (live) {
      b.append(window.FRSContact.box(ui, { listingId: it.id, name: r.name, person: r.contact_name, phone: r.phone,
                                           trust: r.trust, unread: it.chat_unread }));
      const routeBox = ui.el("div", { class: "card", style: "margin-top:8px" });
      routeBox.append(ui.el("span", { class: "note" }, "Planning route…"));
      b.append(routeBox, actions(ui, it, reload));
      ui.api(`/pickups/${it.id}/route`).then((r) => {
        routeBox.replaceChildren(ui.el("strong", {}, r.backup_collection ? "Backup collection route (store at your NGO)" : "Suggested route"));
        routeBox.append(ui.el("div", { class: "meta" },
          `${r.order.join(" → ")} · about ${r.total_km} km, ${Math.round(r.total_minutes)} min`));
        for (const l of r.legs) routeBox.append(ui.el("div", { class: "meta" }, `${l.from} → ${l.to}: ${l.km} km, ~${Math.round(l.minutes)} min`));
        if (window.FRSNav && it.status === "collected" && r.destination_point)
          window.FRSNav.show({ id: it.id, step: "drop", lat: r.destination_point.latitude,
                               lon: r.destination_point.longitude, name: r.destination.name });
        const links = ui.el("div", { class: "row" });
        if (window.FRSNav) {
          const mapBtn = ui.el("a", { href: "#" }, "Show direction map");
          mapBtn.addEventListener("click", (e) => { e.preventDefault(); window.FRSNav.open(); });
          links.append(mapBtn);
        }
        links.append(ui.el("a", { href: r.directions_url, target: "_blank", rel: "noopener" }, "Open full trip in Google Maps"));
        routeBox.append(links);
        routeBox.append(ui.el("div", { class: "note" }, "Estimate: " + r.assumptions));
      }).catch((e) => routeBox.replaceChildren(ui.el("span", { class: "note" }, "Route unavailable: " + e.message)));
    }
    c.append(b);
    return c;
  }

  // ---- Recipients and storage panels (registered after the feed)
  window.PORTAL.extras = window.PORTAL.extras || [];
  window.PORTAL.extras.push((acc, ui) => {
    if (acc.status !== "verified") return;
    const root = document.getElementById("food");

    const stockPanel = ui.el("div", { class: "panel" });
    stockPanel.append(ui.el("h2", {}, "Stored food"));
    const stock = ui.el("div");
    stockPanel.append(stock);

    const recPanel = ui.el("div", { class: "panel" });
    recPanel.append(ui.el("h2", {}, "Recipients"));
    const recList = ui.el("div");
    recPanel.append(ui.el("p", { class: "note" }, "Places you deliver food to: orphanages, shelters, old-age homes and so on."), recList);
    const f = ui.el("form", { class: "grid2", id: "recipient-form" });
    const [n1, name] = input(ui, { required: "", maxlength: "120" }, "Name");
    const [k1, kind] = select(ui, Object.entries(KIND), "Type");
    const [a1, address] = input(ui, { required: "", maxlength: "300" }, "Address");
    const [p1, phone] = input(ui, { maxlength: "20" }, "Contact phone (optional)");
    const picker = placePicker(ui, null);
    a1.style.gridColumn = "1/-1";
    const add = ui.el("button", { type: "submit", class: "primary", style: "grid-column:1/-1" }, "Add recipient");
    const fmsg = ui.el("div", { class: "msg", style: "grid-column:1/-1" });
    f.append(n1, k1, a1, p1, picker.el, add, fmsg);
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await ui.api("/recipients", { method: "POST", body: JSON.stringify({ name: name.value, kind: kind.value, address: address.value, contact_phone: phone.value || null,
          latitude: picker.value() ? picker.value()[0] : null, longitude: picker.value() ? picker.value()[1] : null }) });
        f.reset();
        picker.reset();
        fmsg.textContent = "Recipient added.";
        fmsg.className = "msg ok";
        await window.FRSFeedReload();
      } catch (err) { fmsg.textContent = err.message; fmsg.className = "msg err"; }
    });
    recPanel.append(f);
    root.append(stockPanel, recPanel);

    window.FRSStorageRender = (items) => {
      recList.replaceChildren();
      for (const r of recipients) {
        const row = ui.el("div", { class: "rp-row" });
        row.append(ui.el("div", {}, `${r.name} - ${KIND[r.kind]} - ${r.address}`));
        if (!r.location_ok) {  // no place marked, or a place far from the NGO (usually mistyped numbers)
          row.append(ui.el("p", { class: "msg err rp-warn" }, r.latitude == null
            ? "No place marked on the map, so routes go to your storage instead."
            : "Its saved place is far from your NGO, so it is not used for routes. Please mark it again."));
          const fix = ui.el("button", { type: "button", class: "small" }, "Mark on the map");
          fix.addEventListener("click", () => {
            fix.remove();
            const pk = placePicker(ui, null);
            const save = ui.el("button", { type: "button", class: "primary small" }, "Save place");
            const m = ui.el("div", { class: "msg" });
            save.addEventListener("click", async () => {
              const v = pk.value();
              if (!v) { m.textContent = "Tap the map to mark the place first."; m.className = "msg err"; return; }
              try { await ui.api(`/recipients/${r.id}/location`, { method: "PUT", body: JSON.stringify({ latitude: v[0], longitude: v[1] }) });
                    await window.FRSFeedReload(); }
              catch (err) { m.textContent = err.message; m.className = "msg err"; }
            });
            row.append(pk.el, save, m);
          });
          row.append(fix);
        }
        recList.append(row);
      }
      if (!recipients.length) recList.append(ui.el("p", { class: "note" }, "No recipients yet."));

      stock.replaceChildren();
      const live = items.filter((x) => x.status === "in_stock");
      if (!live.length) stock.append(ui.el("p", { class: "note" }, "Nothing in storage."));
      for (const s of live) {
        const c = ui.el("div", { class: "card" });
        c.append(ui.el("strong", {}, `${s.food_type} - ${s.remaining_quantity} of ${s.stored_quantity} ${s.unit} left`));
        c.append(ui.el("div", { class: "meta" }, `At ${s.location} · best before ${fmt(s.expires_at)}`));
        const msg = ui.el("div", { class: "msg" });
        if (s.expired) {
          c.append(ui.el("div", { class: "callout err" }, "Past best-before time - do not distribute. Record it as disposed."));
        } else {
          const g = ui.el("div", { class: "grid2" });
          const [rw, rec] = recipientPicker(ui, recipients.map((r) => [r.id, r.name]), "Give to");
          const [qw, qty] = input(ui, { type: "number", min: "0.1", step: "0.1", value: String(s.remaining_quantity) }, `Quantity (${s.unit})`);
          const [bw, by] = input(ui, { maxlength: "120" }, "Received by");
          const proof = codeField(ui, rec), photos = deliveryPhotos(ui);
          g.append(rw, qw, bw, ...proof.parts);
          if (recipients.length) g.append(photos.el);
          const give = ui.el("button", { type: "button", class: "small" }, "Give out");
          give.disabled = !recipients.length;
          give.addEventListener("click", async () => {
            try {
              if (by.value.trim().length < 2) throw new Error("Enter the name of the person who received the food.");
              await photos.send(s.listing_id);
              await ui.api(`/storage/${s.id}/distribute`, { method: "POST", body: JSON.stringify({ recipient_id: rec.value, quantity: Number(qty.value), received_by: by.value, code: proof.value() }) });
              celebrateDelivery(rec.value, `${s.food_type} (${Number(qty.value)} ${s.unit})`);
              await window.FRSFeedReload();
            } catch (e) { msg.textContent = e.message; msg.className = "msg err"; }
          });
          c.append(g, give);
        }
        const dis = ui.el("button", { type: "button", class: "small danger" }, "Dispose");
        dis.addEventListener("click", async () => {
          const reason = prompt("Why is this stock being disposed?");
          if (!reason) return;
          try { await ui.api(`/storage/${s.id}/dispose`, { method: "POST", body: JSON.stringify({ reason }) }); await window.FRSFeedReload(); }
          catch (e) { msg.textContent = e.message; msg.className = "msg err"; }
        });
        c.append(dis, msg);
        stock.append(c);
      }
    };
  });
})();
