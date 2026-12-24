// The installable app: language picker, "Install the app", and phone alerts (Web Push).
(function () {
  const HIDE = "frs_app_bar_hidden";
  let ui = null, prompt = null, reg = null;
  const can = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const iphone = /iPhone|iPad/.test(navigator.userAgent);
  const installed = () => matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  const within = (p, ms) => Promise.race([p, new Promise((_, no) => setTimeout(() => no(new Error("too slow")), ms))]);

  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").then((r) => { reg = r; draw(); }).catch(() => {});
  window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); prompt = e; draw(); });
  window.addEventListener("appinstalled", () => { prompt = null; draw(); });

  const current = async () => (can && reg ? reg.pushManager.getSubscription() : null);
  const bytes = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
  async function save(sub) {
    const j = sub.toJSON();
    await ui.api("/push", { method: "POST", body: JSON.stringify({ endpoint: j.endpoint, p256dh: j.keys.p256dh, auth: j.keys.auth }) });
  }
  async function turnOn() {
    if ((await Notification.requestPermission()) !== "granted")
      throw new Error("Alerts are blocked for this site. Allow notifications in your browser's site settings, then try again.");
    const ready = await within(navigator.serviceWorker.ready, 10000), { public_key } = await ui.api("/push");
    const old = await ready.pushManager.getSubscription();
    if (old) await old.unsubscribe();
    let sub;
    try { sub = await within(ready.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(public_key) }), 20000); }
    catch { throw new Error("This browser could not switch on alerts. Try Chrome, Edge or Firefox."); }
    await save(sub);
    await ui.api("/push/test", { method: "POST" });
  }
  async function turnOff() {
    const sub = await current();
    if (!sub) return;
    await ui.api("/push/off", { method: "POST", body: JSON.stringify({ endpoint: sub.endpoint }) }).catch(() => {});
    await sub.unsubscribe().catch(() => {});
  }

  function button(text, cls, act, msg) {
    const b = ui.el("button", { type: "button", class: cls }, text);
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { await act(); await draw(); } catch (e) { msg.textContent = e.message; msg.className = "msg err"; }
      b.disabled = false;
    });
    return b;
  }
  async function draw() {
    if (!ui) return;
    const on = !!(await current().catch(() => null)), profile = document.getElementById("profile"), dash = document.getElementById("dashboard");
    document.querySelectorAll(".app-row").forEach((x) => x.remove());
    // always in the account menu
    if (can && reg && profile) {
      const row = ui.el("div", { class: "app-row" }), msg = ui.el("div", { class: "msg", role: "status" });
      row.append(ui.el("strong", {}, "Phone alerts"), button(on ? "Turn off alerts" : "Turn on alerts", "small", on ? turnOff : turnOn, msg), msg);
      profile.after(row);
    }
    // a reminder on the page until it is done or closed
    let hidden = false;
    try { hidden = localStorage.getItem(HIDE) === "1"; } catch { /* storage switched off */ }
    const parts = [], msg = ui.el("div", { class: "msg", role: "status" });
    if (prompt && !installed()) parts.push(button("Install the app", "small", async () => { const p = prompt; prompt = null; await p.prompt(); }, msg));
    if (can && reg && !on) parts.push(button("Turn on alerts", "primary small", turnOn, msg));
    const hint = iphone && !installed() ? "On iPhone: tap Share, then Add to Home Screen. Open the app from there to turn on alerts."
      : "Get an alert on this phone the moment something changes.";
    if (hidden || (!parts.length && !(iphone && !installed()))) return;
    const bar = ui.el("div", { class: "app-row app-bar" }), close = ui.el("button", { type: "button", class: "small app-close", "aria-label": "Close" }, "×");
    close.addEventListener("click", () => { try { localStorage.setItem(HIDE, "1"); } catch { /* fine */ } bar.remove(); });
    bar.append(ui.el("span", {}, hint), ...parts, close, msg);
    dash.prepend(bar);
  }

  window.FRSApp = {
    async signedIn(helpers) {
      ui = helpers;
      const sub = await current().catch(() => null);
      if (sub) save(sub).catch(() => {});   // this phone now belongs to whoever signed in
      draw();
    },
    // the next person on this phone must not get this person's alerts
    signOut: () => (ui ? within(turnOff(), 4000).catch(() => {}) : Promise.resolve()),
  };
  document.addEventListener("DOMContentLoaded", () => {
    const right = document.querySelector("header > div:last-child");
    if (right && document.body.dataset.portal !== "admin") right.prepend(window.FRSI18n.picker());
  });
})();
