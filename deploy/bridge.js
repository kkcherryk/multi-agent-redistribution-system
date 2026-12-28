// Firebase only: sends every /api/... call to the Render backend with the signed-in session, including photos.
(function () {
  const { base, app } = window.FRS_DEPLOY, KEY = "frs_session_" + app;
  // the installed app forgets a tab's storage whenever the phone closes it; the session itself still ends after 8 hours
  const store = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true ? localStorage : sessionStorage;
  window.FRS_DEPLOY.hasSession = () => !!store.getItem(KEY);  // lets the page show the sign-in form without asking the server
  const isApi = (u) => typeof u === "string" && u.startsWith("/api/");
  const plain = window.fetch.bind(window);
  const call = async (u, opts = {}) => {
    const headers = new Headers(opts.headers || {});
    const token = store.getItem(KEY);
    if (token) headers.set("Authorization", "Bearer " + token);
    const res = await plain(base + "/" + app + u, { ...opts, headers, credentials: "omit" });
    const next = res.headers.get("X-FRS-Session");
    if (next !== null) next ? store.setItem(KEY, next) : store.removeItem(KEY);
    return res;
  };
  window.fetch = async (u, opts) => {
    if (!isApi(u)) return plain(u, opts);
    try { return await call(u, opts); } finally { if (u === "/api/logout") { store.removeItem(KEY); forget(); } }
  };
  const blob = async (u) => {
    const res = await call(u);
    if (!res.ok) throw new Error("File not available");
    return URL.createObjectURL(await res.blob());
  };
  // lists are redrawn every few seconds: keep the pictures already loaded instead of downloading them again
  const pictures = new Map();
  const drop = (u) => { const p = pictures.get(u); pictures.delete(u); if (p) p.then(URL.revokeObjectURL, () => {}); };
  const forget = () => [...pictures.keys()].forEach(drop);
  const picture = (u) => {
    if (!pictures.has(u)) {
      const p = blob(u);
      pictures.set(u, p);
      p.catch(() => { if (pictures.get(u) === p) pictures.delete(u); });
      if (pictures.size > 80) drop(pictures.keys().next().value);
    }
    return pictures.get(u);
  };
  const set = Element.prototype.setAttribute;
  Element.prototype.setAttribute = function (k, v) {
    if (this.tagName === "IMG" && k === "src" && isApi(v)) {
      picture(v).then((b) => set.call(this, k, b)).catch(() => {});
      return;
    }
    set.call(this, k, v);
  };
  document.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest("a");
    const href = a && a.getAttribute("href");
    if (!isApi(href)) return;
    e.preventDefault();
    const tab = a.hasAttribute("download") ? null : window.open("", "_blank");
    blob(href).then((b) => {
      if (tab) { tab.opener = null; tab.location = b; return; }
      const d = document.createElement("a");
      d.href = b; d.download = a.getAttribute("download") || (href.includes("/export") ? "account-export.json" : "file"); d.click();
    }).catch(() => { if (tab) tab.close(); alert("This file could not be opened."); });
  }, true);
})();
