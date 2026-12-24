// The receiving place's own page. The private part of the link stays after the # and is never put in an address.
(function () {
  const $ = (id) => document.getElementById(id), token = decodeURIComponent(location.hash.slice(1));
  const t = (s) => window.FRSI18n.t(s);
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  let left = 0;
  async function post(path, body) {
    const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token, ...body }) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(typeof data.detail === "string" ? data.detail : "This page could not be loaded."), { status: res.status });
    return data;
  }
  function draw(d) {
    $("msg").textContent = "";
    $("code-card").hidden = $("list-card").hidden = false;
    $("who").textContent = d.receiver;
    if ($("code").textContent !== d.code) { $("code").textContent = d.code; $("qr").replaceChildren(window.FRSQr.svg(d.code)); }
    left = d.seconds_left; $("left").style.width = (left / 60) * 100 + "%";
    const list = $("list"); list.replaceChildren();
    if (!d.deliveries.length) list.append(el("p", "small", "Nothing recorded yet."));
    for (const x of d.deliveries) {
      const row = el("div", "item");
      row.append(el("b", "", `${x.food_type} - ${x.quantity} ${t(x.unit)}`),
        el("div", "small", `${new Date(x.created_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} · ${d.ngo || ""}`),
        el("div", "small", t("Received by") + ": " + x.received_by));
      if (x.confirmed) row.append(el("div", "ok", "Confirmed by your code"));
      if (x.disputed) row.append(el("div", "flag", "You reported that this did not arrive. The project team has been told."));
      else {
        const b = el("button", "", "We did not get this"); b.type = "button";
        b.addEventListener("click", async () => {
          if (!confirm(t("Tell the project team that this food did not arrive?"))) return;
          b.disabled = true;
          try { draw(await post("/api/receiver/dispute", { handover_id: x.id })); } catch (e) { $("msg").textContent = e.message; b.disabled = false; }
        });
        row.append(b);
      }
      list.append(row);
    }
  }
  async function load() {
    try { draw(await post("/api/receiver")); } catch (e) {
      if (e.status) $("code-card").hidden = $("list-card").hidden = true;  // a refused link must not leave an old code up
      $("msg").textContent = e.message; left = 10;
    }
  }
  $("lang-slot").append(window.FRSI18n.picker());
  if (token.length < 20) { $("msg").textContent = "Open this page with the private link the project team gave you."; return; }
  window.FRSI18n.ready.then(load);
  setInterval(() => { if (document.hidden) return; left--; $("left").style.width = Math.max(0, left / 60) * 100 + "%"; if (left <= 0) { left = 10; load(); } }, 1000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
})();
