// NGO portal: floating direction map for the pickup in progress, bottom right of the screen.
// It follows the phone's GPS (the same watcher that shares the location with the host), draws the road route
// from the free OSRM demo server (a dashed straight line if that is unreachable), and can be minimised,
// maximised, or handed to Google Maps for turn-by-turn navigation.
(function () {
  const MODE_KEY = "frs-nav-mode";          // "normal" | "min" | "max"
  const REROUTE_METRES = 120;               // ask for a new road route after moving this far
  const REROUTE_EVERY_MS = 20000;           // and never more often than this
  const ARRIVED_METRES = 60;

  let box = null, map = null, els = {};
  let me = null, meDot = null, meRing = null, destPin = null, line = null;
  let target = null;                        // { key, lat, lon, name, step }
  let follow = true, routeFrom = null, routeAt = 0, routing = false, gotFix = false, waitTimer = null;

  const metres = (a, b) => {
    const R = 6371000, rad = Math.PI / 180;
    const dLat = (b[0] - a[0]) * rad, dLon = (b[1] - a[1]) * rad;
    const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[0] * rad) * Math.cos(b[0] * rad) * Math.sin(dLon / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(h));
  };
  const fmtKm = (m) => (m < 1000 ? `${Math.round(m / 10) * 10} m` : `${(m / 1000).toFixed(1)} km`);
  const fmtMin = (s) => (s < 3600 ? `${Math.max(1, Math.round(s / 60))} min` : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`);
  let savedMode = "normal";
  try { savedMode = localStorage.getItem(MODE_KEY) || "normal"; } catch {}

  function injectCss() {
    if (document.getElementById("frs-nav-css")) return;
    const s = document.createElement("style");
    s.id = "frs-nav-css";
    s.textContent = `
.frs-nav{position:fixed;right:12px;bottom:12px;z-index:800;width:min(320px,calc(100vw - 24px));background:#fff;
  border:1px solid var(--line,#dfe3dc);border-radius:14px;box-shadow:0 10px 30px rgba(0,0,0,.18);overflow:hidden;
  display:flex;flex-direction:column;font-size:.9rem}
.frs-nav .nv-head{display:flex;align-items:center;gap:8px;padding:8px 8px 8px 12px;border-bottom:1px solid var(--line,#dfe3dc)}
.frs-nav .nv-title{flex:1;min-width:0;line-height:1.25}
.frs-nav .nv-title b{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.frs-nav .nv-title span{color:var(--muted,#5d675f);font-size:.82rem}
.frs-nav .nv-btn{width:34px;height:34px;margin:0;padding:0;border-radius:8px;display:inline-flex;align-items:center;
  justify-content:center;flex:none;background:#fff;border:1px solid var(--line,#dfe3dc);cursor:pointer}
.frs-nav .nv-btn svg{width:18px;height:18px;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.frs-nav .nv-map{height:210px;background:#e9ece6}
.frs-nav .nv-foot{display:flex;align-items:center;gap:8px;padding:8px 10px}
.frs-nav .nv-gps{flex:1;min-width:0;color:var(--muted,#5d675f);font-size:.8rem}
.frs-nav .nv-gps.err{color:var(--err,#b42318)}
.frs-nav .nv-go{margin:0;width:auto;padding:8px 12px;border-radius:8px;background:var(--accent,#2f8a2c);color:#fff;
  border:1px solid var(--accent,#2f8a2c);font-weight:600;text-decoration:none;white-space:nowrap;display:inline-flex;gap:6px;align-items:center}
.frs-nav .nv-go svg{width:16px;height:16px;stroke:#fff;fill:none;stroke-width:2}
.frs-nav.min{width:auto;max-width:calc(100vw - 24px);border-radius:999px}
.frs-nav.min .nv-map,.frs-nav.min .nv-foot,.frs-nav.min .nv-center,.frs-nav.min .nv-max{display:none}
.frs-nav.min .nv-head{border-bottom:0;padding:6px 6px 6px 14px}
.frs-nav.max{inset:0;width:auto;border-radius:0;border:0;z-index:8000}
.frs-nav.max .nv-map{flex:1;height:auto}
.frs-nav.max .nv-foot{padding:12px 14px calc(12px + env(safe-area-inset-bottom))}
.frs-nav.arrived .nv-title span{color:var(--ok,#1a7f37);font-weight:600}
.frs-me{width:16px;height:16px;border-radius:50%;background:#1f6feb;border:3px solid #fff;box-shadow:0 0 0 2px rgba(31,111,235,.35)}
.frs-dest{width:26px;height:26px;border-radius:50% 50% 50% 0;transform:rotate(-45deg);background:#d1242f;border:3px solid #fff;
  box-shadow:0 2px 6px rgba(0,0,0,.3)}
@media (prefers-reduced-motion:no-preference){.frs-nav{transition:box-shadow .2s}}`;
    document.head.append(s);
  }

  const ICON = {
    min: '<svg viewBox="0 0 24 24"><path d="M5 12h14"/></svg>',
    restore: '<svg viewBox="0 0 24 24"><rect x="5" y="5" width="14" height="14" rx="2"/></svg>',
    max: '<svg viewBox="0 0 24 24"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg>',
    unmax: '<svg viewBox="0 0 24 24"><path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/></svg>',
    center: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4"/></svg>',
    nav: '<svg viewBox="0 0 24 24"><path d="M3 11 21 3l-8 18-2-8-8-2z"/></svg>',
  };

  function button(cls, label, svg, onClick) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "nv-btn " + cls; b.title = label; b.setAttribute("aria-label", label);
    b.innerHTML = svg;
    b.addEventListener("click", onClick);
    return b;
  }

  function build() {
    injectCss();
    box = document.createElement("section");
    box.className = "frs-nav";
    box.setAttribute("aria-label", "Directions to your pickup");
    const head = document.createElement("div"); head.className = "nv-head";
    const title = document.createElement("div"); title.className = "nv-title";
    els.name = document.createElement("b"); els.info = document.createElement("span");
    title.append(els.name, els.info);
    els.center = button("nv-center", "Show me and the destination", ICON.center, () => { follow = true; fit(); });
    els.minBtn = button("nv-min", "Minimise map", ICON.min, () => setMode(mode() === "min" ? "normal" : "min"));
    els.maxBtn = button("nv-max", "Full screen map", ICON.max, () => setMode(mode() === "max" ? "normal" : "max"));
    head.append(title, els.center, els.minBtn, els.maxBtn);
    title.addEventListener("click", () => { if (mode() === "min") setMode("normal"); });
    els.map = document.createElement("div"); els.map.className = "nv-map";
    const foot = document.createElement("div"); foot.className = "nv-foot";
    els.gps = document.createElement("span"); els.gps.className = "nv-gps";
    els.go = document.createElement("a"); els.go.className = "nv-go"; els.go.target = "_blank"; els.go.rel = "noopener";
    els.go.innerHTML = ICON.nav + "<span>Open in Google Maps</span>";
    foot.append(els.gps, els.go);
    box.append(head, els.map, foot);
    document.body.append(box);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && mode() === "max") setMode("normal"); });

    map = L.map(els.map, { zoomControl: false, attributionControl: true }).setView([target.lat, target.lon], 15);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>' }).addTo(map);
    L.control.zoom({ position: "bottomright" }).addTo(map);
    map.on("dragstart", () => { follow = false; });
    setMode(savedMode, true);
  }

  const mode = () => (box.classList.contains("max") ? "max" : box.classList.contains("min") ? "min" : "normal");

  function setMode(m, quiet) {
    box.classList.toggle("min", m === "min");
    box.classList.toggle("max", m === "max");
    els.minBtn.innerHTML = m === "min" ? ICON.restore : ICON.min;
    els.minBtn.title = m === "min" ? "Show map" : "Minimise map";
    els.maxBtn.innerHTML = m === "max" ? ICON.unmax : ICON.max;
    els.maxBtn.title = m === "max" ? "Exit full screen" : "Full screen map";
    els.minBtn.setAttribute("aria-label", els.minBtn.title);
    els.maxBtn.setAttribute("aria-label", els.maxBtn.title);
    if (!quiet) { savedMode = m; try { localStorage.setItem(MODE_KEY, m); } catch {} }
    if (m !== "min") setTimeout(() => { map.invalidateSize(); fit(); }, 60);  // Leaflet re-measures its new box
  }

  function fit() {
    if (!map || !target) return;
    const dest = [target.lat, target.lon];
    if (me) map.fitBounds(L.latLngBounds([me, dest]).pad(0.25), { maxZoom: 17 });
    else map.setView(dest, 15);
  }

  function updateLink() {
    // No origin: Google Maps starts from the phone's own position, and on Android/iOS this opens the Maps app.
    els.go.href = `https://www.google.com/maps/dir/?api=1&destination=${target.lat},${target.lon}&travelmode=driving`;
  }

  function setInfo(distM, secs, byRoad) {
    if (me && metres(me, [target.lat, target.lon]) <= ARRIVED_METRES) {
      box.classList.add("arrived");
      els.info.textContent = target.step === "drop" ? "You have arrived - hand over the food" : "You have arrived at the restaurant";
      return;
    }
    box.classList.remove("arrived");
    if (distM == null) { els.info.textContent = target.step === "drop" ? "Take the food here" : "Collect the food here"; return; }
    els.info.textContent = `${fmtKm(distM)} · about ${fmtMin(secs)}${byRoad ? "" : " (straight line)"}`;
  }

  function drawStraight() {
    const dest = [target.lat, target.lon];
    if (line) line.remove();
    line = L.polyline([me, dest], { color: "#1f6feb", weight: 4, opacity: .8, dashArray: "6 8" }).addTo(map);
    const m = metres(me, dest) * 1.35;               // same road factor and city speed as the route planner
    setInfo(m, (m / 1000) / 18 * 3600, false);
  }

  async function reroute(force) {
    if (!me || routing) return;
    const now = Date.now();
    if (!force && routeFrom && (metres(routeFrom, me) < REROUTE_METRES || now - routeAt < REROUTE_EVERY_MS)) return;
    routing = true; routeFrom = me; routeAt = now;
    const from = me, key = target.key;
    try {
      const url = `https://router.project-osrm.org/route/v1/driving/${from[1]},${from[0]};${target.lon},${target.lat}` +
                  "?overview=full&geometries=geojson";
      const ctl = new AbortController();
      const t = setTimeout(() => ctl.abort(), 8000);
      const res = await fetch(url, { signal: ctl.signal, referrerPolicy: "origin" });
      clearTimeout(t);
      const data = await res.json();
      if (!target || target.key !== key) return;
      const r = data.routes && data.routes[0];
      if (!r) throw new Error("no route");
      if (line) line.remove();
      line = L.polyline(r.geometry.coordinates.map(([lon, lat]) => [lat, lon]),
                        { color: "#1f6feb", weight: 5, opacity: .85 }).addTo(map);
      // OSRM times assume free-flowing car traffic; never show faster than the planner's 18 km/h city speed
      setInfo(r.distance, Math.max(r.duration, (r.distance / 1000) / 18 * 3600), true);
    } catch {
      if (target && target.key === key && me) drawStraight();
    } finally { routing = false; }
  }

  function onFix(pos) {
    if (!box || !target) return;
    gotFix = true; clearTimeout(waitTimer);
    const first = !me;
    me = [pos.coords.latitude, pos.coords.longitude];
    const acc = Math.round(pos.coords.accuracy || 0);
    if (!meDot) {
      meDot = L.marker(me, { icon: L.divIcon({ className: "", html: '<div class="frs-me"></div>', iconSize: [16, 16] }),
                             keyboard: false, title: "You" }).addTo(map);
      meRing = L.circle(me, { radius: acc, color: "#1f6feb", weight: 1, fillOpacity: .08 }).addTo(map);
    } else { meDot.setLatLng(me); meRing.setLatLng(me).setRadius(acc); }
    els.gps.className = "nv-gps";
    els.gps.textContent = `GPS on · ±${acc} m`;
    if (first) { fit(); reroute(true); }
    else {
      if (follow) map.panTo(me, { animate: true });
      if (metres(me, [target.lat, target.lon]) <= ARRIVED_METRES) setInfo(0, 0, true);
      else reroute(false);
    }
  }

  function onFixError(e) {
    if (!box) return;
    els.gps.className = "nv-gps err";
    els.gps.textContent = e && e.detail && e.detail.code === 1
      ? "Location is blocked - allow it for this site to see yourself on the map"
      : "Could not read GPS - Google Maps still works";
  }

  function startGps() {
    if (window.FRSLocation) {
      window.FRSLocation.start();
      const last = window.FRSLocation.last();
      if (last) onFix(last);
    } else if (navigator.geolocation) {
      navigator.geolocation.watchPosition(onFix, (err) => onFixError({ detail: err }),
                                          { enableHighAccuracy: true, maximumAge: 10000, timeout: 30000 });
    }
    if (!navigator.geolocation) { onFixError({ detail: { code: 0 } }); return; }
    if (!gotFix) {
      els.gps.className = "nv-gps";
      els.gps.textContent = "Turning on GPS…";
      clearTimeout(waitTimer);
      waitTimer = setTimeout(() => {
        if (!gotFix && box) els.gps.textContent = "Waiting for GPS - make sure location is on";
      }, 20000);
    }
  }

  window.addEventListener("frs:position", (e) => onFix(e.detail));
  window.addEventListener("frs:position-error", onFixError);

  window.FRSNav = {
    // t = { id, lat, lon, name, step: "collect" | "drop" }
    show(t) {
      if (!window.L || t.lat == null || t.lon == null) return;
      const key = `${t.id}:${t.step}:${t.lat},${t.lon}`;
      if (target && target.key === key && box) return;   // same trip: keep the map as it is
      target = { ...t, key };
      if (!box) build();
      els.name.textContent = (t.step === "drop" ? "Deliver to " : "Collect from ") + t.name;
      updateLink();
      if (destPin) destPin.remove();
      destPin = L.marker([t.lat, t.lon], { icon: L.divIcon({ className: "", html: '<div class="frs-dest"></div>',
                                                             iconSize: [26, 26], iconAnchor: [13, 26] }), title: t.name })
        .addTo(map).bindTooltip(t.name);
      if (line) { line.remove(); line = null; }
      routeFrom = null; follow = true;
      setInfo(null);
      fit();
      startGps();
      if (me) reroute(true);
    },
    open() { if (box) setMode("normal"); },
    hide() {
      if (!box) return;
      map.remove(); box.remove();
      box = map = meDot = meRing = destPin = line = target = null; els = {}; routeFrom = null;
    },
  };
})();
