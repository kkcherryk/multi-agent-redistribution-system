// Host portal chatbot (RAG): a chat bubble at the bottom right. Answers come from this system's rules, guide and
// live records through the Groq model, with numbered sources; without an AI key it falls back to the basic answers.
(function () {
  const STORE = "frs-host-chat";
  const MAX_SENT = 12;        // earlier messages sent along, for follow-up questions
  let ui = null, fab = null, panel = null, els = {}, busy = false, info = null;
  let state = { owner: null, messages: [] };   // messages: {role, content, sources?, note?, mode?}

  const ICON = {
    chat: '<svg viewBox="0 0 24 24"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/><path d="M8.5 11h.01M12 11h.01M15.5 11h.01"/></svg>',
    close: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg>',
    clear: '<svg viewBox="0 0 24 24"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>',
    send: '<svg viewBox="0 0 24 24"><path d="M4 12 20 4l-6 16-3-7-7-1z"/></svg>',
  };

  function css() {
    if (document.getElementById("frs-chat-css")) return;
    const s = document.createElement("style");
    s.id = "frs-chat-css";
    s.textContent = `
body:not(.app) .frs-chat-fab, body:not(.app) .frs-chat{display:none !important}
.frs-chat-fab{position:fixed;right:18px;bottom:18px;z-index:850;width:58px;height:58px;margin:0;padding:0;border-radius:50%;
  background:var(--accent,#1f6feb);border:0;color:#fff;box-shadow:0 8px 24px rgba(0,0,0,.25);cursor:pointer;
  display:flex;align-items:center;justify-content:center}
.frs-chat-fab svg{width:28px;height:28px;stroke:#fff;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.frs-chat-fab[aria-expanded="true"]{display:none}
.frs-chat{position:fixed;right:18px;bottom:18px;z-index:850;width:min(410px,calc(100vw - 24px));
  height:min(620px,calc(100vh - 36px));background:#fff;border:1px solid var(--line,#dfe3dc);border-radius:16px;
  box-shadow:0 16px 40px rgba(0,0,0,.22);display:flex;flex-direction:column;overflow:hidden;font-size:.92rem}
.frs-chat[hidden]{display:none}
@media (max-width:600px){.frs-chat{inset:0;width:auto;height:auto;border-radius:0;border:0}}
.frs-chat .ch-head{display:flex;align-items:center;gap:8px;padding:12px 10px 12px 16px;background:var(--accent,#1f6feb);color:#fff}
.frs-chat .ch-head b{flex:1;font-size:1rem}
.frs-chat .ch-mode{font-size:.72rem;padding:2px 8px;border-radius:999px;background:rgba(255,255,255,.22);white-space:nowrap}
.frs-chat .ch-icon{width:34px;height:34px;margin:0;padding:0;border:0;border-radius:8px;background:transparent;color:#fff;
  display:inline-flex;align-items:center;justify-content:center;cursor:pointer}
.frs-chat .ch-icon:hover{background:rgba(255,255,255,.18)}
.frs-chat svg{width:18px;height:18px;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.frs-chat .ch-list{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:10px;background:#f6f8f5}
.frs-chat .ch-msg{max-width:88%;padding:9px 12px;border-radius:14px;line-height:1.45;white-space:normal;word-wrap:break-word}
.frs-chat .ch-msg p{margin:0 0 6px}.frs-chat .ch-msg p:last-child{margin:0}
.frs-chat .ch-msg ul{margin:4px 0 6px;padding-left:18px}
.frs-chat .ch-user{align-self:flex-end;background:var(--accent,#1f6feb);color:#fff;border-bottom-right-radius:4px}
.frs-chat .ch-bot{align-self:flex-start;background:#fff;border:1px solid var(--line,#dfe3dc);border-bottom-left-radius:4px}
.frs-chat .ch-cite{display:inline-block;margin:0 1px;padding:0 5px;min-width:0;width:auto;border-radius:6px;font-size:.72rem;
  vertical-align:super;line-height:1.4;background:#e8eefc;color:#1f4fb4;border:0;cursor:pointer}
.frs-chat .ch-src{margin-top:8px;border-top:1px dashed var(--line,#dfe3dc);padding-top:6px}
.frs-chat .ch-src-title{font-size:.75rem;color:var(--muted,#5d675f);margin-bottom:4px}
.frs-chat .ch-chip{display:block;width:100%;text-align:left;margin:3px 0 0;padding:5px 8px;border-radius:8px;
  font-size:.78rem;background:#f3f5f1;border:1px solid var(--line,#dfe3dc);cursor:pointer;color:inherit}
.frs-chat .ch-chip .k{font-weight:700;margin-right:4px}
.frs-chat .ch-chip .t{display:none;margin-top:4px;color:var(--muted,#5d675f);font-size:.78rem;line-height:1.35}
.frs-chat .ch-chip.open .t{display:block}.frs-chat .ch-chip.flash{outline:2px solid var(--accent,#1f6feb)}
.frs-chat .ch-note{margin-top:6px;font-size:.74rem;color:var(--muted,#5d675f)}
.frs-chat .ch-hello{color:var(--muted,#5d675f);font-size:.88rem;margin:0 0 4px}
.frs-chat .ch-sugs{display:flex;flex-wrap:wrap;gap:6px}
.frs-chat .ch-sug{margin:0;width:auto;padding:6px 10px;border-radius:999px;font-size:.8rem;background:#fff;
  border:1px solid var(--line,#dfe3dc);cursor:pointer;color:inherit}
.frs-chat .ch-dots span{display:inline-block;width:7px;height:7px;margin:0 2px;border-radius:50%;background:#9aa39c;
  animation:frsdot 1s infinite ease-in-out}
.frs-chat .ch-dots span:nth-child(2){animation-delay:.15s}.frs-chat .ch-dots span:nth-child(3){animation-delay:.3s}
@keyframes frsdot{0%,80%,100%{opacity:.3;transform:translateY(0)}40%{opacity:1;transform:translateY(-3px)}}
@media (prefers-reduced-motion:reduce){.frs-chat .ch-dots span{animation:none}}
.frs-chat .ch-form{display:flex;gap:8px;align-items:flex-end;padding:10px;border-top:1px solid var(--line,#dfe3dc);background:#fff}
.frs-chat .ch-form textarea{flex:1;margin:0;resize:none;max-height:120px;min-height:40px;padding:9px 12px;border-radius:12px;
  font:inherit;border:1px solid var(--line,#dfe3dc)}
.frs-chat .ch-send{width:42px;height:42px;margin:0;padding:0;border-radius:12px;background:var(--accent,#1f6feb);border:0;
  color:#fff;display:inline-flex;align-items:center;justify-content:center;cursor:pointer}
.frs-chat .ch-send:disabled{opacity:.5;cursor:default}
.frs-chat .ch-err{color:var(--err,#b42318);font-size:.8rem;padding:0 12px 6px;background:#fff}`;
    document.head.append(s);
  }

  // ---- saved conversation (this browser tab only)
  function load(owner) {
    try { const s = JSON.parse(sessionStorage.getItem(STORE) || "null"); if (s && s.owner === owner) state = s; else state = { owner, messages: [] }; }
    catch { state = { owner, messages: [] }; }
  }
  function save() { try { sessionStorage.setItem(STORE, JSON.stringify(state)); } catch {} }

  // ---- safe rendering of the model's text: paragraphs, "- " lists, **bold**, and [n] citation buttons
  function inline(text, parent, msgEl) {
    const parts = text.split(/(\*\*[^*]+\*\*|\[\d{1,2}\])/g);
    for (const p of parts) {
      if (!p) continue;
      const bold = p.match(/^\*\*([^*]+)\*\*$/);
      const cite = p.match(/^\[(\d{1,2})\]$/);
      if (bold) parent.append(Object.assign(document.createElement("strong"), { textContent: bold[1] }));
      else if (cite && msgEl) {
        const b = document.createElement("button");
        b.type = "button"; b.className = "ch-cite"; b.textContent = cite[1]; b.title = "Show source " + cite[1];
        b.addEventListener("click", () => {
          const chip = msgEl.querySelector(`.ch-chip[data-n="${cite[1]}"]`);
          if (!chip) return;
          chip.classList.add("open", "flash"); chip.scrollIntoView({ block: "nearest", behavior: "smooth" });
          setTimeout(() => chip.classList.remove("flash"), 1200);
        });
        parent.append(b);
      } else parent.append(document.createTextNode(p));
    }
  }

  function rich(text, msgEl) {
    const frag = document.createDocumentFragment();
    let list = null;
    for (const raw of text.split("\n")) {
      const line = raw.trim();
      if (!line) { list = null; continue; }
      const item = line.match(/^(?:[-*•]|\d+[.)])\s+(.*)$/);
      if (item) {
        if (!list) { list = document.createElement("ul"); frag.append(list); }
        const li = document.createElement("li"); inline(item[1], li, msgEl); list.append(li);
      } else {
        list = null;
        const p = document.createElement("p"); inline(line, p, msgEl); frag.append(p);
      }
    }
    return frag;
  }

  function bubble(m) {
    const d = document.createElement("div");
    d.className = "ch-msg " + (m.role === "user" ? "ch-user" : "ch-bot");
    if (m.role === "user") { d.textContent = m.content; return d; }
    d.append(rich(m.content, d));
    if (m.sources && m.sources.length) {
      const box = document.createElement("div"); box.className = "ch-src";
      box.append(Object.assign(document.createElement("div"), { className: "ch-src-title", textContent: "Sources" }));
      for (const s of m.sources) {
        const c = document.createElement("button");
        c.type = "button"; c.className = "ch-chip"; c.dataset.n = s.n;
        const k = Object.assign(document.createElement("span"), { className: "k", textContent: s.n });
        c.append(k, document.createTextNode(s.title || "Source"));
        if (s.text) {
          c.append(Object.assign(document.createElement("div"), { className: "t", textContent: s.text }));
          c.addEventListener("click", () => c.classList.toggle("open"));
        }
        box.append(c);
      }
      d.append(box);
    }
    if (m.note) d.append(Object.assign(document.createElement("div"), { className: "ch-note", textContent: m.note }));
    return d;
  }

  function hello() {
    const wrap = document.createElement("div");
    wrap.className = "ch-msg ch-bot";
    wrap.append(Object.assign(document.createElement("p"), { className: "ch-hello",
      textContent: "Hi! Ask me about food posts, pickups, NGOs, trust scores, help requests or the platform's rules. " +
                   "I answer from this system's own records and show where each fact comes from." }));
    const sugs = document.createElement("div"); sugs.className = "ch-sugs";
    for (const q of (info && info.suggestions) || []) {
      const b = document.createElement("button");
      b.type = "button"; b.className = "ch-sug"; b.textContent = q;
      b.addEventListener("click", () => send(q));
      sugs.append(b);
    }
    wrap.append(sugs);
    return wrap;
  }

  function render() {
    els.list.replaceChildren();
    if (!state.messages.length) els.list.append(hello());
    for (const m of state.messages) els.list.append(bubble(m));
    els.list.scrollTop = els.list.scrollHeight;
  }

  function setMode() {
    els.mode.textContent = info ? (info.ai ? "AI · Groq" : "Basic mode") : "";
    els.mode.title = info && info.ai ? `Answers written by ${info.model} from this system's records`
                                     : "No AI key on the server: rule-based answers only";
  }

  async function send(text) {
    const msg = (text ?? els.input.value).trim();
    if (msg.length < 2 || busy) return;
    busy = true; els.send.disabled = true; els.err.textContent = "";
    const history = state.messages.slice(-MAX_SENT).map((m) => ({ role: m.role, content: m.content.slice(0, 4000) }));
    state.messages.push({ role: "user", content: msg });
    els.input.value = ""; grow(); render();
    const typing = document.createElement("div");
    typing.className = "ch-msg ch-bot ch-dots"; typing.setAttribute("aria-label", "Thinking");
    typing.innerHTML = "<span></span><span></span><span></span>";
    els.list.append(typing); els.list.scrollTop = els.list.scrollHeight;
    try {
      const r = await ui.api("/assistant/chat", { method: "POST", body: JSON.stringify({ message: msg, history }) });
      state.messages.push({ role: "assistant", content: r.answer, sources: r.sources, note: r.note, mode: r.mode });
      save();
    } catch (e) {
      state.messages.pop();             // let them send the same question again
      els.input.value = msg; grow();
      els.err.textContent = e.message;
    } finally {
      busy = false; els.send.disabled = false; render(); els.input.focus();
    }
  }

  function grow() { els.input.style.height = "auto"; els.input.style.height = Math.min(120, els.input.scrollHeight) + "px"; }

  function open(show) {
    panel.hidden = !show;
    fab.setAttribute("aria-expanded", String(show));
    if (show) { render(); setTimeout(() => els.input.focus(), 30); } else fab.focus();
  }

  function build() {
    css();
    fab = document.createElement("button");
    fab.type = "button"; fab.className = "frs-chat-fab"; fab.innerHTML = ICON.chat;
    fab.title = "Ask the assistant"; fab.setAttribute("aria-label", "Open the assistant chat");
    fab.setAttribute("aria-expanded", "false");
    fab.addEventListener("click", () => open(true));

    panel = document.createElement("section");
    panel.className = "frs-chat"; panel.hidden = true;
    panel.setAttribute("role", "dialog"); panel.setAttribute("aria-label", "Assistant chat");
    const head = document.createElement("div"); head.className = "ch-head";
    const title = Object.assign(document.createElement("b"), { textContent: "Assistant" });
    els.mode = Object.assign(document.createElement("span"), { className: "ch-mode" });
    const clear = Object.assign(document.createElement("button"), { type: "button", className: "ch-icon", innerHTML: ICON.clear,
                                                                    title: "Start a new chat" });
    clear.setAttribute("aria-label", "Start a new chat");
    clear.addEventListener("click", () => { state.messages = []; save(); els.err.textContent = ""; render(); });
    const close = Object.assign(document.createElement("button"), { type: "button", className: "ch-icon", innerHTML: ICON.close,
                                                                    title: "Close" });
    close.setAttribute("aria-label", "Close the chat");
    close.addEventListener("click", () => open(false));
    head.append(title, els.mode, clear, close);

    els.list = document.createElement("div"); els.list.className = "ch-list"; els.list.setAttribute("aria-live", "polite");
    els.err = document.createElement("div"); els.err.className = "ch-err"; els.err.setAttribute("role", "alert");
    const form = document.createElement("form"); form.className = "ch-form";
    els.input = document.createElement("textarea");
    els.input.rows = 1; els.input.maxLength = 500; els.input.placeholder = "Ask about food, NGOs, rules…";
    els.input.setAttribute("aria-label", "Your question");
    els.input.addEventListener("input", grow);
    els.input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
    els.send = Object.assign(document.createElement("button"), { type: "submit", className: "ch-send", innerHTML: ICON.send,
                                                                 title: "Send" });
    els.send.setAttribute("aria-label", "Send");
    form.addEventListener("submit", (e) => { e.preventDefault(); send(); });
    form.append(els.input, els.send);
    panel.append(head, els.list, els.err, form);
    panel.addEventListener("keydown", (e) => { if (e.key === "Escape") open(false); });
    document.body.append(fab, panel);
  }

  window.FRSChat = {
    async init(helpers, account) {
      ui = helpers;
      if (!fab) build();
      load(account && account.id);
      try { info = await ui.api("/assistant/chat"); } catch { info = null; }
      setMode();
      if (!panel.hidden) render();
    },
    open: () => fab && open(true),
  };
})();
