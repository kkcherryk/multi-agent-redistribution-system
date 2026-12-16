// Success popup with falling ribbons: "Pickup accepted" for restaurants, "Food delivered" for NGOs.
// FRSCelebrate.show({ title, text, icon: "truck" | "heart" }) - closes by itself, on OK, Esc or a click outside.
(function () {
  const COLORS = ["#1a7f37", "#f0a020", "#1f6feb", "#d4537e", "#7f77dd", "#e24b4a"];
  const ICONS = {
    truck: '<path d="M3 6h11v9H3z"/><path d="M14 9h4l3 3v3h-7z"/><circle cx="7" cy="17" r="2"/><circle cx="17" cy="17" r="2"/>',
    heart: '<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z"/>',
  };
  const CSS = `
.frs-cele{position:fixed;inset:0;z-index:9999;display:flex;align-items:center;justify-content:center;background:rgba(18,32,26,.35)}
.frs-cele canvas{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
.frs-cele .box{position:relative;z-index:1;background:#fff;color:#1d2420;border-radius:16px;padding:26px 24px 20px;width:min(340px,88vw);text-align:center;box-shadow:0 12px 40px rgba(0,0,0,.18);animation:frsPop .5s ease-out both}
.frs-cele .ic{width:68px;height:68px;border-radius:50%;background:#e3f4e8;display:flex;align-items:center;justify-content:center;margin:0 auto}
.frs-cele .ic svg{width:36px;height:36px;fill:none;stroke:#1a7f37;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.frs-cele h2{margin:14px 0 6px;font-size:1.3rem}
.frs-cele p{margin:0;color:#5d675f;font-size:.95rem;line-height:1.5}
.frs-cele .badge{display:inline-flex;gap:6px;align-items:center;margin-top:14px;padding:4px 12px;border-radius:999px;background:#e3f4e8;color:#0f5a27;font-size:.85rem;font-weight:600}
.frs-cele button{margin-top:16px;width:100%}
@keyframes frsPop{0%{transform:scale(.6);opacity:0}70%{transform:scale(1.05);opacity:1}100%{transform:scale(1)}}`;

  function ribbons(canvas) {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const ctx = canvas.getContext("2d");
    const w = (canvas.width = innerWidth), h = (canvas.height = innerHeight);
    const ps = Array.from({ length: Math.min(140, Math.round(w / 8)) }, (_, i) => ({
      x: Math.random() * w, y: -20 - Math.random() * h, vy: 2 + Math.random() * 2.5,
      a: Math.random() * 6, va: 0.04 + Math.random() * 0.08, len: 14 + Math.random() * 14, c: COLORS[i % COLORS.length],
    }));
    let frames = 0;
    (function loop() {
      if (!canvas.isConnected) return;
      ctx.clearRect(0, 0, w, h);
      for (const p of ps) {
        p.y += p.vy; p.a += p.va; p.x += Math.sin(p.a) * 1.2;
        ctx.strokeStyle = p.c; ctx.lineWidth = 4; ctx.lineCap = "round";
        ctx.beginPath(); ctx.moveTo(p.x, p.y);
        ctx.quadraticCurveTo(p.x + Math.sin(p.a) * 10, p.y + p.len / 2, p.x, p.y + p.len);
        ctx.stroke();
      }
      if (++frames < 300) requestAnimationFrame(loop); else ctx.clearRect(0, 0, w, h);
    })();
  }

  function show({ title, text, icon = "truck", badge = "Confirmed" }) {
    if (!document.getElementById("frs-cele-css")) {
      const st = document.createElement("style");
      st.id = "frs-cele-css"; st.textContent = CSS;
      document.head.append(st);
    }
    document.querySelector(".frs-cele")?.remove();
    const wrap = document.createElement("div");
    wrap.className = "frs-cele";
    wrap.setAttribute("role", "dialog");
    wrap.setAttribute("aria-modal", "true");
    wrap.setAttribute("aria-labelledby", "frs-cele-t");
    const canvas = document.createElement("canvas");
    const box = document.createElement("div");
    box.className = "box";
    box.innerHTML = `<div class="ic"><svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[icon] || ICONS.truck}</svg></div>` +
      `<h2 id="frs-cele-t"></h2><p></p><div class="badge">&#10003; <span></span></div>` +
      `<button type="button" class="primary">OK</button>`;
    box.querySelector("h2").textContent = title;
    box.querySelector("p").textContent = text || "";
    box.querySelector(".badge span").textContent = badge;
    wrap.append(canvas, box);
    document.body.append(wrap);

    const before = document.activeElement;
    const close = () => {
      clearTimeout(timer);
      document.removeEventListener("keydown", onKey);
      wrap.remove();
      if (before && before.focus) before.focus();
    };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    const timer = setTimeout(close, 7000);
    box.querySelector("button").addEventListener("click", close);
    wrap.addEventListener("click", (e) => { if (e.target === wrap) close(); });
    document.addEventListener("keydown", onKey);
    box.querySelector("button").focus();
    ribbons(canvas);
  }

  window.FRSCelebrate = { show };
})();
