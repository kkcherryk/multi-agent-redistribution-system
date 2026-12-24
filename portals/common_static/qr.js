// Small QR code maker (byte text, error level M, versions 1-10). Nothing is sent anywhere to draw a code.
(function () {
  const ECC = [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26], BLOCKS = [0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5];
  const mul = (x, y) => { let z = 0; for (let i = 7; i >= 0; i--) { z = (z << 1) ^ ((z >>> 7) * 0x11d); z ^= ((y >>> i) & 1) * x; } return z; };
  function rawBits(v) {
    let r = (16 * v + 128) * v + 64;
    if (v >= 2) { const n = Math.floor(v / 7) + 2; r -= (25 * n - 10) * n - 55; if (v >= 7) r -= 36; }
    return r;
  }
  const dataBytes = (v) => Math.floor(rawBits(v) / 8) - ECC[v] * BLOCKS[v];
  function remainder(data, degree) {
    const gen = Array(degree - 1).fill(0).concat(1);
    let root = 1;
    for (let i = 0; i < degree; i++) {
      for (let j = 0; j < degree; j++) { gen[j] = mul(gen[j], root); if (j + 1 < degree) gen[j] ^= gen[j + 1]; }
      root = mul(root, 2);
    }
    const out = Array(degree).fill(0);
    for (const b of data) { const f = b ^ out.shift(); out.push(0); gen.forEach((g, i) => { out[i] ^= mul(g, f); }); }
    return out;
  }

  function modules(text) {
    const bytes = [...new TextEncoder().encode(text)];
    let v = 1;
    while (v <= 10 && 4 + (v < 10 ? 8 : 16) + bytes.length * 8 > dataBytes(v) * 8) v++;
    if (v > 10) throw new Error("Too long for a QR code");
    const bits = [], put = (val, n) => { for (let i = n - 1; i >= 0; i--) bits.push((val >>> i) & 1); };
    put(4, 4); put(bytes.length, v < 10 ? 8 : 16); bytes.forEach((b) => put(b, 8));
    const cap = dataBytes(v) * 8;
    put(0, Math.min(4, cap - bits.length)); put(0, (8 - bits.length % 8) % 8);
    for (let pad = 0xec; bits.length < cap; pad ^= 0xec ^ 0x11) put(pad, 8);
    const data = [];
    for (let i = 0; i < bits.length; i += 8) data.push(bits.slice(i, i + 8).reduce((a, b) => a * 2 + b, 0));
    // split into blocks, add error correction, interleave
    const total = Math.floor(rawBits(v) / 8), nb = BLOCKS[v], ec = ECC[v], short = nb - total % nb, len = Math.floor(total / nb);
    const blocks = [];
    for (let i = 0, k = 0; i < nb; i++) {
      const d = data.slice(k, k + len - ec + (i < short ? 0 : 1)); k += d.length;
      const e = remainder(d, ec); if (i < short) d.push(null);
      blocks.push(d.concat(e));
    }
    const all = [];
    for (let i = 0; i < blocks[0].length; i++) for (const b of blocks) if (b[i] !== null) all.push(b[i]);

    const size = v * 4 + 17, m = Array.from({ length: size }, () => Array(size).fill(false)), fixed = m.map((r) => r.slice());
    const set = (x, y, on) => { if (x >= 0 && y >= 0 && x < size && y < size) { m[y][x] = !!on; fixed[y][x] = true; } };
    for (let i = 0; i < size; i++) { set(6, i, i % 2 === 0); set(i, 6, i % 2 === 0); }
    for (const [cx, cy] of [[3, 3], [size - 4, 3], [3, size - 4]])
      for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) { const d = Math.max(Math.abs(dx), Math.abs(dy)); set(cx + dx, cy + dy, d !== 2 && d !== 4); }
    if (v > 1) {
      const n = Math.floor(v / 7) + 2, step = Math.ceil((v * 4 + 4) / (n * 2 - 2)) * 2, pos = [6];
      for (let p = size - 7; pos.length < n; p -= step) pos.splice(1, 0, p);
      pos.forEach((px, i) => pos.forEach((py, j) => {
        if ((i === 0 && j === 0) || (i === 0 && j === n - 1) || (i === n - 1 && j === 0)) return;
        for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) set(px + dx, py + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
      }));
    }
    const format = (mask) => {
      let rem = mask; for (let i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
      const f = (mask << 10 | rem) ^ 0x5412, bit = (i) => (f >>> i) & 1;   // level M = 00
      for (let i = 0; i <= 5; i++) set(8, i, bit(i));
      set(8, 7, bit(6)); set(8, 8, bit(7)); set(7, 8, bit(8));
      for (let i = 9; i < 15; i++) set(14 - i, 8, bit(i));
      for (let i = 0; i < 8; i++) set(size - 1 - i, 8, bit(i));
      for (let i = 8; i < 15; i++) set(8, size - 15 + i, bit(i));
      set(8, size - 8, true);
    };
    format(0);
    if (v >= 7) {
      let rem = v; for (let i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
      const b = v << 12 | rem;
      for (let i = 0; i < 18; i++) { const a = size - 11 + i % 3, c = Math.floor(i / 3); set(a, c, (b >>> i) & 1); set(c, a, (b >>> i) & 1); }
    }
    let i = 0;
    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (let vert = 0; vert < size; vert++) for (let j = 0; j < 2; j++) {
        const x = right - j, y = ((right + 1) & 2) === 0 ? size - 1 - vert : vert;
        if (!fixed[y][x] && i < all.length * 8) { m[y][x] = !!((all[i >>> 3] >>> (7 - (i & 7))) & 1); i++; }
      }
    }
    const MASKS = [(x, y) => (x + y) % 2, (x, y) => y % 2, (x) => x % 3, (x, y) => (x + y) % 3,
      (x, y) => (Math.floor(x / 3) + Math.floor(y / 2)) % 2, (x, y) => x * y % 2 + x * y % 3,
      (x, y) => (x * y % 2 + x * y % 3) % 2, (x, y) => ((x + y) % 2 + x * y % 3) % 2];
    const flip = (k) => { for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) if (!fixed[y][x] && MASKS[k](x, y) === 0) m[y][x] = !m[y][x]; };
    const penalty = () => {
      let p = 0, dark = 0;
      const lines = m.concat(m[0].map((_, x) => m.map((r) => r[x])));
      for (const l of lines) {
        let run = 1;
        for (let k = 1; k <= size; k++) { if (k < size && l[k] === l[k - 1]) run++; else { if (run >= 5) p += run - 2; run = 1; } }
        p += 40 * ((l.map((b) => (b ? 1 : 0)).join("").match(/(?=00001011101|10111010000)/g) || []).length);
      }
      for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
        dark += m[y][x];
        if (x && y && m[y][x] === m[y - 1][x] && m[y][x] === m[y][x - 1] && m[y][x] === m[y - 1][x - 1]) p += 3;
      }
      return p + Math.floor(Math.abs(dark * 20 - size * size * 10) / (size * size)) * 10;
    };
    let best = 0, low = Infinity;
    for (let k = 0; k < 8; k++) { format(k); flip(k); const p = penalty(); if (p < low) { low = p; best = k; } flip(k); }
    format(best); flip(best);
    return m;
  }

  // Draws text as an SVG element (always dark on white, so phones can read it).
  function svg(text, label) {
    const m = modules(text), n = m.length + 8, NS = "http://www.w3.org/2000/svg";
    const s = document.createElementNS(NS, "svg");
    s.setAttribute("viewBox", `0 0 ${n} ${n}`); s.setAttribute("role", "img"); s.setAttribute("aria-label", label || "QR code");
    s.setAttribute("shape-rendering", "crispEdges");
    const bg = document.createElementNS(NS, "rect");
    bg.setAttribute("width", n); bg.setAttribute("height", n); bg.setAttribute("fill", "#fff");
    const p = document.createElementNS(NS, "path");
    p.setAttribute("d", m.map((r, y) => r.map((on, x) => (on ? `M${x + 4} ${y + 4}h1v1h-1z` : "")).join("")).join(""));
    p.setAttribute("fill", "#111");
    s.append(bg, p);
    return s;
  }
  window.FRSQr = { modules, svg };
})();
