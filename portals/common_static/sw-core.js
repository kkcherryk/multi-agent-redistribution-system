// Service worker of the installed app: shows phone alerts, and a clear page when there is no internet.
// It keeps no copy of accounts, food or any other data.
importScripts("/static/common/i18n-core.js");
const SHELL = "frs-offline-1", OFFLINE = "/static/common/offline.html";

self.addEventListener("install", (e) => { e.waitUntil(caches.open(SHELL).then((c) => c.add(OFFLINE)).then(() => self.skipWaiting())); });
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k.startsWith("frs-offline-") && k !== SHELL).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  if (e.request.mode === "navigate") e.respondWith(fetch(e.request).catch(() => caches.match(OFFLINE)));
});

async function translator() {
  try {
    const saved = await (await caches.open("frs-settings")).match("/language"), lang = saved ? await saved.text() : "en";
    if (!/^[a-z]{2,3}$/.test(lang) || lang === "en") return (s) => s;
    return self.FRSTranslator(await (await fetch(`/static/common/lang/${lang}.json`)).json());
  } catch { return (s) => s; }
}
self.addEventListener("push", (e) => {
  e.waitUntil((async () => {
    let m = {};
    try { m = e.data.json(); } catch { /* empty alert */ }
    const t = await translator();
    await self.registration.showNotification(t(m.title || "Food Redistribution"), {
      body: t(m.body || ""), icon: "/static/common/icons/icon-192.png", badge: "/static/common/icons/badge-96.png",
      tag: "frs-" + (m.id || m.kind || "alert"), requireInteraction: m.kind === "food_urgent" || m.kind === "backup_requested" });
  })());
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil((async () => {
    const open = (await self.clients.matchAll({ type: "window", includeUncontrolled: true })).find((c) => c.url.startsWith(self.registration.scope));
    return open ? open.focus() : self.clients.openWindow(self.registration.scope);
  })());
});
