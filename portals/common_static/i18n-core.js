// Shared by the pages and the service worker: looks text up in one language's list.
// Entries may hold {0}, {1}: "{0} min left" also matches "35 min left".
(function (g) {
  const norm = (s) => s.replace(/\s+/g, " ").trim().toLowerCase();
  g.FRSTranslator = function (dict) {
    const exact = new Map(), patterns = [];
    for (const [en, tr] of Object.entries(dict)) {
      if (!/\{\d\}/.test(en)) { exact.set(norm(en), tr); continue; }
      const order = [], re = en.split(/\{(\d)\}/).map((p, i) => (i % 2 ? (order.push(p), "(.+?)") : p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))).join("");
      patterns.push([new RegExp("^" + re + "$", "is"), order, tr]);
    }
    patterns.sort((a, b) => b[1].length - a[1].length);   // "5 h 0 min left" must not match "{0} min left"
    return function t(text) {
      const m = /^(\s*(?:[✓●★]\s*)?)([\s\S]*?)(\s*)$/.exec(text), core = m[2];
      if (!core) return text;
      const hit = exact.get(norm(core));
      if (hit) return m[1] + hit + m[3];
      for (const [re, order, tr] of patterns) {
        const f = re.exec(core);
        if (f) return m[1] + tr.replace(/\{(\d)\}/g, (_, n) => { const v = f[order.indexOf(n) + 1]; return exact.get(norm(v)) || v; }) + m[3];
      }
      return text;
    };
  };
})(self);
