// Host portal: the Overview page (first page after signing in). Key numbers, what needs attention,
// recent food and activity. Uses the same host API calls as the other pages.
(function () {
  const $ = (id) => document.getElementById(id);
  const ICON = {
    review: '<path d="M4 13.5 7 5h10l3 8.5V19a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 19z"/><path d="M4 13.5h4.5l1.5 2.5h4l1.5-2.5H20"/>',
    food: '<path d="M4 11h16a8 8 0 0 1-16 0z"/><path d="M9.5 7.5c0-1.5 1-1.5 1-3M13.5 7.5c0-1.5 1-1.5 1-3"/>',
    truck: '<path d="M2.5 6.5h11v10h-11z"/><path d="M13.5 10h4l3 3.2v3.3h-7"/><circle cx="6.5" cy="17.5" r="1.8"/><circle cx="16.8" cy="17.5" r="1.8"/>',
    done: '<circle cx="12" cy="12" r="8.5"/><path d="m8.3 12.3 2.5 2.5 5-5.2"/>',
    people: '<circle cx="9" cy="8.5" r="3.2"/><path d="M3 20c0-3.4 2.7-6 6-6s6 2.6 6 6"/><circle cx="17.2" cy="9.3" r="2.5"/><path d="M16 14.3c2.8-.4 5 1.8 5 4.7"/>',
    arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  };
  const svg = (k) => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${ICON[k]}</svg>`;
  const STATUS = { active: "Waiting for NGO", assigned: "NGO assigned", collected: "Collected", delivered: "Delivered",
                   stored: "Stored at NGO", rejected: "Rejected", disposed: "Disposed", cancelled: "Cancelled", expired: "Expired" };
  const EVENT = {
    "account.registered": "New account registered", "application.submitted": "Application submitted",
    "application.reviewed": "Application reviewed", "auth.login": "Signed in", "listing.created": "Food posted",
    "listing.assigned": "NGO accepted food", "listing.collected": "Food collected", "listing.delivered": "Food delivered",
    "auth.password_reset": "Password reset", "food.delivered": "Food delivered",
    "pickup.collected": "Pickup collected", "pickup.en_route": "NGO on the way", "listing.accepted": "NGO accepted food",
    "listing.notified": "NGO agents alerted", "availability.changed": "Availability changed",
  };
  const when = (iso) => {
    const s = Math.max(0, (Date.now() - new Date(iso)) / 1000);
    if (s < 60) return "just now";
    if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    return new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" });
  };

  // ---- charts
  const SAVED = ["delivered", "stored", "collected"], LOST = ["expired", "disposed", "rejected", "cancelled"];
  const SERIES = [["Saved", "#1a9e4a", (st) => SAVED.includes(st)], ["In progress", "#2a78c2", (st) => st === "active" || st === "assigned"],
                  ["Not saved", "#c9d1d9", (st) => LOST.includes(st)]];
  let trendChart = null;
  function drawTrend(listings) {
    const days = [...Array(14)].map((_, i) => { const d = new Date(); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() - 13 + i); return d; });
    const idx = (iso) => { const d = new Date(iso); d.setHours(0, 0, 0, 0); return days.findIndex((x) => +x === +d); };
    const data = SERIES.map(() => days.map(() => 0));
    let total = 0;
    for (const l of listings) {
      const i = idx(l.created_at);
      if (i < 0) continue;
      total++;
      SERIES.forEach(([, , test], k) => { if (test(l.status)) data[k][i]++; });
    }
    $("ov-trend-total").innerHTML = `<b>${total}</b><small>posts</small>`;
    const labels = days.map((d) => d.toLocaleDateString([], { day: "numeric", month: "short" }));
    $("ov-trend-table").textContent = labels.map((l, i) => `${l}: ${SERIES.map(([n], k) => `${n} ${data[k][i]}`).join(", ")}`).join("; ");
    if (!window.Chart) return;
    if (trendChart) trendChart.destroy();
    trendChart = new Chart($("ov-trend"), {
      type: "bar",
      data: { labels, datasets: SERIES.map(([label, color], k) => ({ label, data: data[k], backgroundColor: color, borderRadius: 4,
        borderSkipped: false, borderColor: "#fff", borderWidth: { top: 2 }, maxBarThickness: 26 })) },
      options: { responsive: true, maintainAspectRatio: false, animation: { duration: matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 700 },
        interaction: { mode: "index", intersect: false },
        plugins: { legend: { position: "bottom", labels: { boxWidth: 10, boxHeight: 10, useBorderRadius: true, borderRadius: 3, color: "#5f6b75", font: { size: 12 } } },
                   tooltip: { backgroundColor: "#123c5e", padding: 10, cornerRadius: 10, boxPadding: 4 } },
        scales: { x: { stacked: true, grid: { display: false }, ticks: { color: "#7b8794", font: { size: 11 }, maxRotation: 0, autoSkip: true, maxTicksLimit: 7 } },
                  y: { stacked: true, beginAtZero: true, ticks: { precision: 0, color: "#7b8794", font: { size: 11 } }, grid: { color: "#eef3f8" }, border: { display: false } } } },
    });
  }

  function drawStatus(ui, listings, go) {
    const box = $("ov-status");
    box.replaceChildren();
    const order = ["active", "assigned", "collected", "delivered", "stored", "expired", "rejected", "disposed", "cancelled"];
    const n = {};
    listings.forEach((l) => { n[l.status] = (n[l.status] || 0) + 1; });
    const rows = order.filter((k) => n[k]);
    if (!rows.length) { box.append(ui.el("p", { class: "empty" }, "No food posted yet.")); return; }
    const max = Math.max(...rows.map((k) => n[k]));
    for (const k of rows) {
      const r = ui.el("button", { type: "button", class: "st-row", title: `${STATUS[k] || k}: ${n[k]}` });
      r.innerHTML = `<span class="st-name"></span><span class="st-track"><span class="st-fill s-${k}"></span></span><b></b>`;
      r.querySelector(".st-name").textContent = STATUS[k] || k;
      r.querySelector(".st-fill").style.width = (100 * n[k] / max) + "%";
      r.querySelector("b").textContent = n[k];
      r.addEventListener("click", () => go(k === "assigned" || k === "collected" ? "map" : "listings"));
      box.append(r);
    }
    const saved = listings.filter((l) => SAVED.includes(l.status)).length;
    const closed = listings.filter((l) => SAVED.includes(l.status) || LOST.includes(l.status)).length;
    if (closed) box.append(ui.el("p", { class: "st-rate" }, `${Math.round(100 * saved / closed)}% of finished posts were saved`));
  }

  async function drawHealth(ui) {
    const box = $("ov-health"), badge = $("ov-health-badge");
    const [sys, ai] = await Promise.all([ui.api("/agent-system").catch(() => null), ui.api("/ai-coordinator").catch(() => null)]);
    const LABEL = { logistics: "Logistics agent", backup: "Backup agent", "ngo-agents": "NGO agents", "early-warning": "Early-warning agent", housekeeping: "Housekeeping" };
    const rows = [["Core and database", sys ? "ok" : "err", sys ? "Responding" : "Not reachable"]];
    for (const a of (sys ? sys.agents : [])) {
      const fresh = a.last_tick && Date.now() - new Date(a.last_tick) < 120000;
      rows.push([LABEL[a.name] || a.name, a.last_error ? "err" : fresh ? "ok" : "warn", a.last_error ? "Error" : a.last_tick ? "Ran " + when(a.last_tick) : "Not run yet"]);
    }
    rows.push(["AI coordinator", ai && ai.configured ? "ok" : "warn", ai && ai.configured ? `On · ${ai.model}` : "Off (rules only)"]);
    if (sys) {
      const hour = sys.messages.filter((m) => Date.now() - new Date(m.created_at) < 3600000).length;
      rows.push(["Agent messages", "ok", `${hour} in the last hour`]);
    }
    box.replaceChildren();
    for (const [name, st, note] of rows) {
      const r = ui.el("div", { class: "hl-row" });
      r.innerHTML = `<span class="hl-dot ${st}" aria-hidden="true"></span><span class="hl-name"></span><small></small>`;
      r.querySelector(".hl-name").textContent = name;
      r.querySelector("small").textContent = note;
      box.append(r);
    }
    const bad = rows.filter((r) => r[1] === "err").length, warn = rows.filter((r) => r[1] === "warn").length;
    badge.textContent = bad ? "Needs attention" : warn ? "Running, with notes" : "All systems running";
    badge.className = "health-badge " + (bad ? "err" : warn ? "warn" : "ok");
  }

  async function show(ui, go) {
    const box = $("tab-overview");
    if (!box.dataset.built) {
      box.dataset.built = "1";
      box.innerHTML = `
        <div class="kpis" id="ov-kpis"></div>
        <div class="ov-charts">
          <div class="panel ov-trend"><div class="panel-head"><div><h2>Food posted</h2><p class="note" style="margin:2px 0 0">Last 14 days, by outcome</p></div><div id="ov-trend-total" class="ov-big"></div></div>
            <div class="ov-chart"><canvas id="ov-trend" aria-label="Food posted per day for the last 14 days" role="img"></canvas></div><div id="ov-trend-table" class="sr-only"></div></div>
          <div class="panel"><div class="panel-head"><h2>Where the food is now</h2></div><div id="ov-status"></div></div>
          <div class="panel"><div class="panel-head"><h2>System health</h2><span id="ov-health-badge" class="health-badge"></span></div><div id="ov-health"></div></div>
        </div>
        <div class="ov-grid">
          <div class="panel"><div class="panel-head"><h2>Needs your attention</h2></div><div id="ov-attention"></div></div>
          <div class="panel"><div class="panel-head"><h2>Latest food</h2><button type="button" class="link-btn" data-go="listings">View all ${svg("arrow")}</button></div><div id="ov-food"></div></div>
          <div class="panel ov-wide"><div class="panel-head"><h2>Recent activity</h2><button type="button" class="link-btn" data-go="events">View all ${svg("arrow")}</button></div><div id="ov-activity"></div></div>
        </div>`;
      box.querySelectorAll("[data-go]").forEach((b) => b.addEventListener("click", () => go(b.dataset.go)));
    }
    let queue, listings, agents, accounts, events;
    try {
      [queue, listings, agents, accounts, events] = await Promise.all([
        ui.api("/review-queue?status=under_review"), ui.api("/listings"), ui.api("/ngo-directory"),
        ui.api("/accounts"), ui.api("/events?limit=8")]);
    } catch (e) { $("ov-kpis").textContent = e.message; return; }
    drawTrend(listings);
    drawStatus(ui, listings, go);
    drawHealth(ui);

    const open = listings.filter((l) => l.status === "active").length;
    const moving = listings.filter((l) => l.status === "assigned" || l.status === "collected").length;
    const done = listings.filter((l) => l.status === "delivered" || l.status === "stored").length;
    const meals = listings.filter((l) => (l.status === "delivered" || l.status === "stored") && l.unit === "portions")
      .reduce((n, l) => n + (Number(l.quantity) || 0), 0);
    const available = agents.filter((r) => r.account.badges && r.account.badges.availability
      && r.account.badges.availability.label === "Available").length;

    const kpis = [
      ["review", "Waiting for review", queue.length, queue.length ? "applications" : "all caught up", "queue", "c-amber"],
      ["food", "Open food", open, "waiting for an NGO", "listings", "c-orange"],
      ["truck", "On the way", moving, "pickups in progress", "map", "c-blue"],
      ["done", "Delivered or stored", done, `${meals.toLocaleString("en-IN")} portions so far`, "listings", "c-green"],
      ["people", "NGO agents available", available, `of ${agents.length} agents`, "agents", "c-teal"],
    ];
    const k = $("ov-kpis");
    k.replaceChildren();
    for (const [ic, label, value, note, target, cls] of kpis) {
      const card = ui.el("button", { type: "button", class: "kpi " + cls });
      card.innerHTML = `<span class="kpi-ic">${svg(ic)}</span><span class="kpi-label"></span><b class="kpi-value"></b><small class="kpi-note"></small>`;
      card.querySelector(".kpi-label").textContent = label;
      card.querySelector(".kpi-value").textContent = value.toLocaleString("en-IN");
      card.querySelector(".kpi-note").textContent = note;
      card.addEventListener("click", () => go(target));
      k.append(card);
    }

    // needs attention: applications to review + food nobody has taken yet
    const att = $("ov-attention");
    att.replaceChildren();
    const items = [
      ...queue.slice(0, 4).map((a) => ({ t: a.account ? a.account.display_name : (a.display_name || "Application"),
        d: `${(a.account ? a.account.role : a.role) === "ngo" ? "NGO" : "Restaurant"} application`, go: "queue" })),
      ...listings.filter((l) => l.status === "active").slice(0, 4).map((l) => ({
        t: l.food_type, d: `${l.quantity} ${l.unit} at ${l.restaurant.name} - no NGO yet`, go: "map" })),
    ];
    if (!items.length) att.append(ui.el("p", { class: "empty" }, "Nothing needs you right now."));
    for (const it of items) {
      const row = ui.el("button", { type: "button", class: "ov-row" });
      row.innerHTML = `<span class="dot"></span><span class="ov-row-text"><b></b><small></small></span>${svg("arrow")}`;
      row.querySelector("b").textContent = it.t;
      row.querySelector("small").textContent = it.d;
      row.addEventListener("click", () => go(it.go));
      att.append(row);
    }

    // latest food
    const food = $("ov-food");
    food.replaceChildren();
    if (!listings.length) food.append(ui.el("p", { class: "empty" }, "No food has been posted yet."));
    for (const l of listings.slice(0, 5)) {
      const row = ui.el("div", { class: "ov-row static" });
      row.innerHTML = `<span class="ov-row-text"><b></b><small></small></span><span class="status ${l.status}"></span>`;
      row.querySelector("b").textContent = l.food_type;
      row.querySelector("small").textContent = `${l.restaurant.name} · ${l.quantity} ${l.unit} · ${when(l.created_at)}`;
      row.querySelector(".status").textContent = STATUS[l.status] || l.status;
      food.append(row);
    }

    // recent activity
    const names = Object.fromEntries(accounts.map((a) => [a.id, a.display_name]));
    const act = $("ov-activity");
    act.replaceChildren();
    if (!events.length) act.append(ui.el("p", { class: "empty" }, "No activity yet."));
    const ul = ui.el("ul", { class: "timeline-list" });
    for (const ev of events) {
      const li = ui.el("li");
      li.innerHTML = `<span class="tl-dot"></span><span class="ov-row-text"><b></b><small></small></span><time></time>`;
      li.querySelector("b").textContent = EVENT[ev.type] || (ev.type.split(".").pop().replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()));
      li.querySelector("small").textContent = names[ev.subject_id] || (ev.portal ? ev.portal + " portal" : "");
      li.querySelector("time").textContent = when(ev.created_at);
      ul.append(li);
    }
    act.append(ul);
  }

  window.FRSOverview = { show };
})();
