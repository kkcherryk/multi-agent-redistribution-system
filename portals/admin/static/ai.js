// Host portal: AI Coordinator (LangGraph + Groq). It suggests; the host approves or dismisses. Nothing happens alone.
(function () {
  const $ = (id) => document.getElementById(id);
  const fmt = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const ACTION = { alert_ngo: "Alert an NGO", request_backup: "Ask a backup NGO", escalate: "Hand over to the Backup agent", wait: "Wait" };
  let ui;

  function card(s) {
    const c = ui.el("div", { class: "card" });
    const head = ui.el("div", { class: "row" });
    head.append(ui.el("strong", {}, ACTION[s.action] || s.action), ui.el("span", { class: "pill" }, s.status));
    c.append(head, ui.el("div", {}, (s.food || "Food") + (s.ngo ? " → " + s.ngo : "")), ui.el("p", { style: "margin:6px 0" }, s.reason));
    if (s.steps && s.steps.length) {
      const d = ui.el("details");
      d.append(ui.el("summary", {}, `How it decided (${s.steps.length} steps)`));
      s.steps.forEach((x) => d.append(ui.el("div", { class: "meta" }, x)));
      c.append(d);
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
    $("ai-run").disabled = !d.configured;
    const box = $("ai-list");
    box.replaceChildren();
    if (!d.suggestions.length) box.append(ui.el("p", { class: "note" }, "No suggestions yet."));
    d.suggestions.forEach((s) => box.append(card(s)));
  }

  async function run() {
    $("ai-run").disabled = true;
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
