// Sign-in screen for all portals: email/phone + password, create account, forgot/reset password,
// one-time codes by email, and Continue with Google (only when the server has a Google client ID).
(function () {
  const $ = (id) => document.getElementById(id);
  const ui = window.FRS;
  const views = () => document.querySelectorAll("#auth .auth-view");

  let show = function (view) {
    views().forEach((v) => { v.hidden = v.dataset.view !== view; });
    document.querySelectorAll("#auth .msg").forEach((m) => { m.textContent = ""; m.className = "msg"; });
    const first = document.querySelector(`#auth .auth-view[data-view="${view}"] input`);
    if (first) setTimeout(() => first.focus(), 0);
  };

  async function post(path, body) {
    return ui.api(path, { method: "POST", body: JSON.stringify(body) });
  }

  function busy(form, on) {
    const b = form.querySelector('button[type="submit"]');
    if (b) { b.disabled = on; b.classList.toggle("is-busy", on); }
  }

  // server messages arrive in lower case without a full stop; network trouble gets a plain explanation
  function friendly(msg) {
    msg = String(msg || "");
    if (/failed to fetch|networkerror|load failed|request failed \(5\d\d\)/i.test(msg))
      return "We can't reach the server right now. Please try again in a minute.";
    if (!msg) return "Something went wrong. Please try again.";
    msg = msg.charAt(0).toUpperCase() + msg.slice(1);
    return /[.!?]$/.test(msg) ? msg : msg + ".";
  }

  async function submit(form, msgId, run) {
    busy(form, true);
    const slow = setTimeout(() => wake("slow"), 4000);
    try { await run(); } catch (err) { ui.showMsg(msgId, friendly(err.message)); }
    finally { clearTimeout(slow); wake(null); busy(form, false); }
  }

  function signedIn(acc, form) {
    if (form) form.reset();
    history.replaceState(null, "", location.pathname);  // drop any #reset=... from the address bar
    show("login");
    ui.signedIn(acc);
  }

  // ---- sign in with email or phone number + password
  $("login-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const f = e.target;
    submit(f, "login-msg", async () => signedIn(await post("/login", { email: f.email.value.trim(), password: f.password.value }), f));
  });

  // ---- create account
  if ($("register-form")) {
    $("register-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const f = e.target;
      if (f.password.value !== f.confirm.value) return ui.showMsg("register-msg", "The passwords don't match.");
      submit(f, "register-msg", async () => {
        const acc = await post("/register", {
          display_name: f.display_name.value.trim(), email: f.email.value.trim(), phone: f.phone.value.trim() || null, password: f.password.value });
        f.reset(); regDone(acc);
      });
    });
  }

  // ---- forgot password: email a reset link
  $("forgot-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const f = e.target;
    submit(f, "forgot-msg", async () => {
      const r = await post("/password/forgot", { email: f.email.value.trim() });
      ui.showMsg("forgot-msg", r.detail + " Check your inbox (and spam folder).", true);
    });
  });

  // ---- reset link opened: choose a new password
  let resetToken = null;
  $("reset-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const f = e.target;
    if (f.password.value !== f.confirm.value) return ui.showMsg("reset-msg", "The passwords don't match.");
    submit(f, "reset-msg", async () => signedIn(await post("/password/reset", { token: resetToken, password: f.password.value }), f));
  });

  // ---- SMS code: first send, then check
  let codeSent = false;
  function codeStep(sent) {
    codeSent = sent;
    $("code-step").hidden = !sent;
    $("c-code").required = sent;
    $("code-submit").textContent = sent ? "Sign in" : "Send code";
    if (sent) setTimeout(() => $("c-code").focus(), 0);
  }
  async function sendCode() {
    const r = await post("/login/code/start", { identifier: $("c-phone").value.trim() });
    ui.showMsg("code-msg", r.detail, true);
    codeStep(true);
  }
  $("code-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const f = e.target;
    submit(f, "code-msg", async () => {
      if (!codeSent) return sendCode();
      signedIn(await post("/login/code/verify", { identifier: f.identifier.value.trim(), code: f.code.value.trim() }), f);
    });
  });
  $("code-resend").addEventListener("click", (e) => { e.preventDefault(); submit($("code-form"), "code-msg", sendCode); });
  $("c-phone").addEventListener("input", () => { if (codeSent) codeStep(false); });

  // ---- links between the views
  document.querySelectorAll("#auth [data-go]").forEach((a) => a.addEventListener("click", (e) => {
    e.preventDefault();
    if (a.dataset.go === "code") { codeStep(false); if ($("l-email").value.trim()) $("c-phone").value = $("l-email").value.trim(); }
    if (a.dataset.go === "forgot" && $("l-email").value.includes("@")) $("f-email").value = $("l-email").value.trim();
    show(a.dataset.go);
  }));

  // ---- Continue with Google (Google Identity Services)
  function startGoogle(clientId) {
    const holder = $("google-btn");
    const s = document.createElement("script");
    s.src = "https://accounts.google.com/gsi/client";
    s.async = true;
    s.onload = () => {
      google.accounts.id.initialize({
        client_id: clientId,
        callback: (res) => submit($("login-form"), "login-msg",
          async () => signedIn(await post("/login/google", { credential: res.credential }))),
      });
      google.accounts.id.renderButton(holder, { type: "standard", theme: "outline", size: "large", text: "continue_with",
                                                shape: "pill", logo_alignment: "center", width: holder.clientWidth || 320 });
    };
    s.onerror = () => { holder.hidden = true; };
    document.head.append(s);
    holder.hidden = false;
  }

  const slowStart = setTimeout(() => wake("slow"), 2500);
  ui.api("/portal").then((info) => {
    clearTimeout(slowStart); wake(null);
    if (!onFirebase && info.landing_url && kind !== "admin") { home.href = info.landing_url; home.hidden = false; }
    const google = !!info.google_client_id, code = info.code_sign_in !== false;
    $("auth-alt").hidden = !(google || code);
    $("code-open").hidden = !code;
    if (google) startGoogle(info.google_client_id);
  }).catch((err) => { clearTimeout(slowStart); if (/fetch|network|load failed|\(5\d\d\)/i.test(err.message)) wake("down"); else wake(null); });

  // ================= extras: wake-up notice, home link, portal tabs, password eye, caps lock, sign-up steps
  const auth = $("auth");
  const kind = document.body.dataset.portal;
  const onFirebase = !!window.FRS_DEPLOY;
  const el = (tag, attrs, html) => { const n = ui.el(tag, attrs || {}); if (html !== undefined) n.innerHTML = html; return n; };
  const ICON = {
    eye: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>',
    eyeOff: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 3l18 18M10.6 5.1A10.8 10.8 0 0 1 12 5c6.4 0 10 7 10 7a17.6 17.6 0 0 1-3.2 4.1M6.6 6.6C3.9 8.4 2 12 2 12s3.6 7 10 7c1.9 0 3.6-.6 5-1.5M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg>',
    back: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19 12H5M11 6l-6 6 6 6"/></svg>',
    check: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
  };

  // --- top of the card: back to the main site, a "server is waking up" notice, Restaurant / NGO tabs
  const top = el("div", { class: "auth-top" });
  const home = el("a", { class: "auth-home", href: onFirebase ? "/" : "#" }, ICON.back + "<span>Back to home</span>");
  if (!onFirebase || kind === "admin") home.hidden = true;
  top.append(home);
  const notice = el("div", { class: "wake", role: "status", hidden: "" });
  function wake(state) {
    if (!state) { if (notice.dataset.state !== "down") notice.hidden = true; return; }
    notice.dataset.state = state;
    notice.hidden = false;
    notice.innerHTML = state === "down"
      ? '<b>We can\'t reach the server right now.</b><span>Please try again in a minute.</span><button type="button" class="wake-retry">Try again</button>'
      : '<i class="wake-spin" aria-hidden="true"></i><span><b>Waking up the server...</b> It sleeps when nobody uses it, so the first sign-in can take up to a minute.</span>';
    const r = notice.querySelector(".wake-retry");
    if (r) r.addEventListener("click", () => location.reload());
  }
  if (kind === "restaurant" || kind === "ngo") {
    const tabs = el("div", { class: "portal-tabs", role: "tablist", "aria-label": "Choose your portal" });
    [["restaurant", "Restaurant"], ["ngo", "NGO"]].forEach(([k, label]) => {
      const a = el("a", { role: "tab", class: "portal-tab" + (k === kind ? " on" : ""), "aria-selected": String(k === kind),
                          href: onFirebase ? "/" + k + "/" : "#" }, `<i class="dot-${k}"></i>${label}`);
      if (k !== kind) a.addEventListener("click", (e) => {
        if (!onFirebase) return e.preventDefault();
        const view = [...views()].find((v) => !v.hidden);
        if (view && view.dataset.view === "register") { e.preventDefault(); location.href = "/" + k + "/#register"; }
      });
      tabs.append(a);
    });
    if (onFirebase) top.append(tabs);
  }
  auth.prepend(notice);
  auth.prepend(top);

  // --- every password box: show/hide button and a Caps Lock warning
  auth.querySelectorAll('input[type="password"]').forEach((input) => {
    const wrap = el("span", { class: "pw-wrap" });
    input.replaceWith(wrap);
    const eye = el("button", { type: "button", class: "pw-eye", "aria-label": "Show password", "aria-pressed": "false" }, ICON.eye);
    wrap.append(input, eye);
    eye.addEventListener("click", () => {
      const showing = input.type === "text";
      input.type = showing ? "password" : "text";
      eye.innerHTML = showing ? ICON.eye : ICON.eyeOff;
      eye.setAttribute("aria-label", showing ? "Show password" : "Hide password");
      eye.setAttribute("aria-pressed", String(!showing));
      input.focus();
    });
    const caps = el("p", { class: "caps", hidden: "" }, "Caps Lock is on");
    wrap.after(caps);
    const check = (e) => { if (e.getModifierState) caps.hidden = !e.getModifierState("CapsLock"); };
    input.addEventListener("keydown", check);
    input.addEventListener("keyup", check);
    input.addEventListener("blur", () => { caps.hidden = true; });
  });

  // --- sign-up in two short steps, with live checks and a success screen
  let regAcc = null, goStep = () => {};
  function regDone(acc) {
    regAcc = acc;
    show("done");
  }
  const rf = $("register-form");
  if (rf) {
    const regView = rf.closest(".auth-view");
    const steps = el("ol", { class: "reg-steps", "aria-label": "Sign-up steps" },
      "<li><i>1</i><span>Your details</span></li><li><i>2</i><span>Password</span></li><li><i>3</i><span>Done</span></li>");
    regView.querySelector(".auth-sub").after(steps);

    const kids = [...rf.children];
    const submitBtn = rf.querySelector('button[type="submit"]');
    const split = kids.indexOf(rf.querySelector('label[for="r-pass"]'));
    const s1 = el("div", { class: "reg-step", "data-step": "1" });
    const s2 = el("div", { class: "reg-step", "data-step": "2", hidden: "" });
    kids.slice(0, split).forEach((n) => s1.append(n));
    kids.slice(split, kids.indexOf(submitBtn)).forEach((n) => s2.append(n));
    const next = el("button", { type: "button", class: "primary" }, "Continue");
    s1.append(next);
    const row = el("div", { class: "reg-actions" });
    const back = el("button", { type: "button", class: "reg-back" }, ICON.back + "Back");
    row.append(back, submitBtn);
    s2.append(row);
    rf.prepend(s1, s2);

    // a small line under a field: ok (green) or a problem (red)
    const note = (input) => {
      let n = input.parentElement.classList.contains("pw-wrap") ? input.parentElement.nextElementSibling : input.nextElementSibling;
      if (!n || !n.classList.contains("field-note")) {
        n = el("p", { class: "field-note", "aria-live": "polite" });
        (input.parentElement.classList.contains("pw-wrap") ? input.parentElement : input).after(n);
      }
      return n;
    };
    const say = (input, text, ok) => {
      const n = note(input);
      n.innerHTML = text ? (ok ? ICON.check : "") + "<span>" + text + "</span>" : "";
      n.className = "field-note" + (text ? (ok ? " good" : " bad") : "");
      input.classList.toggle("is-bad", !!text && !ok);
      input.setAttribute("aria-invalid", String(!!text && !ok));
    };

    const name = $("r-name"), email = $("r-email"), phone = $("r-phone"), pass = $("r-pass"), confirm = $("r-confirm");
    const phoneOk = (v) => { const d = v.replace(/[\s()-]/g, "").replace(/^\+?91(?=\d{10}$)/, "").replace(/^0(?=\d{10}$)/, ""); return /^[6-9]\d{9}$/.test(d); };
    const checks = {
      name: () => name.value.trim().length >= 2 ? "" : "Enter at least 2 letters.",
      email: () => email.value.trim() && email.checkValidity() ? "" : "Enter a valid email, like name@example.com.",
      phone: () => !phone.value.trim() || phoneOk(phone.value) ? "" : "Enter a 10-digit Indian mobile number, like 98765 43210.",
    };
    const run = (k, input, okText) => { const bad = checks[k](); say(input, bad || okText, !bad); return !bad; };
    name.addEventListener("blur", () => name.value && run("name", name, ""));
    email.addEventListener("blur", () => email.value && run("email", email, "Looks good"));
    phone.addEventListener("blur", () => run("phone", phone, phone.value.trim() ? "Looks good" : ""));
    [name, email, phone].forEach((i) => i.addEventListener("input", () => { if (i.classList.contains("is-bad")) say(i, ""); }));

    // password strength: length, upper and lower case, a number, a symbol
    const hint = $("r-pass-hint");
    const meter = el("div", { class: "pw-meter", "aria-hidden": "true" }, "<i></i><i></i><i></i><i></i>");
    hint.before(meter);
    const LEVEL = ["", "Weak", "Fair", "Good", "Strong"];
    pass.addEventListener("input", () => {
      const v = pass.value;
      let score = 0;
      if (v.length >= 8) score++;
      if (v.length >= 12) score++;
      if (/[a-z]/.test(v) && /[A-Z]/.test(v)) score++;
      if (/\d/.test(v)) score++;
      if (/[^A-Za-z0-9]/.test(v)) score++;
      if (v.length < 8) score = Math.min(score, 1);
      const lvl = v ? Math.max(1, Math.min(4, score)) : 0;
      meter.dataset.level = lvl;
      hint.textContent = !v ? "At least 8 characters." : v.length < 8 ? `At least 8 characters (${8 - v.length} more).`
        : `${LEVEL[lvl]} password${lvl < 3 ? " - add a number, a symbol or capital letters." : "."}`;
      hint.className = "field-hint" + (v ? " lvl-" + lvl : "");
      if (confirm.value) matchCheck();
    });
    const matchCheck = () => {
      if (!confirm.value) return say(confirm, "");
      say(confirm, confirm.value === pass.value ? "Passwords match" : "Passwords don't match yet.", confirm.value === pass.value);
    };
    confirm.addEventListener("input", matchCheck);

    goStep = (n) => {
      s1.hidden = n !== 1; s2.hidden = n !== 2;
      steps.querySelectorAll("li").forEach((li, i) => {
        li.classList.toggle("on", i + 1 === n);
        li.classList.toggle("done", i + 1 < n);
      });
      const first = (n === 1 ? s1 : s2).querySelector("input");
      if (first) setTimeout(() => first.focus(), 0);
    };
    next.addEventListener("click", () => {
      const ok = [run("name", name, ""), run("email", email, "Looks good"), run("phone", phone, phone.value.trim() ? "Looks good" : "")];
      if (ok.every(Boolean)) { $("register-msg").textContent = ""; goStep(2); }
      else (ok[0] ? ok[1] ? phone : email : name).focus();
    });
    s1.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.tagName === "INPUT") { e.preventDefault(); next.click(); } });
    back.addEventListener("click", () => goStep(1));
    goStep(1);

    // success screen
    const who = kind === "ngo" ? "organisation" : "restaurant";
    const done = el("div", { class: "auth-view reg-done", "data-view": "done", hidden: "" },
      `<div class="done-badge">${ICON.check}</div>
       <h2 class="auth-title">Application sent!</h2>
       <p class="auth-sub">Thank you for joining. Here is what happens next:</p>
       <ol class="next-list">
         <li><b>The host reviews your ${who}</b><span>Usually within a day.</span></li>
         <li><b>You get an email</b><span>As soon as your account is verified.</span></li>
         <li><b>Meanwhile, finish your profile</b><span>Add your address and documents from the dashboard.</span></li>
       </ol>
       <button type="button" class="primary" id="done-go">Go to my dashboard</button>`);
    auth.append(done);
    $("done-go").addEventListener("click", () => {
      history.replaceState(null, "", location.pathname);
      const acc = regAcc; regAcc = null;
      show("login"); ui.signedIn(acc);
    });
  }

  // re-run the step setup whenever the sign-up view opens
  const plainShow = show;
  show = (view) => { plainShow(view); if (view === "register") goStep(1); };

  // a reset link looks like  https://portal/#reset=<token>
  const m = location.hash.match(/^#reset=([\w.-]+)$/);
  if (m) { resetToken = m[1]; show("reset"); } else show(location.hash === "#register" && $("register-form") ? "register" : "login");
})();
