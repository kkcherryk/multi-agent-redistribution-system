// Page language: English and the 22 languages of the Indian Constitution's Eighth Schedule.
// Every page is written in English; this file swaps the text it knows and leaves the rest in English. All of it happens
// in the browser, from files on this site: no name, address or message is sent to a translation service.
(function () {
  const LANGS = [["en", "English"], ["as", "অসমীয়া"], ["bn", "বাংলা"], ["gu", "ગુજરાતી"], ["hi", "हिन्दी"], ["kn", "ಕನ್ನಡ"],
    ["ml", "മലയാളം"], ["mr", "मराठी"], ["ne", "नेपाली"], ["or", "ଓଡ଼ିଆ"], ["pa", "ਪੰਜਾਬੀ"], ["ta", "தமிழ்"], ["te", "తెలుగు"], ["ur", "اردو"]];
  // Fewer sources to check these against, so they are shown as drafts until a native speaker has read them.
  const DRAFT = [["brx", "बर'"], ["doi", "डोगरी"], ["ks", "کٲشُر"], ["kok", "कोंकणी"], ["mai", "मैथिली"], ["mni", "ꯃꯩꯇꯩꯂꯣꯟ"],
    ["sa", "संस्कृतम्"], ["sat", "ᱥᱟᱱᱛᱟᱲᱤ"], ["sd", "سنڌي"]];
  const RTL = ["ur", "ks", "sd"], KEY = "frs_language", ATTRS = ["placeholder", "aria-label", "title"];
  const known = (c) => LANGS.concat(DRAFT).some(([k]) => k === c);
  let saved = null;
  try { saved = localStorage.getItem(KEY); } catch { /* storage switched off */ }
  const lang = known(saved) ? saved : "en";
  let t = (s) => s;
  const seen = new WeakMap();   // text node -> { from, to }

  function text(node) {
    const p = node.parentElement;
    if (!p || /^(SCRIPT|STYLE|TEXTAREA)$/.test(p.tagName) || p.closest("[translate=no]")) return;
    const was = seen.get(node);
    if (was && node.data === was.to) return;
    const to = t(node.data);
    seen.set(node, { from: node.data, to });
    if (to !== node.data) node.data = to;
  }
  function attrs(e) {
    for (const a of ATTRS) {
      const v = e.getAttribute(a);
      if (v) { const to = t(v); if (to !== v) e.setAttribute(a, to); }
    }
  }
  function walk(root) {
    if (root.nodeType === 3) return text(root);
    if (root.nodeType !== 1) return;
    attrs(root);
    const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    while (w.nextNode()) w.currentNode.nodeType === 3 ? text(w.currentNode) : attrs(w.currentNode);
  }

  const ready = (async () => {
    document.documentElement.lang = lang;
    if (lang === "en") return;
    if (RTL.includes(lang)) document.documentElement.dir = "rtl";
    try { t = self.FRSTranslator(await (await fetch(`/static/common/lang/${lang}.json`)).json()); } catch { return; }
    const go = () => {
      walk(document.body);
      new MutationObserver((ms) => { for (const m of ms) {
        if (m.type === "characterData") text(m.target);
        else if (m.type === "attributes") attrs(m.target);
        else m.addedNodes.forEach(walk);
      } }).observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
    };
    if (document.body && document.readyState !== "loading") go();
    else await new Promise((r) => document.addEventListener("DOMContentLoaded", () => { go(); r(); }));
  })();

  function picker() {
    const s = document.createElement("select");
    s.id = "lang-pick"; s.setAttribute("aria-label", "Language"); s.setAttribute("translate", "no");
    const add = (to, [code, name]) => { const o = document.createElement("option"); o.value = code; o.textContent = name; o.lang = code; to.append(o); };
    LANGS.forEach((l) => add(s, l));
    const g = document.createElement("optgroup"); g.label = "Draft translations";
    DRAFT.forEach((l) => add(g, l));
    s.append(g);
    s.value = lang;
    s.addEventListener("change", async () => {
      try { localStorage.setItem(KEY, s.value); } catch { return; }
      // the service worker cannot read localStorage, so phone alerts find the language here
      try { await (await caches.open("frs-settings")).put("/language", new Response(s.value)); } catch { /* http page */ }
      location.reload();
    });
    return s;
  }

  window.FRSI18n = { t: (s) => t(s), lang, ready, picker,
    // the English text of an element, whatever language is on screen
    source: (e) => { let out = ""; const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT); while (w.nextNode()) { const r = seen.get(w.currentNode); out += r && r.to === w.currentNode.data ? r.from : w.currentNode.data; } return out; } };
})();
