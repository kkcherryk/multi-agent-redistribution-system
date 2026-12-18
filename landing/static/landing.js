// Landing page interactions: sticky nav, menu, hero slideshow, scroll reveals, parallax, timeline, counters.
(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;

  // nav: solid after scrolling, current-section highlight
  const nav = $("#nav");
  const navLinks = $$(".links>a[href^='#']:not(.btn)");
  const onScroll = () => nav.classList.toggle("solid", scrollY > 40);
  addEventListener("scroll", onScroll, { passive: true }); onScroll();

  // mobile menu
  const menuBtn = $("#menu-btn"), links = $("#links");
  menuBtn.addEventListener("click", () => {
    const open = links.classList.toggle("open");
    menuBtn.setAttribute("aria-expanded", open);
  });
  links.addEventListener("click", (e) => { if (e.target.matches("a[href^='#']")) links.classList.remove("open"); });

  // log-in chooser
  const loginBtn = $("#login-btn"), loginMenu = $("#login-menu");
  loginBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = loginMenu.classList.toggle("open");
    loginBtn.setAttribute("aria-expanded", open);
  });
  document.addEventListener("click", (e) => {
    if (!loginMenu.contains(e.target)) { loginMenu.classList.remove("open"); loginBtn.setAttribute("aria-expanded", "false"); }
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { loginMenu.classList.remove("open"); links.classList.remove("open"); } });

  // hero slideshow
  const slides = $$(".slide"), dots = $$("#hero-dots i");
  let cur = 0;
  if (!reduce && slides.length > 1) setInterval(() => {
    slides[cur].classList.remove("on"); dots[cur].classList.remove("on");
    cur = (cur + 1) % slides.length;
    slides[cur].classList.add("on"); dots[cur].classList.add("on");
  }, 6000);

  // reveal on scroll
  const io = new IntersectionObserver((entries) => {
    for (const en of entries) if (en.isIntersecting) { en.target.classList.add("in"); io.unobserve(en.target); }
  }, { threshold: 0.15, rootMargin: "0px 0px -40px 0px" });
  $$(".reveal,.reveal-row,.role").forEach((n) => io.observe(n));
  $$(".role").forEach((n) => n.classList.add("reveal-flow"));
  $$(".flow li").forEach((li, i) => (li.style.transitionDelay = 0.25 + (i % 6) * 0.08 + "s"));

  // section highlight in nav
  const secIo = new IntersectionObserver((entries) => {
    for (const en of entries) if (en.isIntersecting) {
      navLinks.forEach((a) => a.classList.toggle("on", a.getAttribute("href") === "#" + en.target.id));
    }
  }, { rootMargin: "-45% 0px -50% 0px" });
  ["home", "about", "how", "impact", "contact"].forEach((id) => { const s = document.getElementById(id); if (s) secIo.observe(s); });

  // parallax images + timeline progress (one rAF loop on scroll)
  const par = $$(".parallax img");
  const steps = $$("#timeline li"), fill = $("#timeline-fill"), tl = $("#timeline");
  let ticking = false;
  function frame() {
    ticking = false;
    const vh = innerHeight;
    if (!reduce) for (const img of par) {
      const r = img.parentElement.getBoundingClientRect();
      if (r.bottom < 0 || r.top > vh) continue;
      const p = (r.top + r.height / 2 - vh / 2) / vh; // -1..1 around centre
      img.style.transform = `translateY(${(-6 + p * -8).toFixed(2)}%)`;
    }
    if (tl) {
      const r = tl.getBoundingClientRect();
      const prog = Math.min(1, Math.max(0, (vh * 0.85 - r.top) / (vh * 0.6)));
      const lit = Math.round(prog * steps.length);
      steps.forEach((li, i) => li.classList.toggle("lit", reduce || i < lit));
      if (fill) fill.style.width = (reduce ? 100 : prog * 100) + "%";
    }
  }
  addEventListener("scroll", () => { if (!ticking) { ticking = true; requestAnimationFrame(frame); } }, { passive: true });
  addEventListener("resize", frame); frame();

  // impact counters: real totals from the platform, refreshed every minute
  const fmt = (n) => Math.round(n).toLocaleString("en-IN");
  const plural = (n, word) => fmt(n) + " " + word + (n === 1 ? "" : "s");
  function animate(el, to) {
    const from = +(el.dataset.now || 0);
    el.dataset.now = to;
    if (reduce || from === to) { el.textContent = fmt(to); return; }
    const t0 = performance.now(), dur = from ? 900 : 1600;
    const tick = (t) => {
      const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
      el.textContent = fmt(from + (to - from) * e);
      if (k < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }
  const statsBox = $("#stats");
  let statsSeen = false, latest = null;
  function paint() {
    if (!latest || !statsSeen) return;
    $$("#stats .count").forEach((el) => animate(el, latest[el.dataset.key] || 0));
  }
  function showImpact(d) {
    latest = d;
    const empty = !d.donations_completed;
    statsBox.removeAttribute("aria-busy");
    $("#impact-error").hidden = true;
    statsBox.hidden = empty;
    $("#impact-empty").hidden = !empty;
    if (empty) {
      $("#impact-empty-text").textContent = (d.restaurants || d.ngos)
        ? plural(d.restaurants, "restaurant") + " and " + plural(d.ngos, "NGO") + " are ready. The very first meal saved could be yours."
        : "No donations have been completed yet. The very first meal saved could be yours.";
    }
    const kg = $("#kg-extra");
    kg.hidden = !(d.kg_delivered > 0);
    if (d.kg_delivered > 0) kg.textContent = "+ " + d.kg_delivered.toLocaleString("en-IN") + " kg of food";
    const parts = [];
    if (d.now_waiting) parts.push(plural(d.now_waiting, "donation") + " waiting for pickup");
    if (d.now_on_the_way) parts.push(fmt(d.now_on_the_way) + " on the way");
    $("#impact-live").hidden = !parts.length;
    if (parts.length) $("#impact-live-text").textContent = "Right now: " + parts.join(" · ");
    paint();
  }
  // The free server sleeps when idle and needs up to a minute to wake: keep trying every 8 s for about
  // 2 minutes, saying so, before showing the error.
  let wakeTries = 0, wakeTimer = null;
  async function loadImpact() {
    clearTimeout(wakeTimer);
    try {
      const r = await fetch("/api/impact", { headers: { Accept: "application/json" } });
      if (!r.ok) throw new Error(String(r.status));
      wakeTries = 0;
      showImpact(await r.json());
    } catch {
      if (latest) return;
      statsBox.hidden = true;
      const err = $("#impact-error");
      err.hidden = false;
      if (++wakeTries <= 15) {
        err.textContent = "Loading the latest numbers - the server is waking up, this can take up to a minute...";
        wakeTimer = setTimeout(loadImpact, 8000);
      } else {
        err.textContent = "Impact numbers are unavailable right now. Please check back soon.";
      }
    }
  }
  new IntersectionObserver((entries, obs) => {
    if (entries.some((e) => e.isIntersecting)) { statsSeen = true; paint(); obs.disconnect(); }
  }, { threshold: 0.3 }).observe($("#impact"));
  loadImpact();
  setInterval(() => { if (!document.hidden) loadImpact(); }, 60000);

  $("#year").textContent = new Date().getFullYear();

  // futures: open one card at a time; it moves on by itself every 6 s until someone picks a card
  const fut = $("#fut");
  if (fut) {
    const cards = [...fut.querySelectorAll(".fut-card")];
    let at = 0, timer = null, paused = false;
    const open = (i) => {
      at = (i + cards.length) % cards.length;
      cards.forEach((c, k) => { c.classList.toggle("on", k === at); c.setAttribute("aria-expanded", String(k === at)); });
    };
    const loop = () => { clearInterval(timer); if (!reduce) timer = setInterval(() => { if (!paused && !document.hidden) open(at + 1); }, 6000); };
    cards.forEach((c, k) => {
      c.addEventListener("click", () => { open(k); loop(); });
      c.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(k); loop(); } });
      c.addEventListener("mouseenter", () => { if (matchMedia("(hover: hover)").matches) { open(k); paused = true; } });
    });
    fut.addEventListener("mouseleave", () => { paused = false; loop(); });
    loop();
  }

  // impact: the photo behind the numbers slides slower than the page, so it seems to move inside its frame
  const impactSec = $("#impact");
  if (impactSec && !reduce) {
    let busy = false;
    const slide = () => {
      busy = false;
      const r = impactSec.getBoundingClientRect();
      if (r.bottom < 0 || r.top > innerHeight) return;
      const k = (r.top + r.height / 2 - innerHeight / 2) / (innerHeight / 2 + r.height / 2);   // -1 .. 1
      impactSec.style.setProperty("--py", (k * r.height * 0.3).toFixed(1) + "px");
    };
    addEventListener("scroll", () => { if (!busy) { busy = true; requestAnimationFrame(slide); } }, { passive: true });
    addEventListener("resize", slide);
    slide();
  }

  // closing: size the big name to the screen width; its letters rise as the footer slides away and uncovers it
  const big = $(".bigname"), word = $(".bigname-word"), foot = $(".foot");
  if (big && word && foot) {
    const fit = () => {
      word.style.fontSize = "100px";
      const room = big.clientWidth - parseFloat(getComputedStyle(big).paddingLeft) * 2;
      const parts = [...word.querySelectorAll(".bw")];
      const stacked = parts.length > 1 && parts[1].offsetTop > parts[0].offsetTop;   // phones: one word per line
      const need = stacked ? Math.max(...parts.map((p) => p.offsetWidth)) : word.scrollWidth;
      word.style.fontSize = Math.max(28, Math.floor((100 * room) / need)) + "px";
    };
    const check = () => {
      const shown = innerHeight - foot.getBoundingClientRect().bottom;   // how much of the name is uncovered
      big.classList.toggle("in", shown > big.offsetHeight * 0.35);
    };
    fit(); check();
    addEventListener("resize", () => { fit(); check(); });
    addEventListener("scroll", check, { passive: true });
    if (document.fonts) document.fonts.ready.then(fit);
  }
})();

// back-to-top button: appears after the first screen
(function () {
  const b = document.getElementById("to-top");
  if (!b) return;
  const on = () => b.classList.toggle("show", scrollY > innerHeight * 0.9);
  addEventListener("scroll", on, { passive: true }); on();
  b.addEventListener("click", () => scrollTo({ top: 0, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }));
})();
