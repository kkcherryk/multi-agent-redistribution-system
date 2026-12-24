// Host portal: the Agent network page. A live map of the agents and the messages between them, each negotiation
// round drawn step by step with the bids' scores, the food at risk, and the full message log.
(function () {
  const $ = (id) => document.getElementById(id);
  const NS = "http://www.w3.org/2000/svg";
  const fmt = (iso) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : "-");
  const ago = (iso) => {
    if (!iso) return "never";
    const s = Math.max(0, (Date.now() - new Date(iso)) / 1000);
    if (s < 60) return Math.round(s) + " s ago";
    if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    return fmt(iso);
  };
  const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const STAGE = { widened: "Wider alert sent", backup_requested: "Backup collector asked", needs_host: "Needs host attention",
                  resolved: "Resolved" };
  const TOPIC = {
    food_posted: () => "Food posted - start a negotiation round",
    call_for_proposals: () => "Call for proposals",
    propose: (p) => `Bid: ~${Math.round(p.eta_minutes)} min, trust ${Math.round(p.trust)}`,
    refuse: (p) => `No bid: ${p.reason}`,
    award: (p) => `Recommended #${p.rank} (~${Math.round(p.eta_minutes)} min)`,
    negotiation_round: (p) => `Round result: ${(p.bids || []).length} bid(s)` + ((p.refusals || []).length ? `, ${p.refusals.length} declined` : ""),
    collectors_ranked: (p) => `Ranked collectors: ${(p.ranking || []).map((r) => `${r.name} ~${Math.round(r.eta_minutes)} min`).join(", ") || "none available"}`,
    recommended_pickup: (p) => `Recommended to an agent (rank ${p.rank}, ~${Math.round(p.eta_minutes)} min)`,
    food_at_risk: (p) => `Food at risk (${(p.reasons || []).join("; ")}) - alerted ${p.newly_alerted} more within ${p.radius_km} km`,
    rank_backup: () => "Rank backup collectors",
    backup_request: (p) => `Backup collection offered (~${Math.round(p.eta_minutes)} min away)`,
    backup_requested: (p) => `Backup collector asked: ${p.reason}`,
    backup_timed_out: () => "Backup collector did not answer in time",
    backup_accepted: () => "Backup collector accepted",
    needs_host_attention: (p) => `Needs host attention: ${p.reason}`,
    escalation_resolved: (p) => `Escalation closed (food is now ${p.outcome})`,
    ai_suggestion: (p) => `AI suggestion: ${String(p.action || "").replace(/_/g, " ")}`,
  };
  const text = (m) => (TOPIC[m.topic] || (() => m.topic.replace(/_/g, " ")))(m.payload || {});

  // ---- the network: fixed places so the picture reads the same every time
  const NODES = {
    restaurant: { x: 120, y: 190, label: "Restaurant agents", sub: "post food", c: "#c4620a",
                  ic: '<path d="M4 11h16a8 8 0 0 1-16 0z"/><path d="M9.5 7.5c0-1.5 1-1.5 1-3M13.5 7.5c0-1.5 1-1.5 1-3"/>' },
    logistics:  { x: 480, y: 190, label: "Logistics agent", sub: "matches and routes", c: "#1d5f96", hub: true,
                  ic: '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8.5 6H15a3 3 0 0 1 0 6H9a3 3 0 0 0 0 6h6.5"/>' },
    ngo:        { x: 840, y: 105, label: "NGO agents", sub: "bid for food", c: "#1a7f37",
                  ic: '<circle cx="9" cy="8.5" r="3.2"/><path d="M3 20c0-3.4 2.7-6 6-6s6 2.6 6 6"/><circle cx="17.2" cy="9.3" r="2.5"/><path d="M16 14.3c2.8-.4 5 1.8 5 4.7"/>' },
    backup:     { x: 840, y: 285, label: "Backup agent", sub: "rescues food at risk", c: "#8250df",
                  ic: '<path d="M12 3 4.5 6v5.5c0 4.6 3.2 8.2 7.5 9.5 4.3-1.3 7.5-4.9 7.5-9.5V6z"/><path d="m9 12 2.2 2.2L15.5 10"/>' },
    host:       { x: 480, y: 378, label: "Host", sub: "you approve", c: "#4a5763",
                  ic: '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c0-3.9 3.1-7 7-7s7 3.1 7 7"/>' },
    ai:         { x: 480, y: 45, label: "AI coordinator", sub: "LangGraph + Groq", c: "#b0479a",
                  ic: '<rect x="6" y="6" width="12" height="12" rx="2.5"/><path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/><path d="M10 10h4v4h-4z"/>' },
  };
  const EDGES = [["restaurant", "logistics"], ["logistics", "ngo"], ["logistics", "host"], ["backup", "logistics"],
                 ["backup", "ngo"], ["backup", "host"], ["ai", "host"], ["ai", "logistics"]];
  const RUNTIME = { logistics: "logistics", backup: "backup", ngo: "ngo-agents" };
  const nodeOf = (x) => {
    if (!x) return null;
    if (x === "host") return "host";
    if (x === "logistics") return "logistics";
    if (x === "backup") return "backup";
    if (x === "ai-coordinator") return "ai";
    if (x.startsWith("restaurant-agent:")) return "restaurant";
    if (x.startsWith("ngo-agent:") || x === "ngo-agents" || x === "broadcast" || /^[0-9a-f]{32}$/.test(x)) return "ngo";
    return null;
  };
  const key = (a, b) => [a, b].sort().join("|");

  let ui, data = null, names = {}, food = {}, replayTimer = null, selected = null;

  function svgEl(tag, attrs, parent) {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
    if (parent) parent.append(n);
    return n;
  }

  function edgePath(a, b) {
    const A = NODES[a], B = NODES[b];
    const mx = (A.x + B.x) / 2, my = (A.y + B.y) / 2;
    const dx = B.x - A.x, dy = B.y - A.y, len = Math.hypot(dx, dy) || 1;
    const bend = a === "ai" && b === "host" ? 0 : 0.12 * len;  // the AI-host line runs straight past the hub
    const cx = mx - (dy / len) * bend, cy = my + (dx / len) * bend;
    return a === "ai" && b === "host"
      ? `M${A.x - 28},${A.y + 18} C${A.x - 215},${A.y + 95} ${B.x - 215},${B.y - 95} ${B.x - 28},${B.y - 18}`
      : `M${A.x},${A.y} Q${cx},${cy} ${B.x},${B.y}`;
  }

  function drawNetwork() {
    const box = $("agent-net");
    box.replaceChildren();
    const counts = {}, perNode = {};
    for (const m of data.messages) {
      const a = nodeOf(m.sender), b = nodeOf(m.recipient);
      if (!a || !b || a === b) continue;
      counts[key(a, b)] = (counts[key(a, b)] || 0) + 1;
      perNode[a] = (perNode[a] || 0) + 1;
    }
    const max = Math.max(1, ...Object.values(counts));
    const svg = svgEl("svg", { viewBox: "0 0 960 462", class: "net-svg", role: "img",
      "aria-label": "Agent network: restaurant agents, logistics agent, NGO agents, backup agent, AI coordinator and host, with the number of messages between them" });
    box.append(svg);
    const defs = svgEl("defs", {}, svg);
    const glow = svgEl("filter", { id: "net-glow", x: "-50%", y: "-50%", width: "200%", height: "200%" }, defs);
    svgEl("feGaussianBlur", { stdDeviation: 4, result: "b" }, glow);
    const merge = svgEl("feMerge", {}, glow);
    svgEl("feMergeNode", { in: "b" }, merge); svgEl("feMergeNode", { in: "SourceGraphic" }, merge);
    const gEdges = svgEl("g", {}, svg), gDots = svgEl("g", { filter: "url(#net-glow)" }, svg), gNodes = svgEl("g", {}, svg);
    box._paths = {};
    for (const [a, b] of EDGES) {
      const n = counts[key(a, b)] || 0;
      const d = edgePath(a, b);
      svgEl("path", { d, class: "net-edge-bg" }, gEdges);
      const p = svgEl("path", { d, class: "net-edge" + (n ? " live" : ""), "stroke-width": n ? 1.5 + 3.5 * (n / max) : 1.2 }, gEdges);
      box._paths[key(a, b)] = { el: p, from: a };
      if (n) {
        const t = svgEl("g", { class: "net-count" }, gEdges);
        t.dataset.edge = key(a, b);
        svgEl("rect", { rx: 9, height: 18 }, t);
        const tx = svgEl("text", { "text-anchor": "middle", y: 13 }, t);
        tx.textContent = n;
      }
    }
    for (const [k, N] of Object.entries(NODES)) {
      const g = svgEl("g", { class: "net-node" + (N.hub ? " hub" : ""), transform: `translate(${N.x},${N.y})`, tabindex: "0",
                             role: "button", "aria-label": `${N.label}: ${perNode[k] || 0} messages sent. Show its messages` }, gNodes);
      g.style.setProperty("--c", N.c);
      const r = N.hub ? 38 : 31;
      svgEl("circle", { r: r + 7, class: "net-halo" }, g);
      svgEl("circle", { r, class: "net-disc" }, g);
      const ic = svgEl("g", { transform: `translate(-13,-13) scale(${26 / 24})`, class: "net-ic" }, g);
      ic.innerHTML = N.ic;
      const label = svgEl("text", { y: r + 22, "text-anchor": "middle", class: "net-label" }, g);
      label.textContent = N.label;
      const sub = svgEl("text", { y: r + 38, "text-anchor": "middle", class: "net-sub" }, g);
      sub.textContent = N.sub;
      const rt = data.agents.find((a) => a.name === RUNTIME[k]);
      if (rt) {
        const fresh = rt.last_tick && Date.now() - new Date(rt.last_tick) < 120000 && !rt.last_error;
        svgEl("circle", { cx: r * 0.72, cy: -r * 0.72, r: 7, class: "net-state " + (rt.last_error ? "err" : fresh ? "ok" : "idle") }, g)
          .append(Object.assign(document.createElementNS(NS, "title"), { textContent: rt.last_error ? "Error: " + rt.last_error : "Last run " + ago(rt.last_tick) }));
      }
      const pick = () => { $("log-filter").value = k; drawLog(); $("agent-log").scrollIntoView({ behavior: calm() ? "auto" : "smooth", block: "nearest" }); };
      g.addEventListener("click", pick);
      g.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
    }
    // message counts sit on the middle of each line
    gEdges.querySelectorAll(".net-count").forEach((t) => {
      const p = box._paths[t.dataset.edge].el, L = p.getTotalLength(), pt = p.getPointAtLength(L * (t.dataset.edge === "host|logistics" ? 0.62 : 0.5));
      const w = 12 + 7 * t.querySelector("text").textContent.length;
      t.querySelector("rect").setAttribute("width", w);
      t.querySelector("rect").setAttribute("x", -w / 2);
      t.setAttribute("transform", `translate(${pt.x},${pt.y - 9})`);
    });
    const ticker = ui.el("div", { class: "net-ticker", "aria-live": "polite" });
    box.append(ticker);
    box._dots = gDots;
    box._ticker = ticker;
    ticker.textContent = "Starting...";
  }

  // A food round as it normally flows, shown (and labelled as an example) when there are no recent messages.
  const FLOW = [
    ["restaurant", "logistics", "Food posted - start a negotiation round"], ["logistics", "ngo", "Call for proposals"],
    ["ngo", "logistics", "Bids: travel time and trust"], ["logistics", "ngo", "Recommended #1"],
    ["logistics", "host", "Round result"], ["ai", "logistics", "AI checks food still waiting"], ["ai", "host", "AI suggestion for you to approve"],
    ["backup", "logistics", "Food at risk: rank backup collectors"], ["backup", "ngo", "Backup collection offered"], ["backup", "host", "Backup collector asked"],
  ];

  function flowDot(box, p, forward, dur) {
    const L = p.getTotalLength(), dots = [];
    for (let k = 0; k < 5; k++) {  // a bright head with a fading tail
      const d = svgEl("circle", { r: k ? 5.5 - k : 7, class: "net-dot" + (k ? " tail" : ""), "fill-opacity": k ? 0.55 - k * 0.1 : 1 }, box._dots);
      dots.push(d);
    }
    const t0 = performance.now();
    const frame = (now) => {
      const t = Math.min(1, (now - t0) / dur);
      dots.forEach((d, k) => {
        const tt = Math.max(0, t - k * 0.045), e = tt < .5 ? 2 * tt * tt : 1 - Math.pow(-2 * tt + 2, 2) / 2;
        const pt = p.getPointAtLength((forward ? e : 1 - e) * L);
        d.setAttribute("cx", pt.x); d.setAttribute("cy", pt.y);
      });
      if (t < 1 + 0.2) requestAnimationFrame(frame); else dots.forEach((d) => d.remove());
    };
    requestAnimationFrame(frame);
  }

  // plays the real messages (newest 24, oldest first) in a loop; with none, the example flow
  function replay() {
    clearTimeout(replayTimer);
    const box = $("agent-net");
    if (!box._paths || !data) return;
    const real = data.messages.slice(0, 24).reverse().map((m) => [nodeOf(m.sender), nodeOf(m.recipient), text(m)])
      .filter(([a, b]) => a && b && a !== b && box._paths[key(a, b)]);
    const example = !real.length;
    const list = example ? FLOW : real;
    const nodes = box.querySelectorAll(".net-node"), order = Object.keys(NODES);
    let i = 0;
    const step = () => {
      if (!box.isConnected) return;
      if (document.hidden || !box.offsetParent) { replayTimer = setTimeout(step, 1000); return; }  // paused while not on screen
      if (i >= list.length) { i = 0; replayTimer = setTimeout(step, 3000); nodes.forEach((n) => n.classList.remove("pulse", "recv")); return; }
      const [a, b, label] = list[i];
      const info = box._paths[key(a, b)];
      box._ticker.innerHTML = `${example ? '<span class="tk-tag">Example flow</span>' : '<span class="tk-tag live">Live</span>'}<b></b> <span class="arrow">→</span> <b></b><span class="tk-text"></span>`;
      const [s1, s2] = box._ticker.querySelectorAll("b");
      s1.textContent = NODES[a].label; s2.textContent = NODES[b].label;
      box._ticker.querySelector(".tk-text").textContent = " · " + label;
      nodes.forEach((n) => n.classList.remove("pulse", "recv"));
      nodes[order.indexOf(a)].classList.add("pulse");
      const dur = 1700;
      if (!calm()) {
        info.el.classList.remove("lit"); void info.el.getBBox(); info.el.classList.add("lit");
        flowDot(box, info.el, info.from === a, dur);
        setTimeout(() => { nodes[order.indexOf(b)].classList.add("recv"); }, dur - 200);
        setTimeout(() => info.el.classList.remove("lit"), dur + 900);
      } else nodes[order.indexOf(b)].classList.add("recv");
      i++;
      replayTimer = setTimeout(step, dur + 900);
    };
    step();
  }

  function drawCards() {
    const box = $("agents-status");
    box.replaceChildren();
    const LABEL = { logistics: "Logistics agent", backup: "Backup collection agent", "ngo-agents": "NGO agents", "early-warning": "Early-warning agent", housekeeping: "Housekeeping" };
    for (const a of data.agents) {
      const fresh = a.last_tick && Date.now() - new Date(a.last_tick) < 120000;
      const c = ui.el("div", { class: "agent-card" });
      c.innerHTML = `<div class="ac-head"><b></b><span class="ac-state"></span></div><p></p><small></small>`;
      c.querySelector("b").textContent = LABEL[a.name] || a.name;
      const st = c.querySelector(".ac-state");
      st.textContent = a.last_error ? "Error" : fresh ? "Running" : "Idle";
      st.className = "ac-state " + (a.last_error ? "err" : fresh ? "ok" : "idle");
      c.querySelector("p").textContent = a.description;
      c.querySelector("small").textContent = "Last run " + ago(a.last_tick) + (a.last_error ? " · " + a.last_error : "");
      box.append(c);
    }
    box.append(ui.el("p", { class: "note ac-foot" }, `${data.backup_volunteers} NGO${data.backup_volunteers === 1 ? "" : "s"} offer backup collections.`));
  }

  // ---- negotiation rounds, one food at a time
  function rounds() {
    const by = new Map();
    for (const m of data.messages) {
      if (!m.listing_id) continue;
      if (!by.has(m.listing_id)) by.set(m.listing_id, []);
      by.get(m.listing_id).push(m);
    }
    return [...by.entries()].map(([id, ms]) => {
      ms = ms.slice().sort((x, y) => x.id - y.id);
      const round = [...ms].reverse().find((m) => m.topic === "negotiation_round");
      return { id, ms, round, last: ms[ms.length - 1].created_at };
    });
  }

  function drawNegotiations() {
    const list = $("nego-list"), view = $("nego-view");
    const all = rounds();
    list.replaceChildren();
    if (!all.length) {
      view.replaceChildren(ui.el("p", { class: "empty" }, "No negotiation rounds yet. When a restaurant posts food, the round appears here."));
      return;
    }
    if (!selected || !all.some((r) => r.id === selected)) selected = all[0].id;
    for (const r of all) {
      const f = food[r.id];
      const bids = r.round ? (r.round.payload.bids || []).length : 0;
      const b = ui.el("button", { type: "button", class: "nego-item" + (r.id === selected ? " active" : ""), role: "option",
                                  "aria-selected": String(r.id === selected) });
      b.innerHTML = `<b></b><small></small><span class="nego-bids"></span>`;
      b.querySelector("b").textContent = f ? f.food_type : "Food " + r.id.slice(0, 6);
      b.querySelector("small").textContent = (f ? f.restaurant.name + " · " : "") + ago(r.last);
      b.querySelector(".nego-bids").textContent = bids + (bids === 1 ? " bid" : " bids");
      b.addEventListener("click", () => { selected = r.id; drawNegotiations(); });
      list.append(b);
    }
    drawRound(all.find((r) => r.id === selected));
  }

  function drawRound(r) {
    const view = $("nego-view");
    view.replaceChildren();
    const f = food[r.id];
    const head = ui.el("div", { class: "nego-head" });
    head.innerHTML = `<div><h3></h3><small></small></div>`;
    head.querySelector("h3").textContent = f ? `${f.food_type} · ${f.quantity} ${f.unit}` : "Food " + r.id.slice(0, 6);
    head.querySelector("small").textContent = f ? `${f.restaurant.name} · posted ${ago(f.created_at)}` : "";
    if (f) head.append(ui.statusChip ? ui.statusChip(f.status) : ui.el("span", {}, f.status));
    view.append(head);

    // bids: stacked bars, lower is better
    const bids = r.round ? (r.round.payload.bids || []).slice().sort((x, y) => x.score - y.score) : [];
    (r.round ? r.round.payload.bids || [] : []).forEach((b) => { names[b.agent_id] = b.name; });
    if (bids.length) {
      const sec = ui.el("div", { class: "bids" });
      sec.append(ui.el("h4", {}, "Bids (lower score wins)"));
      const legend = ui.el("div", { class: "bid-legend" });
      legend.innerHTML = `<span><i class="s-eta"></i>Travel minutes</span><span><i class="s-trust"></i>Trust penalty</span><span><i class="s-fair"></i>Fairness penalty</span>`;
      sec.append(legend);
      const max = Math.max(...bids.map((b) => b.score), 1);
      bids.forEach((b, i) => {
        const row = ui.el("div", { class: "bid-row" + (i === 0 ? " win" : "") });
        row.innerHTML = `<span class="bid-name"><b></b><small></small></span><span class="bid-track"></span><span class="bid-score"></span>`;
        row.querySelector("b").textContent = b.name;
        row.querySelector("small").textContent = i === 0 ? "Recommended #1" : `#${i + 1}` + ` · trust ${Math.round(b.trust)}`;
        const track = row.querySelector(".bid-track");
        for (const [cls, v, label] of [["s-eta", b.eta, "Travel"], ["s-trust", b.trust_penalty, "Trust penalty"], ["s-fair", b.fairness_penalty, "Fairness penalty"]]) {
          if (!v) continue;
          const seg = ui.el("span", { class: "seg " + cls, title: `${label}: ${v}` });
          seg.style.width = (100 * v / max) + "%";
          track.append(seg);
        }
        row.querySelector(".bid-score").textContent = b.score;
        row.title = `${b.name}: ${b.eta} travel + ${b.trust_penalty} trust + ${b.fairness_penalty} fairness = ${b.score}`;
        sec.append(row);
      });
      const refusals = r.round.payload.refusals || [];
      if (refusals.length) sec.append(ui.el("p", { class: "note" }, `${refusals.length} NGO agent${refusals.length === 1 ? "" : "s"} declined to bid: ` +
        refusals.map((x) => x.reason || "no reason").join("; ")));
      view.append(sec);
    }

    // sequence diagram of the conversation
    const LANES = ["restaurant", "logistics", "ngo", "backup", "host"];
    const used = LANES.filter((k) => r.ms.some((m) => nodeOf(m.sender) === k || nodeOf(m.recipient) === k));
    const lanes = used.length >= 2 ? used : ["restaurant", "logistics", "ngo", "host"];
    const ms = r.ms.filter((m) => lanes.includes(nodeOf(m.sender)) && lanes.includes(nodeOf(m.recipient))).slice(-14);
    const W = 720, padX = 70, gap = (W - 2 * padX) / (lanes.length - 1), rowH = 40, top = 54, H = top + ms.length * rowH + 20;
    const X = (k) => padX + lanes.indexOf(k) * gap;
    const seq = ui.el("div", { class: "seq" });
    seq.append(ui.el("h4", {}, "Conversation, step by step"));
    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "seq-svg", role: "img", "aria-label": "Sequence of agent messages for this food" });
    const defs = svgEl("defs", {}, svg);
    const mk = svgEl("marker", { id: "seq-arrow", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" }, defs);
    svgEl("path", { d: "M0,0 L10,5 L0,10 z", class: "seq-head" }, mk);
    for (const k of lanes) {
      svgEl("line", { x1: X(k), x2: X(k), y1: 38, y2: H - 6, class: "seq-life" }, svg);
      const g = svgEl("g", { transform: `translate(${X(k)},20)` }, svg);
      svgEl("rect", { x: -62, y: -16, width: 124, height: 30, rx: 15, class: "seq-actor" }, g).style.setProperty("--c", NODES[k].c);
      const t = svgEl("text", { "text-anchor": "middle", y: 4, class: "seq-actor-t" }, g);
      t.textContent = NODES[k].label.replace(" agents", "s").replace(" agent", "");
    }
    ms.forEach((m, i) => {
      const a = nodeOf(m.sender), b = nodeOf(m.recipient), y = top + i * rowH + 18;
      const g = svgEl("g", { class: "seq-msg", style: `--i:${i}` }, svg);
      g.style.setProperty("--c", NODES[a].c);
      const x1 = X(a), x2 = X(b), dir = x2 > x1 ? 1 : -1;
      svgEl("line", { x1: x1 + dir * 4, x2: x2 - dir * 4, y1: y, y2: y, "marker-end": "url(#seq-arrow)", class: "seq-line" }, g);
      let label = text(m);
      const who = m.topic === "propose" || m.topic === "refuse" ? names[m.sender.replace("ngo-agent:", "")]
                : m.topic === "award" || m.topic === "call_for_proposals" ? names[m.recipient.replace("ngo-agent:", "")] : null;
      if (who) label = who + ": " + label;
      const maxChars = Math.floor(Math.abs(x2 - x1) / 6.4);
      if (label.length > maxChars) label = label.slice(0, maxChars - 1) + "…";
      const t = svgEl("text", { x: (x1 + x2) / 2, y: y - 7, "text-anchor": "middle", class: "seq-t" }, g);
      t.textContent = label;
      svgEl("title", {}, g).textContent = `${fmt(m.created_at)} · ${NODES[a].label} → ${NODES[b].label}: ${text(m)}`;
    });
    seq.append(svg);
    view.append(seq);
  }

  // ---- message log
  function drawLog() {
    const log = $("agent-log"), only = $("log-filter").value;
    log.replaceChildren();
    const rows = data.messages.filter((m) => !only || nodeOf(m.sender) === only || nodeOf(m.recipient) === only);
    for (const m of rows) {
      const a = nodeOf(m.sender), b = nodeOf(m.recipient);
      const row = ui.el("div", { class: "log-row" });
      row.innerHTML = `<time></time><span class="chip-a"></span><span class="arrow" aria-hidden="true">→</span><span class="chip-a"></span><span class="log-text"></span>`;
      row.querySelector("time").textContent = fmt(m.created_at);
      const [c1, c2] = row.querySelectorAll(".chip-a");
      c1.textContent = a ? NODES[a].label : m.sender; c2.textContent = b ? NODES[b].label : m.recipient;
      if (a) c1.style.setProperty("--c", NODES[a].c);
      if (b) c2.style.setProperty("--c", NODES[b].c);
      row.querySelector(".log-text").textContent = text(m);
      log.append(row);
    }
    if (!rows.length) log.append(ui.el("p", { class: "empty" }, "No messages yet."));
  }

  function drawEscalations() {
    const tb = $("escalations");
    tb.replaceChildren();
    const td = (content) => { const c = ui.el("td"); if (content instanceof Node) c.append(content); else c.textContent = content ?? "-"; return c; };
    for (const e of data.escalations) {
      const tr = ui.el("tr");
      const reqs = e.backup_requests.map((q) => `${q.volunteer}: ${q.status}`).join(", ") || "-";
      tr.append(td(fmt(e.updated_at)), td(e.restaurant), td(e.food), td(STAGE[e.stage] || e.stage), td(e.reason), td(reqs), td(ui.statusChip(e.listing_status)));
      tb.append(tr);
    }
    if (!data.escalations.length) { const tr = ui.el("tr"); const c = td("No food at risk right now."); c.colSpan = 7; tr.append(c); tb.append(tr); }
  }

  async function load() {
    const [d, listings] = await Promise.all([ui.api("/agent-system"), ui.api("/listings").catch(() => [])]);
    data = d;
    food = Object.fromEntries(listings.map((l) => [l.id, l]));
    const sel = $("log-filter");
    if (sel.options.length === 1) for (const [k, N] of Object.entries(NODES)) sel.append(ui.el("option", { value: k }, N.label));
    drawNetwork();
    drawCards();
    drawNegotiations();
    drawEscalations();
    drawLog();
  }

  window.FRSAgents = {
    wired: false,
    show(helpers) {
      ui = helpers;
      if (!this.wired) {
        this.wired = true;
        $("run-agents").addEventListener("click", async () => {
          const b = $("run-agents");
          b.disabled = true;
          try { await ui.api("/agent-system/run", { method: "POST" }); await load(); replay(); } finally { b.disabled = false; }
        });
        $("net-replay").addEventListener("click", replay);
        $("log-filter").addEventListener("change", drawLog);
      }
      return load().then(() => setTimeout(replay, 300)).catch((e) => { $("agent-log").textContent = e.message; });
    },
  };
})();
