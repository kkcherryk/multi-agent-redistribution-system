// Host portal: missed-pickup prediction - open food with its risk, how the model did in the simulator, and in real life.
(function () {
  const $ = (id) => document.getElementById(id);
  const pct = (p) => Math.round(p * 100) + "%";

  function table(ui, heads, rows) {
    const wrap = ui.el("div", { class: "table-wrap" }), t = ui.el("table"), h = ui.el("thead"), hr = ui.el("tr"), b = ui.el("tbody");
    heads.forEach((x) => hr.append(ui.el("th", {}, x)));
    h.append(hr);
    for (const r of rows) { const tr = ui.el("tr"); r.forEach((x) => { const c = ui.el("td"); c.append(x); tr.append(c); }); b.append(tr); }
    t.append(h, b); wrap.append(t);
    return wrap;
  }

  async function show(ui) {
    const box = $("risk-box");
    box.replaceChildren(ui.el("h2", {}, "Missed-pickup prediction"));
    let d;
    try { d = await ui.api("/risk"); } catch (e) { box.append(ui.el("p", { class: "msg err" }, e.message)); return; }
    if (!d.ready) { box.append(ui.el("p", { class: "note" }, "The prediction model file is missing or damaged, so no predictions are made. Everything else works as usual.")); return; }
    const m = d.model, t = m.test, r = d.real;
    box.append(ui.el("p", { class: "note" }, "When food is posted, a model estimates the chance that nobody collects it in time. At 50% or more it tells you and personally alerts up to three NGOs. It never decides who may accept the food."));
    if (d.waiting.length) box.append(table(ui, ["Waiting food", "Chance of being missed", "Why"], d.waiting.map((w) => [
      `${w.food_type} (${w.quantity} ${w.unit})`, ui.el("span", { class: "badge " + (w.warning ? "red" : w.probability >= 0.3 ? "orange" : "green") }, pct(w.probability)), w.reasons.join("; ") || "-"])));
    else box.append(ui.el("p", {}, "No food is waiting right now."));
    box.append(ui.el("div", { class: "callout" }, "Trained on pretend cities in the simulator, not on real donations. There are too few real ones to learn from yet."));
    box.append(ui.el("p", {}, r.finished
      ? `Real donations so far: ${r.finished} finished, ${r.missed} missed. The model warned about ${r.warned}, and ${r.warned_and_missed} of those were missed.`
      : "Real donations so far: none finished since this was switched on, so there is no real result yet."));
    const more = ui.el("details");
    more.append(ui.el("summary", {}, `Test on ${m.test_cities} new pretend cities (${t.food.toLocaleString()} food posts)`),
      table(ui, ["Measure", "Model", "Simple rule"], [
        ["Ranking quality (0.5 = guessing, 1 = perfect)", String(t.auc), String(t.auc_simple_rule)],
        ["Missed food it warned about", t.missed_food_caught_pct + "%", t.simple_rule_caught_pct + "%"],
        ["Warnings that were right", t.warnings_right_pct + "%", t.simple_rule_right_pct + "%"]]),
      ui.el("p", { class: "note" }, "Simple rule: nobody free nearby, or under 90 minutes left. It catches more but gives many more false alarms."),
      table(ui, ["Model said", "Really missed", "Food posts"], t.calibration.map((c) => [c.predicted_pct + "%", c.really_missed_pct + "%", c.food.toLocaleString()])),
      ui.el("p", { class: "note" }, `We also tested widening the alert to 10 km at once for risky food. Food saved stayed at ${m.widening_at_once.food_saved_pct.with}% (${m.widening_at_once.food_saved_pct.without}% without), so the app does not do it.`));
    box.append(more);
  }
  window.FRSRisk = { show };
})();
