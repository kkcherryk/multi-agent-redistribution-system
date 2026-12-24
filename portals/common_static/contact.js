// Who is on the other side of a pickup: name, trust score, a Call button and a two-way chat.
// Used by the restaurant's food list and the NGO's pickups. The chat window lives outside the lists, so it
// stays open while they refresh, and it asks for new messages every few seconds while it is open.
(function () {
  const CSS = `
.contact{border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin:10px 0;background:var(--card)}
.contact .who{font-weight:600;overflow-wrap:anywhere}.contact .by{color:var(--muted);font-size:.9rem;overflow-wrap:anywhere}
.contact .trust{display:inline-block;margin-top:6px;padding:2px 10px;border-radius:999px;font-size:.85rem;font-weight:600;background:#e8f1fb;color:#123a5a}
.contact .acts{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px;align-items:center}
.contact .acts a,.contact .acts button{display:inline-flex;align-items:center;justify-content:center;min-height:44px;width:auto;margin:0;padding:0 16px;border-radius:10px;font-weight:600;text-decoration:none}
.contact .acts a{border:1px solid var(--ok);color:var(--ok);background:var(--card)}
.contact .new{margin-left:8px;min-width:22px;padding:1px 7px;border-radius:999px;background:#fff;color:#b42318;font-size:.8rem;text-align:center}
.frs-chat{position:fixed;inset:0;z-index:9000;display:flex;align-items:center;justify-content:center;background:rgba(18,32,26,.35);padding:16px}
.frs-chat .box{display:flex;flex-direction:column;width:min(480px,100%);height:min(640px,100%);background:#fff;color:#1d2420;border-radius:16px;overflow:hidden;box-shadow:0 12px 40px rgba(0,0,0,.18)}
.frs-chat .top{display:flex;gap:10px;align-items:flex-start;justify-content:space-between;padding:14px 16px;border-bottom:1px solid #dfe3dc}
.frs-chat h2{margin:0;font-size:1.1rem;overflow-wrap:anywhere}.frs-chat .sub{font-size:.85rem;color:#5d675f;overflow-wrap:anywhere}
.frs-chat .x{flex:none;width:44px;height:44px;margin:0;padding:0}
.frs-chat .log{flex:1;overflow:auto;padding:14px 16px;background:#f6f7f4;display:flex;flex-direction:column;gap:8px}
.frs-chat .m{max-width:82%;align-self:flex-start;background:#fff;border:1px solid #dfe3dc;border-radius:14px 14px 14px 4px;padding:8px 12px;white-space:pre-wrap;overflow-wrap:anywhere}
.frs-chat .m.me{align-self:flex-end;background:#dcebfa;border-color:#bcd6ef;border-radius:14px 14px 4px 14px}
.frs-chat .m small{display:block;margin-top:3px;font-size:.75rem;color:#56625a}
.frs-chat .empty{margin:auto;text-align:center;color:#5d675f}
.frs-chat form{display:flex;gap:8px;padding:12px 16px;border-top:1px solid #dfe3dc;align-items:flex-end}
.frs-chat textarea{flex:1;min-height:44px;max-height:120px;resize:none;margin:0;font-size:16px}
.frs-chat form button{flex:none;width:auto;min-height:44px;margin:0}
.frs-chat .msg{margin:0;padding:0 16px}.frs-chat .msg:not(:empty){padding-bottom:10px}
@media(max-width:600px){.frs-chat{padding:0}.frs-chat .box{width:100%;height:100%;border-radius:0}}`;
  const POLL_MS = 4000;
  const time = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  function h(tag, attrs, text) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function style() {
    if (document.getElementById("frs-contact-css")) return;
    document.head.append(h("style", { id: "frs-contact-css" }, CSS));
  }

  function badge(b, n) {
    b.querySelector(".new")?.remove();
    if (n) b.append(h("span", { class: "new", "aria-label": `${n} new` }, String(n)));
  }
  // Updates the numbers on buttons already on the page, without redrawing the forms around them.
  function refresh(items) {
    const open = document.querySelector(".frs-chat")?.dataset.listing;
    for (const b of document.querySelectorAll("button[data-chat]")) {
      const it = items.find((i) => i.id === b.dataset.chat);
      if (it) badge(b, it.id === open ? 0 : it.chat_unread);
    }
  }

  // p: { listingId, name, person, phone, trust: {score, level}, unread }
  function box(ui, p) {
    style();
    const c = h("div", { class: "contact" });
    c.append(h("div", { class: "who", translate: "no" }, p.name));
    if (p.person) c.append(h("div", { class: "by", translate: "no" }, p.person));
    if (p.phone) c.append(h("div", { class: "by", translate: "no" }, p.phone));
    if (p.trust) c.append(h("span", { class: "trust" }, `Trust ${Math.round(p.trust.score)}/100 · ${p.trust.level}`));
    const acts = h("div", { class: "acts" });
    if (p.phone) acts.append(h("a", { href: "tel:" + p.phone.replace(/[^\d+]/g, "") }, "Call"));
    const b = h("button", { type: "button", class: "primary" }, "Chat");
    b.dataset.chat = p.listingId;
    badge(b, p.unread);
    b.addEventListener("click", () => { badge(b, 0); open(ui, p.listingId); });
    acts.append(b);
    if (!p.phone) acts.append(h("span", { class: "note" }, "No phone number given. Use chat."));
    c.append(acts);
    return c;
  }

  function open(ui, listingId) {
    style();
    document.querySelector(".frs-chat")?.frsClose();
    const before = document.activeElement;
    const wrap = h("div", { class: "frs-chat", role: "dialog", "aria-modal": "true", "aria-labelledby": "frs-chat-t", "data-listing": listingId });
    const sheet = h("div", { class: "box" }), top = h("div", { class: "top" }), titles = h("div");
    const title = h("h2", { id: "frs-chat-t", translate: "no" }, "Chat"), sub = h("div", { class: "sub", translate: "no" });
    const x = h("button", { type: "button", class: "x", "aria-label": "Close" }, "✕");
    titles.append(title, sub); top.append(titles, x);
    const log = h("div", { class: "log", role: "log", "aria-live": "polite", tabindex: "0" });
    log.append(h("p", { class: "empty" }, "Loading…"));
    const form = h("form"), text = h("textarea", { rows: "1", maxlength: "500", placeholder: "Write a message", "aria-label": "Write a message" });
    const go = h("button", { type: "submit", class: "primary" }, "Send"), msg = h("div", { class: "msg", role: "status" });
    form.append(text, go);
    sheet.append(top, log, form, msg); wrap.append(sheet); document.body.append(wrap);

    let timer, shown = "", closed = false, over = false;
    const close = () => {
      closed = true; clearTimeout(timer); wrap.remove(); document.removeEventListener("keydown", onKey);
      if (before && before.isConnected) before.focus();
      if (ui.refreshInbox) ui.refreshInbox();
    };
    wrap.frsClose = close;
    const onKey = (e) => {
      if (e.key === "Escape") close();
      if (e.key !== "Tab") return;                       // keep the keyboard inside the window
      const f = [x, log, ...(form.hidden ? [] : [text, go])], i = f.indexOf(document.activeElement);
      e.preventDefault(); f[(i + (e.shiftKey ? -1 : 1) + f.length) % f.length].focus();
    };
    document.addEventListener("keydown", onKey);
    x.addEventListener("click", close);
    wrap.addEventListener("click", (e) => { if (e.target === wrap) close(); });

    // The pickup was given back, cancelled or handed to someone else while this window was open.
    function ended() {
      if (over || closed) return;
      over = true; clearTimeout(timer);
      text.disabled = go.disabled = true;
      form.hidden = true; form.style.display = "none";
      log.querySelector(".empty")?.remove();
      msg.textContent = "This pickup has ended, so the chat is closed."; msg.className = "msg"; msg.style.paddingTop = "12px";
      x.focus();
      window.dispatchEvent(new Event("frs-pickup-ended"));   // the page drops the old pickup
    }

    function show(d) {
      title.textContent = d.other.name;
      sub.textContent = [d.other.person, d.food].filter(Boolean).join(" · ");
      form.hidden = !d.open; form.style.display = d.open ? "" : "none";
      if (!d.open) { msg.textContent = "This pickup is finished, so the chat is closed."; msg.className = "msg"; }
      const key = JSON.stringify(d.messages);
      if (key === shown) return;
      const atEnd = !shown || log.scrollHeight - log.scrollTop - log.clientHeight < 60;
      shown = key;
      log.replaceChildren();
      if (!d.messages.length) log.append(h("p", { class: "empty" }, "No messages yet. Only the two of you can read this chat."));
      for (const m of d.messages) {
        const b = h("div", { class: "m" + (m.mine ? " me" : ""), translate: "no" }, m.body);
        b.append(h("small", {}, time(m.sent_at) + (m.mine && m.seen ? " · Seen" : "")));
        log.append(b);
      }
      if (atEnd) log.scrollTop = log.scrollHeight;
    }
    async function poll() {
      try {
        if (!document.hidden || !shown) {
          const d = await ui.api(`/listings/${listingId}/chat`);
          if (closed || over) return;
          show(d);
          if (msg.dataset.net) { msg.textContent = ""; delete msg.dataset.net; }
        }
      } catch (e) {
        if (closed || over) return;
        if (e.status === 404) return ended();
        msg.textContent = e.message; msg.className = "msg err"; msg.dataset.net = "1";
      }
      if (over) return;
      timer = setTimeout(poll, POLL_MS);
    }
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = text.value.trim();
      if (!body || go.disabled) return;
      go.disabled = true; msg.textContent = ""; msg.className = "msg";
      try {
        const d = await ui.api(`/listings/${listingId}/chat`, { method: "POST", body: JSON.stringify({ body }) });
        text.value = ""; show(d); log.scrollTop = log.scrollHeight;
      } catch (err) {
        if (err.status === 404) return ended();
        msg.textContent = err.message; msg.className = "msg err";
      }
      go.disabled = false; text.focus();
    });
    text.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
    });
    text.focus();
    poll();
  }

  window.FRSContact = { box, open, refresh };
})();
