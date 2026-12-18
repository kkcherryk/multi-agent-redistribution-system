// Host portal: AI Coordinator (LangGraph + Groq). It suggests; the host approves or dismisses. Nothing happens alone.
(function () {
  const $ = (id) => document.getElementById(id);
  const fmt = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const ACTION = { alert_ngo: "Alert an NGO", request_backup: "Ask a backup NGO", escalate: "Hand over to the Backup agent", wait: "Wait" };
  let ui;

  // ---- how the LangGraph agent works: the real graph (START -> coordinator <-> tools -> END), drawn
  const TOOLS = [
    ["list_food_at_risk", "Food at risk", "Which food is still waiting, most urgent first"],
    ["find_candidate_ngos", "Nearby NGOs", "Travel time, availability and trust of NGOs near the food"],
    ["get_ngo_history", "NGO history", "Why an NGO has its trust score"],
    ["submit_suggestion", "Suggest", "Save one checked suggestion for the host"],
  ];
  const TOOL_LABEL = Object.fromEntries(TOOLS.map(([k, l]) => [k, l]));
  function drawGraph(state) {
    const box = $("ai-graph");
    box.className = "ai-graph" + (state ? " is-" + state : "");
    if (box.dataset.built) return;
    box.dataset.built = "1";
    box.innerHTML = `
      <div class="aig-flow">
        <div class="aig-node aig-start"><b>Start</b><small>Food waiting now</small></div>
        <span class="aig-link" aria-hidden="true"></span>
        <div class="aig-node aig-llm"><span class="aig-badge">LLM</span><b>Coordinator</b><small>Groq model decides the next step</small></div>
        <div class="aig-loop" aria-hidden="true"><span>calls a tool</span><span>reads the answer</span></div>
        <div class="aig-node aig-tools"><b>Tools</b><small>read-only checks</small><ul></ul></div>
        <span class="aig-link" aria-hidden="true"></span>
        <div class="aig-node aig-host"><b>You approve</b><small>Nothing happens on its own</small></div>
      </div>`;
    const ul = box.querySelector(".aig-tools ul");
    TOOLS.forEach(([k, label, tip]) => { const li = ui.el("li", { title: tip }); li.textContent = label; li.dataset.tool = k; ul.append(li); });
  }

  function trace(steps) {
    const wrap = ui.el("ol", { class: "ai-trace", "aria-label": "Steps the AI took" });
    steps.forEach((x, i) => {
      const m = /^called (\w+)(?: for (\w+))?/.exec(x);
      const li = ui.el("li", { style: `--i:${i}` });
      li.innerHTML = `<span class="tr-n"></span><b></b><small></small>`;
      li.querySelector(".tr-n").textContent = i + 1;
      li.querySelector("b").textContent = m ? (TOOL_LABEL[m[1]] || m[1]) : x;
      li.querySelector("small").textContent = m && m[2] ? "food " + m[2] : "";
      if (m && m[1] === "submit_suggestion") li.classList.add("is-final");
      wrap.append(li);
    });
    return wrap;
  }

  function stats(list) {
    const n = { pending: 0, approved: 0, dismissed: 0 };
    list.forEach((s) => { n[s.status] = (n[s.status] || 0) + 1; });
    const total = list.length || 1;
    const box = ui.el("div", { class: "ai-stats" });
    box.innerHTML = `<div class="ai-stats-bar" role="img"></div><div class="ai-stats-keys"></div>`;
    const bar = box.querySelector(".ai-stats-bar"), keys = box.querySelector(".ai-stats-keys");
    bar.setAttribute("aria-label", `${n.approved} approved, ${n.pending} waiting, ${n.dismissed} dismissed`);
    for (const [k, label] of [["approved", "Approved"], ["pending", "Waiting for you"], ["dismissed", "Dismissed"]]) {
      if (n[k]) { const seg = ui.el("span", { class: "st-" + k, title: `${label}: ${n[k]}` }); seg.style.flex = String(n[k] / total); bar.append(seg); }
      const key = ui.el("span", { class: "st-key" });
      key.innerHTML = `<i class="st-${k}"></i><b></b> `;
      key.querySelector("b").textContent = n[k];
      key.append(label);
      keys.append(key);
    }
    return box;
  }

  function card(s) {
    const c = ui.el("div", { class: "ai-card is-" + s.status });
    const head = ui.el("div", { class: "ai-card-head" });
    head.innerHTML = `<span class="ai-action"></span><span class="ai-status"></span>`;
    head.querySelector(".ai-action").textContent = ACTION[s.action] || s.action;
    head.querySelector(".ai-status").textContent = { pending: "Waiting for you", approved: "Approved", dismissed: "Dismissed" }[s.status] || s.status;
    const what = ui.el("div", { class: "ai-what" });
    what.innerHTML = `<b></b>`;
    what.querySelector("b").textContent = s.food || "Food";
    if (s.ngo) { what.append(ui.el("span", { class: "ai-arrow" }, "→")); what.append(ui.el("b", {}, s.ngo)); }
    c.append(head, what, ui.el("p", { class: "ai-reason" }, s.reason));
    if (s.steps && s.steps.length) {
      c.append(ui.el("div", { class: "ai-trace-h" }, `How it decided · ${s.steps.length} step${s.steps.length === 1 ? "" : "s"}`));
      c.append(trace(s.steps));
    }
    c.append(ui.el("div", { class: "meta" }, `${s.model} · ${fmt(s.created_at)}`));
    if (s.status === "pending") {
      const row = ui.el("div", { class: "row", style: "margin-top:8px" });
      const msg = ui.el("div", { class: "msg" });
      for (const [decision, label] of [["approve", "Approve"], ["dismiss", "Dismiss"]]) {
        const b = ui.el("button", { type: "button", class: decision === "approve" ? "primary" : "" }, label);
        b.style.width = "auto"; b.style.marginTop = "0";
        b.addEventListener("click", async () => {
          try { await ui.api(`/ai-coordinator/suggestions/${s.id}/${decision}`, { method: "POST" }); await load(); }
          catch (e) { msg.textContent = e.message; msg.className = "msg err"; }
        });
        row.append(b);
      }
      c.append(row, msg);
    }
    return c;
  }

  async function load() {
    const d = await ui.api("/ai-coordinator");
    $("ai-state").textContent = d.configured
      ? `On · ${d.framework} with ${d.provider} (${d.model}). It only suggests; you decide.`
      : "Off · no Groq API key is set on the server, so the rule-based agents do all the work.";
    $("ai-state").className = "ai-state " + (d.configured ? "on" : "off");
    $("ai-run").disabled = !d.configured;
    drawGraph(d.configured ? "on" : "off");
    const box = $("ai-list");
    box.replaceChildren();
    if (d.suggestions.length) box.append(stats(d.suggestions));
    if (!d.suggestions.length) box.append(ui.el("p", { class: "empty" }, "No suggestions yet. Run the AI coordinator when food is waiting."));
    const rank = { pending: 0, approved: 1, dismissed: 2 };
    d.suggestions.slice().sort((a, b) => (rank[a.status] ?? 3) - (rank[b.status] ?? 3)).forEach((s) => box.append(card(s)));
  }

  async function run() {
    $("ai-run").disabled = true;
    drawGraph("thinking");
    ui.showMsg("ai-msg", "Thinking… this can take up to a minute.", true);
    try {
      const r = await ui.api("/ai-coordinator/run", { method: "POST" });
      ui.showMsg("ai-msg", r.summary, true);
      await load();
    } catch (e) { ui.showMsg("ai-msg", e.message); $("ai-run").disabled = false; }
  }

  window.FRSAi = {
    show(helpers) {
      ui = helpers;
      if (!$("ai-run").dataset.wired) { $("ai-run").dataset.wired = "1"; $("ai-run").addEventListener("click", run); }
      load().catch((e) => ui.showMsg("ai-msg", e.message));
    },
  };
})();
