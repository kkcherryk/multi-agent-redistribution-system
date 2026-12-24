// NGO portal, Phase 3: nearby food alerts, accept, and my pickups (Module 7, ride-hailing style).
(function () {
  window.PORTAL.extras = window.PORTAL.extras || [];
  let timer = null;
  const fmt = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const LABEL = { veg: "Veg", non_veg: "Non-veg", mixed: "Mixed" };

  function timeLeft(iso) {
    const mins = Math.round((new Date(iso) - Date.now()) / 60000);
    if (mins <= 0) return "expiring now";
    return mins < 60 ? `${mins} min left` : `${Math.floor(mins / 60)} h ${mins % 60} min left`;
  }

  function mapLink(ui, lat, lon, text) {
    return ui.el("a", { href: `https://www.openstreetmap.org/?mlat=${lat}&mlon=${lon}#map=17/${lat}/${lon}`,
                        target: "_blank", rel: "noopener" }, text);
  }

  // "How many meals do you need today?" - moves this NGO up or down the recommendations
  function needsPanel(ui) {
    const panel = ui.el("div", { class: "panel" });
    const form = ui.el("form", { class: "row" });
    const num = ui.el("input", { id: "meals-needed", type: "number", min: "0", max: "5000", step: "1", inputmode: "numeric", required: "", style: "width:130px" });
    const save = ui.el("button", { type: "submit", class: "primary", style: "width:auto;margin-top:0" }, "Save");
    const state = ui.el("p", { class: "note", role: "status" });
    form.append(num, save);
    panel.append(ui.el("h2", {}, "Meals needed today"),
      ui.el("label", { for: "meals-needed" }, "How many meals do you need today? Enter 0 if you have enough."), form, state);
    const draw = (n) => {
      state.className = "note";
      if (n.needed === null) { state.textContent = "Not set for today."; return; }
      num.value = n.needed;
      state.textContent = `Collected today: ${n.collected}. Still needed: ${n.left}.`;
    };
    const fail = (e) => { state.textContent = e.message; state.className = "msg err"; };
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      try { draw(await ui.api("/needs", { method: "PUT", body: JSON.stringify({ meals: Number(num.value) }) })); } catch (err) { fail(err); }
    });
    ui.api("/needs").then(draw).catch(fail);
    return panel;
  }

  window.PORTAL.extras.push((acc, ui) => {
    const root = document.getElementById("food");
    root.replaceChildren();
    if (acc.status !== "verified") return;  // only verified NGO agents see food (Module 7)

    const pickPanel = ui.el("div", { class: "panel" });
    pickPanel.append(ui.el("h2", {}, "My pickups"));
    const picks = ui.el("div");
    pickPanel.append(picks);

    const feedPanel = ui.el("div", { class: "panel" });
    const title = ui.el("h2", {}, "Nearby food");
    const sub = ui.el("p", { class: "note" });
    const feed = ui.el("div");
    feedPanel.append(title, sub, feed);
    root.append(needsPanel(ui), pickPanel, feedPanel);

    let busy = false, live = [];                     // live: ids of the pickups on the page that are in progress
    const inProgress = (rows) => rows.filter((m) => window.FRSPickups.busyStatuses.includes(m.status)).map((m) => m.id);
    // full=true also redraws pickups, storage and recipients (after an action or on first load); the 15-second
    // timer only refreshes the nearby-food list so it never wipes a form the agent is filling in.
    async function load(full = true) {
      const data = await ui.api("/feed");
      if (full) {
        const [mine, stock] = await Promise.all([ui.api("/pickups"), ui.api("/storage"),
                                                 window.FRSPickups.refreshRecipients(ui)]);
        live = inProgress(mine);
        busy = live.length > 0;                      // delivering: only food on the way
        window.FRSPickups.render(ui, picks, mine, () => load(true), mapLink);
        if (window.FRSStorageRender) window.FRSStorageRender(stock);
      } else if (busy) {
        const mine = await ui.api("/pickups"), now = inProgress(mine);
        const typing = picks.contains(document.activeElement) && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
        if (!typing && live.some((id) => !now.includes(id))) return load(true);  // a pickup ended: take it off the page
        window.FRSContact.refresh(mine);             // new chat messages
      }
      const available = acc.badges && acc.badges.availability && acc.badges.availability.label === "Available";
      sub.textContent = data.id_blocked ? "No pickups for now: " + data.id_blocked + "." : (busy ? "" : `Food within ${data.radius_km} km of your NGO, nearest first. `) +
        (!available ? "You are Unavailable - switch to Available below to accept pickups."
          : busy ? "You are delivering, so only food within 1 km and about 5 minutes of where you are now is shown - you can take it on the way."
          : "Updates every 15 seconds.");

      const fresh = data.listings.filter((x) => x.new).length;
      title.textContent = fresh ? `Nearby food (${fresh} new)` : "Nearby food";
      feed.replaceChildren();
      if (!data.listings.length && !data.id_blocked) feed.append(ui.el("p", { class: "note" }, busy ? "No food on your way right now." : "No food waiting nearby right now."));
      for (const it of data.listings) {
        const card = ui.el("div", { class: "listing" });
        card.append(ui.el("img", { src: `/api/listings/${it.id}/photo`, alt: it.food_type }));
        const b = ui.el("div");
        const h = ui.el("h3");
        if (it.new) h.append(ui.el("span", { class: "pill new" }, "NEW"));
        if (it.on_the_way) h.append(ui.el("span", { class: "pill recommended" }, "On your way"));
        if (it.recommended) h.append(ui.el("span", { class: "pill recommended", title: it.recommended.reason },
          `★ Recommended for you · ~${Math.round(it.recommended.eta_minutes)} min`));
        h.append(`${it.food_type} - ${it.quantity} ${it.unit}`);
        b.append(h);
        b.append(ui.el("span", { class: "pill " + it.dietary }, LABEL[it.dietary]), ui.el("span", { class: "pill" }, it.condition),
                 ui.el("span", { class: "pill" }, `${it.distance_km} km`), ui.el("span", { class: "pill" }, timeLeft(it.expires_at)));
        const meta = ui.el("div", { class: "meta" });
        meta.append(`${it.restaurant.name}, ${it.restaurant.address} (`, mapLink(ui, it.latitude, it.longitude, "map"), ")");
        b.append(meta);
        if (it.description) b.append(ui.el("div", { class: "meta" }, it.description));
        const btn = ui.el("button", { type: "button", class: "primary", style: "width:auto" }, "Accept pickup");
        btn.disabled = !available || (busy && !it.on_the_way);
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          try { await ui.api(`/listings/${it.id}/accept`, { method: "POST" }); }
          catch (err) { alert(err.message); }  // e.g. another agent accepted first
          await load().catch(() => {});
        });
        b.append(btn);
        card.append(b);
        feed.append(card);
      }
    }
    window.FRSFeedReload = () => load(true);
    window.addEventListener("frs-pickup-ended", () => load(false).catch(() => {}));
    load().catch((e) => feed.replaceChildren(ui.el("p", { class: "msg err" }, e.message)));
    clearInterval(timer);
    timer = setInterval(() => load(false).catch(() => {}), 15000);
  });
})();
