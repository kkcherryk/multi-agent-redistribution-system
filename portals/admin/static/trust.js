// Host portal, Phase 7: trust scores with confidence, reasons, review flags and host notes (Module 12).
(function () {
  const $ = (id) => document.getElementById(id);
  const fmt = (iso) => new Date(iso).toLocaleString([], { dateStyle: "short", timeStyle: "short" });

  function scoreBadge(ui, t) {
    const color = t.confidence === "low" ? "grey" : t.score >= 70 ? "green" : t.score >= 40 ? "orange" : "red";
    return ui.el("span", { class: "badge " + color, title: t.method }, `${t.score} / 100`);
  }

  function reviewPanel(ui, cases, reload) {
    const panel = ui.el("details", { class: "trust-review" });
    const pending = cases.filter(item => item.decision === "pending").length;
    panel.append(ui.el("summary", {}, `Review transactions (${pending} pending)`));
    for (const item of cases) {
      const details = ui.el("details", {});
      const label = code => code.replaceAll("_", " ");
      details.append(ui.el("summary", {}, `${item.food} \u00b7 ${label(item.decision)} \u00b7 ${fmt(item.occurred_at)}`),
        ui.el("p", {}, `${item.stage} / Listing ${item.listing_id}` + (item.assignment_id ? ` / Assignment ${item.assignment_id}` : "")),
        ui.el("div", { class: "meta" }, !item.accepted_at ? "No pickup accepted" : `Accepted ${fmt(item.accepted_at)} \u00b7 Estimated pickup ${fmt(item.target)} \u00b7 ${item.late_minutes} min over estimate`),
        ui.el("p", {}, item.evidence || "No additional notes"));
      if (item.explanation) details.append(ui.el("p", {}, "Last review: " + item.explanation));
      const form = ui.el("form", {});
      const select = ui.el("select", { "aria-label": "Verified outcome" });
      for (const [code, cost] of Object.entries(item.choices)) {
        const name = {neutral: "No fault / reverse", pending: "Pending review", success: "Verified success"}[code] || label(code);
        select.append(ui.el("option", { value: code }, cost ? `${name} (-${cost})` : name));
      }
      select.value = item.decision;
      const note = ui.el("textarea", { required: "", minlength: "3", maxlength: "500",
        "aria-label": "Evidence", placeholder: "Describe the verified evidence or correction" });
      const save = ui.el("button", { type: "submit" }, "Confirm decision");
      const error = ui.el("div", { role: "alert", class: "msg err" });
      form.append(ui.el("div", { class: "note" }, "Verify responsibility first. Estimates and complaints alone do not prove fault. Review each party separately."),
        select, note, save, error);
      form.addEventListener("submit", async e => {
        e.preventDefault();
        save.disabled = true;
        try {
          await ui.api(`/trust/reviews/${item.id}`, { method: "POST",
            body: JSON.stringify({ revision: item.revision, decision: select.value, explanation: note.value }) });
          await reload();
        } catch (err) { error.textContent = err.message; save.disabled = false; }
      });
      details.append(form);
      panel.append(details);
    }
    return panel;
  }

  function card(ui, row, reload) {
    const c = ui.el("div", { class: "card" });
    const head = ui.el("div", { class: "row" });
    head.append(ui.el("strong", {}, row.name), scoreBadge(ui, row),
                ui.el("span", { class: "pill" }, `${row.confidence} confidence · based on ${row.based_on}`));
    c.append(head, ui.trustPanel(row), ui.el("div", { class: "meta" },
      `Historical reliability ${row.historical_reliability}/100 (for reference only)`));
    if (row.cases.length) c.append(reviewPanel(ui, row.cases, reload));
    const ul = ui.el("ul", { class: "checklist" });
    row.reasons.forEach((r) => ul.append(ui.el("li", {}, r)));
    c.append(ul);
    for (const f of row.flags) c.append(ui.el("div", { class: "callout err" }, "Review: " + f));
    for (const n of row.notes) c.append(ui.el("div", { class: "meta" }, `Host note (${fmt(n.created_at)}): ${n.note}`));
    const row2 = ui.el("div", { class: "row", style: "margin-top:8px" });
    const input = ui.el("input", { maxlength: "2000", placeholder: "Add a note (e.g. spoke to the NGO, issue resolved)",
                                   "aria-label": `Note for ${row.name}`, style: "flex:1" });
    const add = ui.el("button", { type: "button", class: "small" }, "Add note");
    const msg = ui.el("div", { class: "msg" });
    add.addEventListener("click", async () => {
      try {
        await ui.api(`/trust/${row.account_id}/notes`, { method: "POST", body: JSON.stringify({ note: input.value }) });
        await reload();
      } catch (e) { msg.textContent = e.message; msg.className = "msg err"; }
    });
    row2.append(input, add);
    c.append(row2, msg);
    return c;
  }

  async function load(ui) {
    const data = await ui.api("/trust");
    const reload = () => load(ui);
    for (const [key, el] of [["ngos", "trust-ngos"], ["restaurants", "trust-restaurants"]]) {
      const box = $(el);
      box.replaceChildren();
      if (!data[key].length) box.append(ui.el("p", { class: "note" }, "No verified accounts yet."));
      data[key].forEach((row) => box.append(card(ui, row, reload)));
    }
  }

  window.FRSTrust = { show(ui) { return load(ui).catch((e) => { $("trust-ngos").textContent = e.message; }); } };
})();
