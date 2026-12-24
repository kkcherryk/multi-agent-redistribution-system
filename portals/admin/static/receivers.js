// Host portal: receiving places and their private links. The page behind a link shows the changing delivery code.
(function () {
  const KIND = { orphanage: "Orphanage", shelter: "Shelter", old_age_home: "Old-age home", community_kitchen: "Community kitchen", slum_community: "Slum community", other: "Other" };
  const $ = (id) => document.getElementById(id);
  let base = "/";

  function showLink(ui, name, token) {
    const url = new URL("receive/", new URL(base, location.href).href.replace(/\/?$/, "/")).href + "#" + token;
    const d = ui.el("dialog", { class: "disposal", "aria-labelledby": "rl-title" });
    const qr = ui.el("div", { class: "rl-qr" });
    qr.append(window.FRSQr.svg(url, "QR code of the private link"));
    const field = ui.el("input", { readonly: "", "aria-label": "Private link" });
    field.value = url;
    const row = ui.el("div", { class: "disposal-actions" });
    const copy = ui.el("button", { type: "button" }, "Copy link"), close = ui.el("button", { type: "button", class: "primary" }, "Done");
    copy.addEventListener("click", async () => { try { await navigator.clipboard.writeText(url); copy.textContent = "Copied"; } catch { field.select(); } });
    close.addEventListener("click", () => d.close());
    d.addEventListener("close", () => d.remove());
    row.append(copy, close);
    d.append(ui.el("h2", { id: "rl-title" }, `Private link for ${name}`),
      ui.el("p", { class: "note" }, "Give this to the receiving place yourself, not through the NGO: whoever has the link can confirm a delivery. They can scan it with their phone camera and keep the page on their home screen. It is shown only once."),
      qr, field, row);
    document.body.append(d);
    d.showModal();
  }

  async function show(ui) {
    const info = await ui.api("/portal").catch(() => null);
    if (info) base = info.landing_url;
    const body = $("receivers"), rows = await ui.api("/receivers");
    const td = (x) => { const c = ui.el("td"); c.append(x); return c; };
    body.replaceChildren();
    for (const r of rows) {
      const tr = ui.el("tr"), btn = ui.el("button", { type: "button", class: "small" }, r.code_on ? "Replace link" : "Create link");
      btn.addEventListener("click", async () => {
        if (r.code_on && !confirm(`Make a new link for ${r.name}? Their old link stops working at once.`)) return;
        btn.disabled = true;
        try { const x = await ui.api(`/receivers/${r.id}/link`, { method: "POST" }); showLink(ui, x.name, x.token); await show(ui); }
        catch (e) { alert(e.message); btn.disabled = false; }
      });
      const name = ui.el("div"); name.append(ui.el("strong", {}, r.name), ui.el("div", { class: "note" }, `${KIND[r.kind] || r.kind} · ${r.address}${r.contact_phone ? " · " + r.contact_phone : ""}`));
      const mark = ui.el("span", { class: "badge " + (r.locked ? "red" : r.code_on ? "green" : "grey") }, r.locked ? "Locked for 15 min" : r.code_on ? "Code needed" : "No code yet");
      const proof = ui.el("div", {}, r.deliveries ? `${r.confirmed} of ${r.deliveries}` : "-");
      if (r.disputed) proof.append(ui.el("div", { class: "msg err" }, `${r.disputed} reported as not received`));
      tr.append(td(name), td(r.ngo_name), td(mark), td(proof), td(btn));
      body.append(tr);
    }
    if (!rows.length) { const tr = ui.el("tr"); tr.append(td("No receiving places yet. NGOs add them on their page.")); body.append(tr); }
  }
  window.FRSReceivers = { show };
})();
