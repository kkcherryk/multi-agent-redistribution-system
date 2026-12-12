// Host portal: "Ask the system". Answers come from our own records and rules, always with their source.
(function () {
  const $ = (id) => document.getElementById(id);
  const fmt = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const START = ["Why was this food escalated?", "Which NGOs gave back pickups this week?", "What's the rule for expired food?",
                 "Which food is still waiting?", "Which NGOs are available now?", "How is an NGO chosen?"];
  let ui, busy = false;

  function chips(list) {
    const box = $("ask-chips");
    box.replaceChildren();
    for (const q of list) {
      const b = ui.el("button", { type: "button", class: "small" }, q);
      b.addEventListener("click", () => { $("ask-q").value = q; send(); });
      box.append(b);
    }
  }

  function show(q, r) {
    const card = ui.el("div", { class: "card" });
    card.append(ui.el("div", { class: "meta" }, "You asked: " + q), ui.el("p", { style: "margin:8px 0" }, r.answer));
    for (const it of r.items) {
      const row = ui.el("div", { style: "border-top:1px solid #e3e8ee;padding:8px 0" });
      row.append(ui.el("strong", {}, it.title), ui.el("div", {}, it.text));
      if (it.at) row.append(ui.el("div", { class: "meta" }, fmt(it.at)));
      card.append(row);
    }
    if (r.source) card.append(ui.el("div", { class: "meta" }, "Source: " + r.source));
    $("ask-answers").prepend(card);
  }

  async function send() {
    const q = $("ask-q").value.trim();
    if (q.length < 3 || busy) return;
    busy = true; $("ask-send").disabled = true; $("ask-msg").textContent = "";
    try {
      const r = await ui.api("/assistant/ask", { method: "POST", body: JSON.stringify({ question: q }) });
      show(q, r); $("ask-q").value = "";
    } catch (e) { ui.showMsg("ask-msg", e.message); }
    finally { busy = false; $("ask-send").disabled = false; }
  }

  window.FRSAsk = {
    show(helpers) {
      ui = helpers;
      if (!$("ask-chips").childElementCount) {
        chips(START);
        $("ask-form").addEventListener("submit", (e) => { e.preventDefault(); send(); });
      }
      $("ask-q").focus();
    },
  };
})();
