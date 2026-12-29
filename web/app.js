/* Ship dashboard. Plain JavaScript, no build step, no third-party code. */
(function () {
  "use strict";
  const $ = (s, el) => (el || document).querySelector(s);
  const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const I = window.icon;
  const S = { me: null, csrf: "", ai: {}, version: "", timers: [], es: null, sideOpen: false };

  // ---- api ---------------------------------------------------------------------------------------
  async function api(method, path, body) {
    const opt = { method, headers: {}, credentials: "same-origin" };
    if (S.csrf) opt.headers["X-CSRF-Token"] = S.csrf;
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    const r = await fetch(path, opt);
    const ct = r.headers.get("content-type") || "";
    let data = null;
    if (ct.includes("json")) { try { data = await r.json(); } catch (e) { data = null; } } else data = await r.text();
    if (r.status === 401 && !path.startsWith("/api/login") && !path.startsWith("/api/setup")) { S.me = null; boot(); throw new Error("Please sign in again."); }
    if (!r.ok) throw new Error((data && (data.error || data.detail)) || "Something went wrong. Please try again.");
    return data;
  }
  const get = (p) => api("GET", p), post = (p, b) => api("POST", p, b || {}), put = (p, b) => api("PUT", p, b), del = (p) => api("DELETE", p), patch = (p, b) => api("PATCH", p, b);

  function toast(msg, bad) {
    const t = document.createElement("div");
    t.className = "toast" + (bad ? " bad" : "");
    t.innerHTML = I(bad ? "alert" : "check", "sm") + `<span>${esc(msg)}</span>`;
    $("#toasts").appendChild(t);
    setTimeout(() => t.remove(), bad ? 7000 : 3200);
  }
  const fail = (e) => toast(e.message || String(e), true);
  const ago = (ts) => {
    const ur = window.RDI18N && RDI18N.lang === "ur";
    if (!ts) return ur ? "کبھی نہیں" : "never";
    const s = Date.now() / 1000 - ts;
    if (s < 45) return ur ? "ابھی" : "just now";
    if (s < 3600) return ur ? Math.floor(s / 60) + " منٹ پہلے" : Math.floor(s / 60) + " min ago";
    if (s < 86400) return ur ? Math.floor(s / 3600) + " گھنٹے پہلے" : Math.floor(s / 3600) + " h ago";
    return new Date(ts * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  };
  const dur = (a, b) => { if (!a || !b) return ""; const s = Math.round(b - a); return s < 60 ? s + "s" : Math.floor(s / 60) + "m " + (s % 60) + "s"; };
  const STATUS = {
    live: ["live", "Live"], deploying: ["busy", "Updating"], building: ["busy", "Building"], starting: ["busy", "Starting"], queued: ["busy", "Queued"],
    failed: ["bad", "Failed"], stopped: ["", "Stopped"], new: ["", "Not deployed"], cancelled: ["", "Cancelled"], replaced: ["", "Replaced"],
    online: ["live", "Online"], "waiting-for-key": ["warn", "Waiting for key"], "docker-missing": ["warn", "Needs Docker"], unknown: ["", "Not checked"],
  };
  const pill = (st) => { const [c, l] = STATUS[st] || ["", st]; return `<span class="pill ${c}">${esc(l)}</span>`; };
  const busy = (btn, on, label) => { if (!btn) return; if (on) { btn.dataset.html = btn.innerHTML; btn.disabled = true; btn.innerHTML = `<span class="spin"></span>${esc(label || "Working")}`; } else { btn.disabled = false; if (btn.dataset.html) btn.innerHTML = btn.dataset.html; } };
  const can = (role) => ({ viewer: 0, developer: 1, admin: 2, owner: 3 }[S.me && S.me.role] || 0) >= ({ viewer: 0, developer: 1, admin: 2, owner: 3 }[role]);
  async function copy(text) { try { await navigator.clipboard.writeText(text); toast("Copied"); } catch (e) { toast("Couldn't copy. Select the text and copy it.", true); } }
  const kindIcon = (a) => a.kind === "git" ? "git" : a.kind === "image" ? "box" : (a.template && /postgres|mysql|maria|redis|valkey|mongo/.test(a.template) ? "db" : "store");
  const kindTile = (a) => a.kind === "git" ? "g" : a.kind === "image" ? "b" : "a";
  const domainUrl = (d) => (d.https ? "https://" : "http://") + d.host;
  function clearTimers() { S.timers.forEach(clearInterval); S.timers = []; if (S.es) { S.es.close(); S.es = null; } }

  // ---- modal -------------------------------------------------------------------------------------
  function modal(title, body, opts) {
    opts = opts || {};
    const root = $("#modal-root");
    root.innerHTML = `<div class="overlay"><div class="modal ${opts.wide ? "wide" : ""}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <div class="modal-h"><h2 class="grow">${esc(title)}</h2><button class="btn ghost icon sm" data-x aria-label="Close">${I("x")}</button></div>
      <div class="modal-b">${body}</div>${opts.foot ? `<div class="modal-f">${opts.foot}</div>` : ""}</div></div>`;
    const close = () => { root.innerHTML = ""; document.removeEventListener("keydown", onKey); };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", onKey);
    $(".overlay", root).addEventListener("mousedown", (e) => { if (e.target.classList.contains("overlay")) close(); });
    $("[data-x]", root).onclick = close;
    const first = $("input, textarea, select, .btn.primary", root);
    if (first) setTimeout(() => first.focus(), 30);
    return { el: $(".modal", root), close };
  }
  function confirmBox(title, text, okLabel, danger) {
    return new Promise((res) => {
      const m = modal(title, `<p class="soft">${text}</p>`, { foot: `<button class="btn" data-no>Cancel</button><button class="btn ${danger ? "danger solid" : "primary"}" data-ok>${esc(okLabel || "Confirm")}</button>` });
      $("[data-no]", m.el.parentNode.parentNode).onclick = () => { m.close(); res(false); };
      $("[data-ok]", m.el.parentNode.parentNode).onclick = () => { m.close(); res(true); };
    });
  }

  // ---- boot / auth -------------------------------------------------------------------------------
  async function boot() {
    clearTimers();
    let st;
    try { st = await get("/api/state"); } catch (e) { $("#app").innerHTML = `<div class="empty"><h3>Can't reach the server</h3><p>${esc(e.message)}</p></div>`; return; }
    S.ai = st.ai || {}; S.version = st.version;
    if (st.csrf) S.csrf = st.csrf;
    if (st.setup_needed) return authPage("setup");
    if (st.need_2fa) return authPage("2fa");
    if (!st.user) return authPage("login");
    S.me = st.user;
    route();
  }
  function authPage(mode) {
    const forms = {
      setup: `<h2>Set up Ship</h2><p class="soft">Create the owner account. The setup code is printed in the server log and saved in <code>setup-token.txt</code>.</p>
        <form id="f" class="stack" autocomplete="on">
          <label class="field"><span>Setup code</span><input class="input mono" name="setup_code" required autocomplete="off"></label>
          <label class="field"><span>Your name</span><input class="input" name="name" required autocomplete="name"></label>
          <label class="field"><span>Email</span><input class="input" type="email" name="email" required autocomplete="email"></label>
          <label class="field"><span>Password</span><input class="input" type="password" name="password" minlength="12" required autocomplete="new-password"><small>At least 12 characters. A short sentence works well.</small></label>
          <button class="btn primary lg" style="width:100%">Create owner account</button></form>`,
      login: `<h2>Welcome back</h2><p class="soft">Sign in to manage your apps and servers.</p>
        <form id="f" class="stack"><label class="field"><span>Email</span><input class="input" type="email" name="email" required autocomplete="username"></label>
          <label class="field"><span>Password</span><input class="input" type="password" name="password" required autocomplete="current-password"></label>
          <button class="btn primary lg" style="width:100%">Sign in</button></form>`,
      "2fa": `<h2>Two-step sign-in</h2><p class="soft">Enter the 6-digit code from your authenticator app.</p>
        <form id="f" class="stack"><label class="field"><span>Code</span><input class="input mono" name="code" inputmode="numeric" pattern="[0-9 ]{6,7}" maxlength="7" required autocomplete="one-time-code"></label>
          <button class="btn primary lg" style="width:100%">Verify</button></form>`,
    };
    $("#app").innerHTML = `<div class="auth"><div class="art"><div class="row"><div class="brand" style="padding:0;color:#fff"><span class="mark">${I("logo")}</span>Ship</div></div>
      <div><h1>Ship every app to your own servers, without the DevOps.</h1><p>Push to GitHub and it's live with HTTPS. When a build breaks, the AI reads the log and hands you the fix.</p></div>
      <div class="feat"><div>${I("rocket")} Git push to deploy, zero-downtime switches, one-click rollback</div><div>${I("sparkle")} AI build doctor and log reader (DeepSeek)</div>
      <div>${I("store")} n8n, Postgres, WordPress, Evolution API and more in one click</div><div>${I("shield")} Secure by default: 2-step sign-in, encrypted secrets, audit log</div></div></div>
      <div class="form"><div class="box">${forms[mode]}</div></div></div>`;
    $("#f").onsubmit = async (e) => {
      e.preventDefault();
      const btn = $("button", e.target);
      const data = Object.fromEntries(new FormData(e.target).entries());
      busy(btn, true, "Please wait");
      try {
        const r = await post(mode === "setup" ? "/api/setup" : mode === "login" ? "/api/login" : "/api/login/2fa", data);
        if (r.csrf) S.csrf = r.csrf;
        if (r.need_2fa) return authPage("2fa");
        S.me = r.user; location.hash = "#/"; boot();
      } catch (err) { fail(err); busy(btn, false); }
    };
  }

  // ---- shell -------------------------------------------------------------------------------------
  const NAV = [["#/", "home", "Overview"], ["#/apps", "apps", "Apps"], ["#/catalog", "store", "One-click apps"], ["#/servers", "server", "Servers"],
    ["#/security", "shield", "Security"], ["#/activity", "activity", "Activity", "admin"], ["#/settings", "settings", "Settings", "admin"]];
  function shell(active, inner) {
    const initials = (S.me.name || S.me.email).split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
    $("#app").innerHTML = `<div class="shell"><aside class="side ${S.sideOpen ? "open" : ""}" id="side">
      <div class="brand"><span class="mark">${I("logo")}</span><div>Ship<small>v${esc(S.version)}</small></div></div>
      ${can("developer") ? `<a class="btn primary new" href="#/new">${I("plus")} New app</a>` : ""}
      <nav class="nav">${NAV.filter((n) => !n[3] || can(n[3])).map((n) => `<a href="${n[0]}" class="${active === n[0] ? "active" : ""}">${I(n[1])}${n[2]}</a>`).join("")}</nav>
      <div class="side-foot"><div class="row"><span class="avatar">${esc(initials)}</span><div class="grow"><div class="ellipsis" style="font-weight:600;font-size:13px">${esc(S.me.name)}</div><div class="muted ellipsis">${esc(S.me.role)}</div></div>
        <button class="btn ghost icon sm" id="theme" title="Switch light or dark">${I(document.documentElement.dataset.theme === "dark" ? "sun" : "moon")}</button>
        <a class="btn ghost icon sm" href="#/account" title="Your account">${I("user")}</a><button class="btn ghost icon sm" id="logout" title="Sign out">${I("logout")}</button></div>
        <div class="row" style="margin-top:10px"><span class="pill ${S.ai.ready ? "live" : ""}">${S.ai.ready ? "AI on" : "AI off"}</span><span class="muted">${S.ai.ready ? esc(S.ai.model || "") : "Add a DeepSeek key"}</span></div>${window.RDI18N ? `<select class="input lang-pick" id="lang" title="Language" aria-label="Language">${Object.entries(RDI18N.names).map(([k, n]) => `<option value="${k}" ${RDI18N.lang === k ? "selected" : ""}>${n}</option>`).join("")}</select>` : ""}</div>
      </aside><main class="main"><div class="mobile-top"><button class="btn ghost icon" id="menu" aria-label="Menu">${I("apps")}</button><b>Ship</b></div><div class="page" id="page">${inner}</div></main></div>`;
    $("#theme").onclick = () => { const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; document.documentElement.dataset.theme = t; localStorage.setItem("rd-theme", t); $("#theme").innerHTML = I(t === "dark" ? "sun" : "moon"); };
    const lg = $("#lang"); if (lg) lg.onchange = () => RDI18N.set(lg.value);
    $("#logout").onclick = async () => { try { await post("/api/logout"); } catch (e) { /* ignore */ } S.me = null; S.csrf = ""; boot(); };
    $("#menu").onclick = () => { S.sideOpen = !S.sideOpen; $("#side").classList.toggle("open", S.sideOpen); };
    $$("#side a").forEach((a) => a.addEventListener("click", () => { S.sideOpen = false; $("#side").classList.remove("open"); }));
    return $("#page");
  }
  const head = (title, sub, actions, crumb) => `${crumb ? `<div class="crumb">${crumb}</div>` : ""}<div class="page-head"><div class="grow"><h1>${title}</h1>${sub ? `<p>${sub}</p>` : ""}</div>${actions || ""}</div>`;
  const loading = () => `<div class="stack"><div class="skeleton" style="width:40%;height:28px"></div><div class="skeleton" style="height:120px"></div><div class="skeleton" style="height:120px"></div></div>`;

  function route() {
    clearTimers();
    if (!S.me) return boot();
    const h = location.hash.replace(/^#/, "") || "/";
    const p = h.split("/").filter(Boolean);
    const r = {
      "": overview, apps: appsPage, new: newApp, catalog: catalogPage, servers: serversPage, security: securityPage,
      activity: activityPage, settings: settingsPage, account: accountPage,
    };
    if (p[0] === "apps" && p[1]) return appPage(+p[1], p[2] || "deploys", p[3]);
    (r[p[0] || ""] || overview)();
  }
  window.addEventListener("hashchange", route);

  // ---- overview ----------------------------------------------------------------------------------
  async function overview() {
    const page = shell("#/", loading());
    let o, apps;
    try { [o, apps] = await Promise.all([get("/api/overview"), get("/api/apps")]); } catch (e) { return fail(e); }
    const live = o.apps.live || 0, failed = (o.apps.failed || 0), total = apps.length;
    const dw = o.deploys_week, dTotal = Object.values(dw).reduce((a, b) => a + b, 0), dOk = (dw.live || 0) + (dw.replaced || 0);
    const sc = o.security;
    page.innerHTML = head(`Good ${new Date().getHours() < 12 ? "morning" : new Date().getHours() < 18 ? "afternoon" : "evening"}, ${esc((S.me.name || "").split(" ")[0])}`,
      total ? `${live} of ${total} apps are live${failed ? `, ${failed} ${failed > 1 ? "need" : "needs"} attention` : ""}.` : "Deploy your first app in about a minute.",
      can("developer") ? `<a class="btn" href="#/catalog">${I("store")} One-click apps</a><a class="btn primary" href="#/new">${I("plus")} New app</a>` : "") +
      `<div class="grid g4" style="margin-bottom:var(--s-5)">
        <div class="card stat"><div class="k">${I("apps", "sm")} Apps</div><div class="v">${total}</div><div class="s">${live} live</div></div>
        <div class="card stat"><div class="k">${I("rocket", "sm")} Deploys this week</div><div class="v">${dTotal}</div><div class="s">${dTotal ? Math.round(100 * dOk / dTotal) + "% went live" : "No deploys yet"}</div></div>
        <div class="card stat"><div class="k">${I("alert", "sm")} Failing</div><div class="v" style="color:${failed ? "var(--danger)" : "inherit"}">${failed}</div><div class="s">${failed ? "Open one to ask the AI" : "All good"}</div></div>
        <a class="card stat hover" href="#/security"><div class="k">${I("shield", "sm")} Security score</div><div class="v">${sc}<span class="muted" style="font-size:16px">/100</span></div><div class="s">${sc >= 90 ? "Strong" : "See what to fix"}</div></a></div>
      <form class="ai-card" id="askf" style="margin-bottom:var(--s-5)"><div class="row"><span class="tile">${I("sparkle")}</span><input class="input grow" id="askq" placeholder="Ask about your apps and servers, like: what is failing, or what uses the most memory?" autocomplete="off" maxlength="500"><button class="btn ai" id="askb">${I("sparkle")} Ask</button></div><div id="askout"></div></form>
      <div class="grid split2">
        <div class="card"><div class="card-h"><h2 class="grow">Recent deploys</h2><a href="#/apps" class="btn ghost sm">All apps ${I("chevron", "sm")}</a></div>
          <div class="list">${o.recent.length ? o.recent.map((d) => `<a class="li" href="#/apps/${d.app_id}/deploys/${d.id}"><span class="tile ${d.status === "failed" ? "r" : d.status === "live" ? "g" : ""}">${I(d.status === "failed" ? "alert" : "rocket")}</span>
            <div class="grow"><div class="t">${esc(d.app)} <span class="muted" style="font-weight:400">#${d.id}</span></div><div class="d ellipsis">${esc(d.commit_msg || d.trigger)}${d.commit ? ` · <span class="mono">${esc(d.commit.slice(0, 7))}</span>` : ""}</div></div>
            ${pill(d.status)}<span class="muted" style="font-size:12px;min-width:70px;text-align:right">${ago(d.created_at)}</span></a>`).join("") :
            `<div class="empty"><div class="ico">${I("rocket", "lg")}</div><h3>Nothing deployed yet</h3><p>Connect a Git repository or pick a one-click app.</p></div>`}</div></div>
        <div class="card"><div class="card-h"><h2 class="grow">Servers</h2><a href="#/servers" class="btn ghost sm">Manage ${I("chevron", "sm")}</a></div>
          <div class="list" id="srvmini">${o.servers.map(serverMini).join("")}</div></div></div>`;
    $("#askf").onsubmit = async (e) => {
      e.preventDefault(); const q = $("#askq").value.trim(); if (!q) return; const b = $("#askb"); busy(b, true, "Thinking");
      try { const r = await post("/api/ai/ask", { question: q });
        const links = (r.apps || []).map((n) => { const ap = apps.find((x) => x.name === n); return ap ? `<a class="tag" href="#/apps/${ap.id}">${esc(n)}</a>` : ""; }).join(" ");
        $("#askout").innerHTML = `<div class="callout" style="margin-top:12px">${I(r.source === "ai" ? "sparkle" : "info")}<div><div>${esc(r.answer)}</div>${links ? `<div class="row wrap" style="gap:6px;margin-top:8px">${links}</div>` : ""}<small class="muted">${r.source === "ai" ? "Answered by DeepSeek from your live data. It can't change anything." : "Simple answer from your live data. Add a DeepSeek key for full answers."}</small></div></div>`;
      } catch (err) { fail(err); }
      busy(b, false);
    };
    Promise.all(o.servers.filter((s) => s.status !== "waiting-for-key").map((s) => get(`/api/servers/${s.id}/health`).catch(() => null)))
      .then(() => get("/api/servers")).then((sv) => { const el = $("#srvmini"); if (el) el.innerHTML = sv.map(serverMini).join(""); }).catch(() => {});
  }
  function meter(used, total, label) {
    const pct = total ? Math.round(100 * used / total) : 0;
    return `<div><div class="row" style="font-size:12px"><span class="soft">${label}</span><span class="right muted">${total ? pct + "%" : "–"}</span></div><div class="meter ${pct > 90 ? "bad" : pct > 75 ? "warn" : ""}"><i style="width:${pct}%"></i></div></div>`;
  }
  function serverMini(s) {
    const i = s.info || {};
    return `<div class="li" style="display:block"><div class="row"><span class="tile">${I("server")}</span><div class="grow"><div class="t">${esc(s.name)}</div><div class="d">${esc(s.kind === "local" ? "This server" : s.host)}${i.os ? " · " + esc(i.os) : ""}</div></div>${pill(s.status)}</div>
      ${i.mem_total ? `<div class="grid g2" style="margin-top:10px;gap:10px">${meter(i.mem_used, i.mem_total, "Memory")}${meter(i.disk_used, i.disk_total, "Disk")}</div>` : ""}</div>`;
  }

  // ---- apps list ---------------------------------------------------------------------------------
  async function appsPage() {
    const page = shell("#/apps", loading());
    let apps;
    try { apps = await get("/api/apps"); } catch (e) { return fail(e); }
    page.innerHTML = head("Apps", "Everything running on your servers: your code, databases and one-click tools.", can("developer") ? `<a class="btn primary" href="#/new">${I("plus")} New app</a>` : "") +
      (apps.length ? `<div class="row" style="margin-bottom:var(--s-4)"><input class="input" id="q" placeholder="Search apps" style="max-width:320px"></div><div class="grid g3" id="grid">${apps.map(appCard).join("")}</div>` :
        `<div class="card"><div class="empty"><div class="ico">${I("rocket", "lg")}</div><h3>No apps yet</h3><p>Describe what you want, paste a GitHub link, or pick a one-click app.</p><a class="btn primary" href="#/new">${I("plus")} New app</a></div></div>`);
    const q = $("#q");
    if (q) q.oninput = () => { const v = q.value.toLowerCase(); $("#grid").innerHTML = apps.filter((a) => (a.name + " " + (a.source.repo || a.source.image || "")).toLowerCase().includes(v)).map(appCard).join(""); };
  }
  function appCard(a) {
    const d = a.last_deploy;
    const src = a.kind === "git" ? (a.source.repo || "").replace(/^https:\/\/(github\.com\/)?/, "") : (a.source.image || "");
    return `<a class="card hover appcard" href="#/apps/${a.id}"><div class="top"><span class="tile ${kindTile(a)}">${I(kindIcon(a))}</span><div class="grow"><h3 class="ellipsis">${esc(a.name)}${a.pr ? ` <span class="tag">PR #${a.pr}</span>` : ""}</h3><div class="muted ellipsis" style="font-size:12px">${esc(src)}</div></div>${pill(a.status)}</div>
      <div class="meta">${a.domains[0] ? `<span>${I("globe", "sm")}${esc(a.domains[0].host)}</span>` : `<span>${I("lock", "sm")}Private</span>`}${d ? `<span>${I("clock", "sm")}${ago(d.created_at)}</span>` : ""}${d && d.stack ? `<span>${I("box", "sm")}${esc(d.stack)}</span>` : ""}</div></a>`;
  }

  // ---- new app -----------------------------------------------------------------------------------
  async function newApp() {
    const page = shell("", "");
    let servers = [];
    try { servers = await get("/api/servers"); } catch (e) { /* ok */ }
    const srvSel = servers.length > 1 ? `<label class="field"><span>Server</span><select class="input" name="server_id">${servers.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("")}</select></label>` : "";
    page.innerHTML = head("New app", "Pick how you want to start. You can change everything later.", "", `<a href="#/apps">Apps</a>${I("chevron", "sm")}New`) +
      `<div class="seg" id="mode" style="margin-bottom:var(--s-5)"><button data-m="ai" class="on">${I("sparkle", "sm")} Describe it</button><button data-m="git">${I("git", "sm")} Git repository</button><button data-m="image">${I("box", "sm")} Docker image</button><button data-m="catalog">${I("store", "sm")} One-click app</button></div><div id="pane"></div>`;
    const panes = {
      ai: () => `<div class="ai-card"><h3>${I("sparkle")} Tell me what to deploy <span class="badge">AI</span></h3><p class="soft" style="margin:6px 0 14px">For example: <i>"My FastAPI app at github.com/me/shop on the main branch, with a Postgres database and n8n."</i></p>
        <div class="describe"><textarea class="input" id="desc" placeholder="Describe your apps, databases and tools..."></textarea></div>
        <div class="row" style="margin-top:12px"><span class="muted" style="font-size:12px">${S.ai.ready ? "DeepSeek plans it; nothing is created until you approve." : "AI is off, so simple keyword matching is used. Add a DeepSeek key in .env for full planning."}</span><button class="btn ai right" id="plan">${I("sparkle")} Make a plan</button></div></div><div id="planout" style="margin-top:var(--s-5)"></div>`,
      git: () => `<form id="f" class="card card-b" autocomplete="off"><div class="grid g2"><label class="field"><span>Repository address</span><input class="input" name="repo" placeholder="https://github.com/owner/repo" required></label>
          <label class="field"><span>Branch</span><input class="input" name="branch" value="main"></label></div>
        <div class="grid g2"><label class="field"><span>App name</span><input class="input" name="name" placeholder="shop" required pattern="[a-z][a-z0-9-]{1,38}[a-z0-9]"><small>Lowercase letters, numbers and dashes.</small></label>
          <label class="field"><span>Folder inside the repo <span class="muted">(optional)</span></span><input class="input" name="subdir" placeholder="apps/web"></label></div>
        <div class="grid g2"><label class="field"><span>Domain <span class="muted">(optional)</span></span><input class="input" name="domain" placeholder="shop.example.com"><small>Point its DNS A record at your server. HTTPS is automatic.</small></label>
          <label class="field"><span>Access token <span class="muted">(private repos only)</span></span><input class="input" type="password" name="git_token" placeholder="github_pat_..."><small>Read-only access is enough. Stored encrypted.</small></label></div>
        ${srvSel}<div id="det"></div><div class="row"><button type="button" class="btn" id="detect">${I("search")} Check the repository</button><button class="btn primary right">${I("rocket")} Create and deploy</button></div></form>`,
      image: () => `<form id="f" class="card card-b" autocomplete="off"><div class="grid g2"><label class="field"><span>Image</span><input class="input mono" name="image" placeholder="ghcr.io/owner/app:1.0" required></label>
          <label class="field"><span>App name</span><input class="input" name="name" required></label></div>
        <div class="grid g2"><label class="field"><span>Port the app listens on</span><input class="input" type="number" name="port" placeholder="8080"></label><label class="field"><span>Domain <span class="muted">(optional)</span></span><input class="input" name="domain"></label></div>
        ${srvSel}<div class="row"><button class="btn primary right">${I("rocket")} Create and deploy</button></div></form>`,
    };
    const show = (m) => {
      if (m === "catalog") { location.hash = "#/catalog"; return; }
      $$("#mode button").forEach((b) => b.classList.toggle("on", b.dataset.m === m));
      $("#pane").innerHTML = panes[m]();
      if (m === "ai") $("#plan").onclick = () => makePlan(servers);
      if (m === "git" || m === "image") {
        $("#f").onsubmit = async (e) => {
          e.preventDefault();
          const f = Object.fromEntries(new FormData(e.target).entries());
          const body = { kind: m, name: f.name, repo: f.repo, branch: f.branch, subdir: f.subdir, image: f.image, port: f.port || null, git_token: f.git_token || undefined, server_id: f.server_id,
            build_mode: m === "git" ? (f.as_compose ? "compose" : (S.composeSeen ? "detect" : "auto")) : undefined, web_service: f.web_service || undefined,
            env: $$("[data-ev]").filter((i) => i.value).map((i) => ({ key: i.dataset.ev, value: i.value, secret: true })) };
          if (f.domain) body.domains = [f.domain];
          const btn = $("button.primary", e.target); busy(btn, true, "Creating");
          try { const a = await post("/api/apps", body); toast("Deploy started"); location.hash = `#/apps/${a.id}/deploys/${a.deploy_id}`; } catch (err) { fail(err); busy(btn, false); }
        };
      }
      if (m === "git") $("#detect").onclick = async () => {
        const f = Object.fromEntries(new FormData($("#f")).entries());
        if (!f.repo) return toast("Paste the repository address first.", true);
        const b = $("#detect"); busy(b, true, "Reading the repo");
        try {
          const d = await get(`/api/detect?repo=${encodeURIComponent(f.repo)}&branch=${encodeURIComponent(f.branch || "main")}&subdir=${encodeURIComponent(f.subdir || "")}`);
          if (!f.name) $("[name=name]").value = (f.repo.split("/").pop() || "").toLowerCase().replace(/\.git$/, "").replace(/[^a-z0-9-]/g, "-").replace(/^[^a-z]+/, "").slice(0, 40);
          const envs = (d.env_used && d.env_used.names) || [];
          const cp = d.compose; S.composeSeen = !!d.compose_file;
          const composeBox = d.compose_file ? `<div class="card" style="margin-bottom:var(--s-4)"><div class="card-b">
              <label class="row" style="margin-bottom:var(--s-2)"><span class="switch"><input type="checkbox" name="as_compose" ${d.key === "compose" || d.label.startsWith("Docker Compose") ? "checked" : ""}><i></i></span><span><b>Deploy ${esc(d.compose_file)} as a Compose project</b></span></label>
              ${cp ? `<div class="soft" style="font-size:13px;margin:0 0 var(--s-3) 46px">Services: ${cp.services.map((s) => `<span class="tag mono">${esc(s)}</span>`).join(" ")}</div>
                <label class="field" style="margin-left:46px"><span>Web service</span><select class="input" name="web_service">${cp.services.map((s) => `<option ${s === cp.web ? "selected" : ""}>${esc(s)}</option>`).join("")}</select><small>Your domain points at this service. The others stay private to the project.</small></label>`
                : `<div class="callout warn" style="margin-left:46px">${I("alert")}<span>${esc(d.compose_error || "")}</span></div>`}
            </div></div>` : "";
          $("#det").innerHTML = `<div class="callout ${d.found ? "ok" : "warn"}" style="margin-bottom:var(--s-4)">${I(d.found ? "check" : "alert")}<div><b>${esc(d.label)}</b>${d.port ? ` · port ${d.port}` : ""}<div>${d.notes.map(esc).join("<br>")}</div>
            ${d.ai_dockerfile ? `<div style="margin-top:8px">The AI wrote a Dockerfile for it: ${esc(d.ai_dockerfile.explain)}. It's saved on the app when you create it.</div>` : ""}</div></div>${composeBox}
            ${envs.length ? `<div class="field"><span>Variables your code reads (${envs.length})</span><small>Fill in what the app needs. Empty ones are skipped. Values are stored encrypted.</small>
              <div id="envscan">${envs.map((k) => `<div class="envrow" style="grid-template-columns:minmax(140px,1fr) 1.6fr"><input class="input mono" value="${esc(k)}" readonly data-ek><input class="input mono" type="password" data-ev="${esc(k)}" placeholder="value" autocomplete="off"></div>`).join("")}</div></div>` : ""}`;
          S.aiDockerfile = d.ai_dockerfile || null;
        } catch (err) { fail(err); }
        busy(b, false);
      };
    };
    $$("#mode button").forEach((b) => (b.onclick = () => show(b.dataset.m)));
    show("ai");
  }
  async function makePlan(servers) {
    const text = $("#desc").value.trim();
    if (!text) return toast("Describe what you want to deploy.", true);
    const btn = $("#plan"); busy(btn, true, "Planning");
    try {
      const p = await post("/api/ai/plan", { text });
      const icon = (i) => i.type === "git" ? "git" : i.type === "image" ? "box" : "store";
      $("#planout").innerHTML = `<div class="card"><div class="card-h"><h2 class="grow">${esc(p.summary || "Here's the plan")}</h2><span class="tag">${p.source === "ai" ? "Planned by DeepSeek" : "Keyword match"}</span></div><div class="card-b stack">
        ${p.items.map((i, n) => `<label class="plan-item"><input type="checkbox" checked data-n="${n}"><span class="tile ${i.type === "git" ? "g" : i.type === "image" ? "b" : "a"}">${I(icon(i))}</span><div class="grow"><b>${esc(i.name)}</b> <span class="muted">${esc(i.type === "template" ? "one-click " + i.template : i.repo || i.image)}</span><div class="muted" style="font-size:12px">${esc(i.why || "")}${i.link ? ` · connects to ${esc(i.link)}` : ""}${i.env && i.env.length ? ` · needs ${esc(i.env.join(", "))}` : ""}</div></div></label>`).join("")}
        ${p.questions.map((q) => `<div class="callout">${I("info")}<span>${esc(q)}</span></div>`).join("")}${p.problems.map((q) => `<div class="callout warn">${I("alert")}<span>${esc(q)}</span></div>`).join("")}
        ${p.items.length ? `<div class="row"><span class="muted" style="font-size:12px">Databases and tools are created first, then your apps, and connections are filled in for you.</span><button class="btn primary right" id="go">${I("rocket")} Create ${p.items.length} item${p.items.length > 1 ? "s" : ""}</button></div>` : ""}</div></div>`;
      const go = $("#go");
      if (go) go.onclick = async () => {
        busy(go, true, "Creating");
        const pick = p.items.filter((_, n) => $(`[data-n="${n}"]`).checked);
        const order = pick.filter((i) => i.type === "template").concat(pick.filter((i) => i.type !== "template"));
        const made = {}; let firstApp = null;
        for (const i of order) {
          try {
            if (i.type === "template") { const r = await post(`/api/catalog/${i.template}`, { name: i.name }); made[i.name] = r.id; firstApp = firstApp || r.id; }
            else {
              const env = (i.env || []).map((k) => ({ key: k, value: "", secret: true }));
              const r = await post("/api/apps", { kind: i.type, name: i.name, repo: i.repo, branch: i.branch, image: i.image, port: i.port, env, deploy: !i.link });
              made[i.name] = r.id; firstApp = r.id;
              if (i.link && made[i.link]) { await post(`/api/apps/${r.id}/link/${made[i.link]}`); await post(`/api/apps/${r.id}/deploy`); }
            }
          } catch (err) { fail(new Error(`${i.name}: ${err.message}`)); }
        }
        toast("Created. Deploys are running.");
        location.hash = firstApp ? `#/apps/${firstApp}` : "#/apps";
      };
    } catch (e) { fail(e); }
    busy(btn, false);
  }


  // ---- one app -----------------------------------------------------------------------------------
  async function appPage(id, tab, sub) {
    const page = shell("#/apps", loading());
    let a;
    try { a = await get(`/api/apps/${id}`); } catch (e) { page.innerHTML = `<div class="empty"><h3>${esc(e.message)}</h3><a class="btn" href="#/apps">Back to apps</a></div>`; return; }
    const tabs = [["deploys", "rocket", "Deploys"], ["logs", "terminal", "Logs"], ["metrics", "activity", "Usage"], ["env", "key", "Environment"], ["domains", "globe", "Domains"]].concat((a.kind === "service" || (a.volumes || []).length) ? [["backups", "db", "Backups"]] : []).concat([["settings", "settings", "Settings"]]);
    const src = a.kind === "git" ? `${esc(a.source.repo)} · ${esc(a.source.branch)}${a.source.subdir ? " · /" + esc(a.source.subdir) : ""}` : esc(a.source.image);
    page.innerHTML = head(`<span class="row" style="gap:12px"><span class="tile lg ${kindTile(a)}">${I(kindIcon(a), "lg")}</span>${esc(a.name)} ${pill(a.status)}${a.pr ? `<span class="tag">${I("git", "sm")}Preview of PR #${a.pr}</span>` : ""}</span>`,
      `<span class="mono">${src}</span>${a.domains.map((d) => ` · <a href="${esc(domainUrl(d))}" target="_blank" rel="noopener">${esc(d.host)} ${I("ext", "sm")}</a>`).join("")}`,
      can("developer") ? `<div class="row">${a.current_deploy ? `<button class="btn" data-act="restart">${I("refresh")} Restart</button>${a.status === "stopped" ? `<button class="btn" data-act="start">${I("play")} Start</button>` : `<button class="btn" data-act="stop">${I("stop")} Stop</button>`}` : ""}
        <button class="btn primary" id="deploy">${I("rocket")} Deploy${a.kind === "git" ? " latest" : ""}</button></div>` : "", `<a href="#/apps">Apps</a>${I("chevron", "sm")}${esc(a.name)}`) +
      `<nav class="tabs">${tabs.map((t) => `<a href="#/apps/${id}/${t[0]}" class="${tab === t[0] ? "active" : ""}">${I(t[1], "sm")}${t[2]}</a>`).join("")}</nav><div id="tab"></div>`;
    const dbtn = $("#deploy");
    if (dbtn) dbtn.onclick = async () => { busy(dbtn, true, "Starting"); try { const r = await post(`/api/apps/${id}/deploy`); location.hash = `#/apps/${id}/deploys/${r.deploy_id}`; route(); } catch (e) { fail(e); busy(dbtn, false); } };
    $$("[data-act]").forEach((b) => (b.onclick = async () => {
      const act = b.dataset.act;
      if (act === "stop" && !(await confirmBox(`Stop ${a.name}?`, "The app goes offline until you start it again.", "Stop app", true))) return;
      busy(b, true); try { await post(`/api/apps/${id}/do/${act}`); toast(act === "restart" ? "Restarted" : act === "stop" ? "Stopped" : "Started"); route(); } catch (e) { fail(e); busy(b, false); }
    }));
    const T = { deploys: tabDeploys, logs: tabLogs, metrics: tabMetrics, env: tabEnv, domains: tabDomains, backups: tabBackups, settings: tabSettings }[tab] || tabDeploys;
    T(a, $("#tab"), sub);
  }

  async function loadServices(a) {
    const box = $("#svcs"); if (!box) return;
    let svcs = [];
    try { svcs = await get(`/api/apps/${a.id}/services`); } catch (e) { $(".card-b", box).textContent = e.message; return; }
    const tone = (s) => s.state === "running" ? (s.health === "unhealthy" ? "warn" : "live") : s.state === "exited" && String(s.exit_code) !== "0" ? "bad" : "";
    $(".card-b", box).outerHTML = svcs.length ? `<div class="list">${svcs.map((s) => `<div class="row" style="padding:10px var(--s-5);border-top:1px solid var(--border)">
        <span class="tag mono">${esc(s.service)}</span>${s.service === a.build.web_service || (s.container || "").endsWith(`-${a.build.web_service}-1`) ? `<span class="badge">web</span>` : ""}
        <span class="pill ${tone(s)}">${esc(s.state || "unknown")}</span><span class="muted grow ellipsis" style="font-size:12px">${esc(s.status || "")}</span>
        <button class="btn ghost sm" data-slog="${esc(s.service)}">${I("terminal", "sm")} Logs</button>${can("developer") ? `<button class="btn ghost sm" data-srs="${esc(s.service)}">${I("refresh", "sm")} Restart</button>` : ""}</div>`).join("")}</div>`
      : `<div class="card-b soft">Not running yet. Deploy to start the project.</div>`;
    $$("[data-srs]", box).forEach((b) => (b.onclick = async () => { busy(b, true, "Restarting"); try { await post(`/api/apps/${a.id}/services/${encodeURIComponent(b.dataset.srs)}/restart`); toast(`${b.dataset.srs} restarted`); loadServices(a); } catch (e) { fail(e); busy(b, false); } }));
    $$("[data-slog]", box).forEach((b) => (b.onclick = async () => {
      try { const t = await get(`/api/apps/${a.id}/runtime-logs?tail=200&service=${encodeURIComponent(b.dataset.slog)}`);
        modal(`Logs: ${b.dataset.slog}`, `<pre class="term" style="max-height:60vh;overflow:auto;margin:0;white-space:pre-wrap;word-break:break-all">${esc(t || "No output yet.")}</pre>`); } catch (e) { fail(e); } }));
  }

  async function tabDeploys(a, el, sub) {
    let deps = [];
    try { deps = await get(`/api/apps/${a.id}/deployments`); } catch (e) { return fail(e); }
    if (!deps.length) { el.innerHTML = `<div class="card"><div class="empty"><div class="ico">${I("rocket", "lg")}</div><h3>No deploys yet</h3><p>Press Deploy to build and start it.</p></div></div>`; return; }
    const selId = +sub || deps[0].id;
    const isCompose = a.kind === "git" && a.build && a.build.mode === "compose";
    el.innerHTML = (isCompose ? `<div class="card" id="svcs" style="margin-bottom:var(--s-5)"><div class="card-h"><h2 class="grow">Services</h2><span class="muted" style="font-size:12px">Docker Compose</span></div><div class="card-b soft">Loading...</div></div>` : "") + `<div class="grid split"><div class="card list" id="deplist">${deps.map((d) => `<div class="dep ${d.id === selId ? "sel" : ""}" data-id="${d.id}">
        <span class="tile ${d.status === "failed" ? "r" : d.status === "live" ? "g" : ""}" style="width:32px;height:32px">${I(d.status === "failed" ? "alert" : d.trigger === "rollback" ? "undo" : d.trigger === "webhook" ? "webhook" : "rocket", "sm")}</span>
        <div style="min-width:0"><div class="row" style="gap:6px"><b style="font-size:13px">#${d.id}</b>${pill(d.status)}</div><div class="m ellipsis">${esc(d.commit_msg || d.trigger)}</div><div class="m">${ago(d.created_at)}${d.finished_at ? " · " + dur(d.started_at, d.finished_at) : ""}</div></div>
        ${can("developer") && (d.status === "replaced" || (d.status === "live" && d.id !== a.current_deploy)) && (d.image || d.commit) ? `<button class="btn ghost sm" data-rb="${d.id}" title="Restore this version">${I("undo", "sm")}</button>` : "<span></span>"}</div>`).join("")}</div><div id="depview"></div></div>`;
    if (isCompose) loadServices(a);
    $$("#deplist .dep").forEach((r) => (r.onclick = (e) => { if (e.target.closest("[data-rb]")) return; location.hash = `#/apps/${a.id}/deploys/${r.dataset.id}`; }));
    $$("[data-rb]").forEach((b) => (b.onclick = async () => {
      if (!(await confirmBox("Restore this version?", `Deploy #${b.dataset.rb}'s saved image goes live again, with no rebuild. Current variables are used.`, "Restore"))) return;
      try { const r = await post(`/api/apps/${a.id}/rollback/${b.dataset.rb}`); location.hash = `#/apps/${a.id}/deploys/${r.deploy_id}`; } catch (e) { fail(e); }
    }));
    showDeploy(a, deps.find((d) => d.id === selId) || deps[0]);
  }

  function showDeploy(a, d) {
    const v = $("#depview");
    const active = ["queued", "building", "starting"].includes(d.status);
    v.innerHTML = `<div class="stack">${d.status === "failed" ? `<div class="callout bad">${I("alert")}<div class="grow"><b>This deploy failed.</b> ${esc(d.error || "")}${a.current_deploy ? " The previous version is still live." : ""}</div></div><div id="doctor"></div>` : ""}
      <div><div class="term-bar"><div class="dots"><i></i><i></i><i></i></div><span>Deploy #${d.id}${d.commit ? ` · ${esc(d.commit.slice(0, 7))}` : ""}${d.stack ? ` · ${esc(d.stack)}` : ""}</span><span class="right" id="dstat">${pill(d.status)}</span>
        ${active && can("developer") ? `<button class="btn sm" id="cancel" style="height:24px">Stop</button>` : ""}<button class="btn sm ghost" id="follow" style="height:24px;color:#9fb4aa">${I("down", "sm")}</button></div><div class="term" id="term"></div></div></div>`;
    const term = $("#term");
    let n = 0, follow = true;
    const add = (lines) => {
      const frag = document.createDocumentFragment();
      lines.forEach((l) => { n++; const div = document.createElement("div"); div.className = "ln" + (/error|failed|fatal|ERR!/i.test(l.line) && l.stream !== "sys" ? " hl" : "");
        div.innerHTML = `<span class="n">${n}</span><span class="${l.stream === "sys" ? "sys" : l.stream === "err" ? "err" : l.stream === "app" ? "app" : ""}">${esc(l.line) || "&nbsp;"}</span>`; frag.appendChild(div); });
      term.appendChild(frag);
      if (follow) term.scrollTop = term.scrollHeight;
    };
    term.addEventListener("scroll", () => { follow = term.scrollTop + term.clientHeight >= term.scrollHeight - 30; });
    $("#follow").onclick = () => { follow = true; term.scrollTop = term.scrollHeight; };
    const c = $("#cancel");
    if (c) c.onclick = async () => { try { await post(`/api/deployments/${d.id}/cancel`); toast("Stopping the deploy"); } catch (e) { fail(e); } };
    if (S.es) S.es.close();
    const es = new EventSource(`/api/deployments/${d.id}/events`);
    S.es = es;
    es.addEventListener("lines", (e) => add(JSON.parse(e.data)));
    es.addEventListener("done", async (e) => {
      es.close(); S.es = null;
      const st = JSON.parse(e.data).status;
      if (active) { toast(st === "live" ? `${a.name} is live` : `Deploy ${st}`, st === "failed"); route(); }
    });
    if (d.status === "failed") doctor(a, d);
  }

  function doctor(a, d) {
    const box = $("#doctor");
    const render = (r) => {
      const ch = r.changes || {};
      const fixable = ch.dockerfile || ch.port || ch.health_path !== undefined || ch.memory || (ch.env_add && ch.env_add.length);
      box.innerHTML = `<div class="ai-card"><div class="row"><h3 class="grow">${I("doctor")} Build doctor <span class="badge">${r.source === "ai" ? "AI" : "Rules"}</span></h3>${r.confidence ? `<span class="tag">${esc(r.confidence)} confidence</span>` : ""}</div>
        <p style="margin:10px 0 0;font-weight:600">${esc(r.summary)}</p>${r.cause ? `<p class="soft" style="margin:6px 0 0">${esc(r.cause)}</p>` : ""}
        ${(!r.fix_steps && r.source !== "ai" && r.findings && r.findings[0]) ? `<ol>${r.findings[0].fix_steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>` : ""}${(r.fix_steps && r.fix_steps.length) ? `<ol>${r.fix_steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>` : ""}
        ${(r.source !== "ai" ? (r.findings || []).slice(1) : []).map((f) => `<div style="margin-top:10px"><b>${esc(f.cause)}</b>${f.detail ? ` <code>${esc(f.detail)}</code>` : ""}<ol>${f.fix_steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol></div>`).join("")}
        ${ch.blocked ? `<div class="callout warn" style="margin-top:10px">${I("shield")}<span>${esc(ch.blocked)}</span></div>` : ""}
        ${fixable ? `<div style="margin-top:14px"><b style="font-size:13px">Suggested changes</b><ul class="soft" style="margin:6px 0">${ch.port ? `<li>Use port ${ch.port}</li>` : ""}${ch.memory ? `<li>Raise the memory limit to ${ch.memory} MB</li>` : ""}${ch.health_path !== undefined && ch.health_path !== null ? `<li>Health check at ${esc(ch.health_path || "/")}</li>` : ""}
          ${(ch.env_add || []).map((e) => `<li>Add the variable <code>${esc(e.key)}</code>${e.why ? ": " + esc(e.why) : ""} (you fill in the value)</li>`).join("")}${ch.dockerfile ? "<li>Use this Dockerfile:</li>" : ""}</ul>${ch.dockerfile ? `<div class="diff">${esc(ch.dockerfile)}</div>` : ""}
          ${can("developer") ? `<div class="row" style="margin-top:12px"><span class="muted" style="font-size:12px">Nothing changes until you press Apply.</span><button class="btn primary right" id="apply">${I("check")} Apply and redeploy</button></div>` : ""}</div>` : ""}
        ${r.source !== "ai" && S.ai.ready ? `<div class="row" style="margin-top:12px"><button class="btn ai" id="ask">${I("sparkle")} Ask the AI for a deeper read</button></div>` : ""}</div>`;
      const ap = $("#apply");
      if (ap) ap.onclick = async () => {
        busy(ap, true, "Applying");
        const body = { dockerfile: ch.dockerfile, port: ch.port, memory: ch.memory, env_add: (ch.env_add || []).map((e) => ({ key: e.key, value: "" })) };
        if (ch.health_path !== undefined && ch.health_path !== null) body.health_path = ch.health_path;
        try { const res = await post(`/api/apps/${a.id}/ai/apply`, body); toast(`Applied: ${res.changed.join(", ")}`); if (ch.env_add && ch.env_add.length) toast("Fill in the new variables under Environment, then deploy.");
          location.hash = res.deploy_id ? `#/apps/${a.id}/deploys/${res.deploy_id}` : `#/apps/${a.id}/env`; } catch (e) { fail(e); busy(ap, false); }
      };
      const ask = $("#ask"); if (ask) ask.onclick = () => run(true);
    };
    const run = async (force) => {
      if (d.diagnosis && !force) return render(d.diagnosis);
      box.innerHTML = `<div class="ai-card"><h3>${I("doctor")} Build doctor</h3><div class="row" style="margin-top:10px"><span class="spin" style="width:14px;height:14px;border:2px solid var(--primary);border-right-color:transparent;border-radius:50%;animation:spin .7s linear infinite"></span><span class="soft">Reading the log${S.ai.ready ? " with DeepSeek" : ""}...</span></div></div>`;
      try { render(await post(`/api/deployments/${d.id}/diagnose`)); } catch (e) { box.innerHTML = `<div class="callout warn">${I("alert")}<span>${esc(e.message)}</span></div>`; }
    };
    run(false);
  }

  function chart(points, key, opts) {
    const W = 640, H = 170, P = 28;
    if (!points.length) return `<div class="empty" style="padding:40px"><p>No readings yet. They start a minute after the app is live.</p></div>`;
    const t0 = points[0].ts, t1 = points[points.length - 1].ts || t0 + 1;
    const max = Math.max(opts.min || 1, ...points.map((p) => p[key]), opts.limit || 0) * 1.1;
    const x = (t) => P + (W - P * 2) * ((t - t0) / Math.max(1, t1 - t0)), y = (v) => H - P - (H - P * 2) * (v / max);
    const line = points.map((p, i) => `${i ? "L" : "M"}${x(p.ts).toFixed(1)},${y(p[key]).toFixed(1)}`).join("");
    const area = `${line}L${x(t1).toFixed(1)},${H - P}L${x(t0).toFixed(1)},${H - P}Z`;
    const ticks = [0, max / 2, max].map((v) => `<line x1="${P}" x2="${W - P}" y1="${y(v)}" y2="${y(v)}" stroke="var(--border)" stroke-dasharray="3 4"/><text x="${P - 6}" y="${y(v) + 4}" text-anchor="end" font-size="10" fill="var(--text-3)">${v < 10 ? v.toFixed(1) : Math.round(v)}</text>`).join("");
    const lim = opts.limit ? `<line x1="${P}" x2="${W - P}" y1="${y(opts.limit)}" y2="${y(opts.limit)}" stroke="var(--danger)" stroke-dasharray="6 4"/><text x="${W - P}" y="${y(opts.limit) - 5}" text-anchor="end" font-size="10" fill="var(--danger-text)">limit</text>` : "";
    const tl = (t) => t1 - t0 > 12 * 3600 ? new Date(t * 1000).toLocaleString(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" }) : new Date(t * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="${esc(opts.label)}">${ticks}${lim}<path d="${area}" fill="var(--primary)" opacity=".12"/><path d="${line}" fill="none" stroke="var(--primary)" stroke-width="2" stroke-linejoin="round"/>
      <text x="${P}" y="${H - 8}" font-size="10" fill="var(--text-3)">${tl(t0)}</text><text x="${W - P}" y="${H - 8}" font-size="10" fill="var(--text-3)" text-anchor="end">${tl(t1)}</text></svg>`;
  }

  async function tabMetrics(a, el) {
    const load = async (hours) => {
      let m;
      try { m = await get(`/api/apps/${a.id}/metrics?hours=${hours}`); } catch (e) { return fail(e); }
      const sm = m.summary || {};
      el.innerHTML = `<div class="row" style="margin-bottom:var(--s-4)"><div class="seg" id="hrs">${[1, 6, 24, 168].map((h) => `<button data-h="${h}" class="${h === hours ? "on" : ""}">${h < 24 ? h + " h" : h === 24 ? "24 h" : "7 days"}</button>`).join("")}</div><span class="muted right" style="font-size:12px">A reading every minute</span></div>
        <div class="grid g4" style="margin-bottom:var(--s-4)"><div class="card stat"><div class="k">CPU average</div><div class="v">${sm.cpu_avg ?? "–"}<span class="muted" style="font-size:16px">%</span></div><div class="s">Peak ${sm.cpu_max ?? "–"}%</div></div>
          <div class="card stat"><div class="k">Memory now</div><div class="v">${sm.mem_now != null ? Math.round(sm.mem_now) : "–"}<span class="muted" style="font-size:16px"> MB</span></div><div class="s">${sm.mem_limit ? "of " + Math.round(sm.mem_limit) + " MB limit" : "No limit"}</div></div>
          <div class="card stat"><div class="k">Memory peak</div><div class="v">${sm.mem_max != null ? Math.round(sm.mem_max) : "–"}<span class="muted" style="font-size:16px"> MB</span></div><div class="s">${sm.mem_limit && sm.mem_max > 0.85 * sm.mem_limit ? "Close to the limit" : "Comfortable"}</div></div>
          <div class="card stat"><div class="k">Advice</div><div class="s" style="margin-top:8px">${!m.points.length ? "Collecting readings." : sm.mem_limit && sm.mem_max > 0.85 * sm.mem_limit ? "Raise the memory limit in Settings, or the app may be stopped for using too much." : sm.mem_limit && sm.mem_max < 0.25 * sm.mem_limit && sm.mem_limit > 512 ? "This app uses little memory. You can lower its limit and fit more apps on the server." : sm.cpu_avg > 70 ? "CPU is busy. A bigger server or a CPU limit on other apps would help." : "Usage looks healthy."}</div></div></div>
        <div class="grid g2"><div class="card"><div class="card-h"><h3>CPU (%)</h3></div><div class="card-b">${chart(m.points, "cpu", { label: "CPU", min: 5 })}</div></div>
          <div class="card"><div class="card-h"><h3>Memory (MB)</h3></div><div class="card-b">${chart(m.points, "mem_mb", { label: "Memory", min: 32, limit: sm.mem_limit })}</div></div></div>`;
      $$("#hrs button").forEach((b) => (b.onclick = () => load(+b.dataset.h)));
    };
    await load(24);
    S.timers.push(setInterval(() => { const on = $("#hrs .on"); if (on) load(+on.dataset.h); }, 60000));
  }

  async function tabLogs(a, el) {
    el.innerHTML = `<div class="row" style="margin-bottom:var(--s-3)"><select class="input" id="tail" style="max-width:160px"><option value="200">Last 200 lines</option><option value="1000">Last 1,000</option><option value="5000">Last 5,000</option></select>
      <label class="check"><input type="checkbox" id="live" checked> Live</label><button class="btn ai right" id="read">${I("sparkle")} Explain these logs</button></div><div id="ailog"></div>
      <div class="term-bar"><div class="dots"><i></i><i></i><i></i></div><span>${esc(a.name)} · running output</span></div><div class="term" id="term" style="max-height:620px"></div>`;
    const load = async () => {
      try {
        const txt = await get(`/api/apps/${a.id}/runtime-logs?tail=${$("#tail").value}`);
        const t = $("#term"); if (!t) return;
        const atBottom = t.scrollTop + t.clientHeight >= t.scrollHeight - 30;
        t.innerHTML = (txt || "No output yet.").split("\n").map((l, i) => `<div class="ln ${/error|exception|fatal|traceback/i.test(l) ? "hl" : ""}"><span class="n">${i + 1}</span><span>${esc(l) || "&nbsp;"}</span></div>`).join("");
        if (atBottom) t.scrollTop = t.scrollHeight;
      } catch (e) { /* keep last */ }
    };
    await load();
    $("#term").scrollTop = $("#term").scrollHeight;
    $("#tail").onchange = load;
    const iv = setInterval(() => { if ($("#live") && $("#live").checked) load(); }, 3000);
    S.timers.push(iv);
    $("#read").onclick = async () => {
      const b = $("#read"); busy(b, true, "Reading");
      try {
        const r = await post(`/api/apps/${a.id}/ai/logs`);
        const hc = { healthy: "ok", warning: "warn", broken: "bad" }[r.health] || "";
        $("#ailog").innerHTML = `<div class="ai-card" style="margin-bottom:var(--s-4)"><div class="row"><h3 class="grow">${I("doctor")} Log doctor <span class="badge">${r.source === "ai" ? "AI" : "Rules"}</span></h3>${r.health ? `<span class="pill ${hc === "ok" ? "live" : hc}">${esc(r.health)}</span>` : ""}</div>
          <p style="margin:8px 0 0">${esc(r.summary)}</p>${(r.issues || []).map((i) => `<div style="margin-top:10px"><b>${esc(i.title)}</b>${i.count > 1 ? ` <span class="tag">${i.count}×</span>` : ""}<div class="soft">${esc(i.explain)}</div><div><b>Fix:</b> ${esc(i.fix)}</div></div>`).join("")}
          ${(r.findings || []).map((f) => `<div style="margin-top:10px"><b>${esc(f.cause)}</b><ol>${f.fix_steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol></div>`).join("")}</div>`;
      } catch (e) { fail(e); }
      busy(b, false);
    };
  }

  async function tabEnv(a, el) {
    const rows = a.env.length ? a.env : [];
    const row = (e) => `<div class="envrow"><input class="input mono" data-k value="${esc(e.key)}" placeholder="NAME">
      <input class="input mono" data-v type="${e.secret ? "password" : "text"}" value="${esc(e.value)}" placeholder="${e.secret && e.set ? "•••••••• (unchanged)" : "value"}" autocomplete="off">
      <label class="check" title="Hidden in the dashboard and in logs"><input type="checkbox" data-s ${e.secret !== false ? "checked" : ""}> Secret</label>
      <div class="row"><label class="check" title="Also passed while building the image"><input type="checkbox" data-b ${e.build ? "checked" : ""}> Build</label>
      ${e.secret && e.set && can("admin") ? `<button class="btn ghost icon sm" data-reveal="${esc(e.key)}" title="Show">${I("eye", "sm")}</button>` : ""}<button class="btn ghost icon sm" data-rm title="Remove">${I("trash", "sm")}</button></div></div>`;
    el.innerHTML = `<div class="card"><div class="card-h"><h2 class="grow">Environment variables</h2><button class="btn sm" id="bulk">${I("copy", "sm")} Paste .env</button></div><div class="card-b">
      <div class="callout" style="margin-bottom:var(--s-4)">${I("lock")}<span>Values are encrypted on the server and hidden from deploy logs. Build variables are stored inside the image, so keep secrets out of them.</span></div>
      <div id="rows">${rows.map(row).join("")}</div><div class="row"><button class="btn sm" id="addv">${I("plus", "sm")} Add variable</button>${can("developer") ? `<button class="btn primary right" id="save">Save</button>` : ""}</div></div></div>`;
    const wire = () => {
      $$("[data-rm]").forEach((b) => (b.onclick = () => b.closest(".envrow").remove()));
      $$("[data-reveal]").forEach((b) => (b.onclick = async () => { try { const r = await get(`/api/apps/${a.id}/env/${b.dataset.reveal}`); const inp = $("[data-v]", b.closest(".envrow")); inp.type = "text"; inp.value = r.value; } catch (e) { fail(e); } }));
    };
    wire();
    $("#addv").onclick = () => { $("#rows").insertAdjacentHTML("beforeend", row({ key: "", value: "", secret: true })); wire(); $("#rows .envrow:last-child [data-k]").focus(); };
    $("#bulk").onclick = () => {
      const m = modal("Paste a .env file", `<textarea class="input mono" id="envtxt" rows="10" placeholder="DATABASE_URL=...&#10;API_KEY=..."></textarea><small class="muted">Existing names are replaced. Comments and blank lines are skipped.</small>`, { foot: `<button class="btn primary" id="envok">Add</button>` });
      $("#envok").onclick = () => {
        $("#envtxt").value.split("\n").forEach((ln) => {
          const mm = ln.match(/^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/); if (!mm) return;
          let v = mm[2].trim(); if (/^(['"]).*\1$/.test(v)) v = v.slice(1, -1);
          const ex = $$("#rows [data-k]").find((i) => i.value === mm[1]);
          if (ex) { ex.closest(".envrow").querySelector("[data-v]").value = v; } else { $("#rows").insertAdjacentHTML("beforeend", row({ key: mm[1], value: v, secret: true })); }
        });
        wire(); m.close();
      };
    };
    const sv = $("#save");
    if (sv) sv.onclick = async () => {
      const env = $$("#rows .envrow").map((r) => ({ key: $("[data-k]", r).value.trim(), value: $("[data-v]", r).value, secret: $("[data-s]", r).checked, build: $("[data-b]", r).checked, keep: true })).filter((e) => e.key);
      busy(sv, true, "Saving");
      try { const r = await put(`/api/apps/${a.id}/env`, { env }); toast(r.note); if (await confirmBox("Redeploy now?", "New values are used after a deploy.", "Deploy")) { const d = await post(`/api/apps/${a.id}/deploy`); location.hash = `#/apps/${a.id}/deploys/${d.deploy_id}`; } else route(); }
      catch (e) { fail(e); busy(sv, false); }
    };
  }

  async function tabDomains(a, el) {
    el.innerHTML = `<div class="card"><div class="card-h"><h2 class="grow">Domains</h2></div><div class="list">${a.domains.map((d) => `<div class="li"><span class="tile ${d.https ? "g" : "a"}">${I(d.https ? "lock" : "globe")}</span>
        <div class="grow"><a class="t" href="${esc(domainUrl(d))}" target="_blank" rel="noopener">${esc(d.host)} ${I("ext", "sm")}</a><div class="d">${d.https ? "HTTPS certificate is issued automatically once DNS points here" : "Plain HTTP"}</div></div>
        ${can("developer") ? `<button class="btn ghost sm danger" data-del="${d.id}">${I("trash", "sm")} Remove</button>` : ""}</div>`).join("") || `<div class="li muted">No domains. The app is only reachable by other apps on the server.</div>`}</div>
      ${can("developer") && a.port ? `<div class="card-b" style="border-top:1px solid var(--border)"><form id="df" class="row top wrap"><input class="input grow" name="host" placeholder="app.example.com" required style="min-width:220px"><label class="check"><input type="checkbox" name="https" checked> HTTPS</label><button class="btn primary">${I("plus")} Add domain</button></form>
        <p class="muted" style="font-size:12px;margin:10px 0 0">At your DNS provider, add an <b>A record</b> for the domain pointing to your server's IP address. No domain yet? <code>${esc(a.name)}.YOUR-IP.sslip.io</code> works instantly.</p></div>` : (!a.port ? `<div class="card-b muted">This app has no web port, so it can't have a domain. Set a port under Settings if it serves HTTP.</div>` : "")}</div>`;
    const f = $("#df");
    if (f) f.onsubmit = async (e) => { e.preventDefault(); const d = Object.fromEntries(new FormData(f).entries()); try { const r = await post(`/api/apps/${a.id}/domains`, { host: d.host, https: !!d.https }); if (!r.ok) toast("Saved, but the proxy didn't accept it: " + r.detail, true); else toast("Domain added"); route(); } catch (err) { fail(err); } };
    $$("[data-del]").forEach((b) => (b.onclick = async () => { if (!(await confirmBox("Remove this domain?", "It stops pointing to this app right away.", "Remove", true))) return; try { await del(`/api/apps/${a.id}/domains/${b.dataset.del}`); route(); } catch (e) { fail(e); } }));
  }

  async function tabSettings(a, el) {
    let apps = [];
    try { apps = await get("/api/apps"); } catch (e) { /* ok */ }
    const dbs = apps.filter((x) => x.kind === "service" && /postgres|mysql|maria|redis|valkey|mongo/.test(x.template || ""));
    const res = a.resources || {};
    el.innerHTML = `<div class="grid g2" style="align-items:start"><form class="card" id="sf"><div class="card-h"><h2>General</h2></div><div class="card-b">
        ${a.kind === "git" ? `<div class="grid g2"><label class="field"><span>Branch</span><input class="input" name="branch" value="${esc(a.source.branch)}"></label><label class="field"><span>Folder</span><input class="input" name="subdir" value="${esc(a.source.subdir || "")}"></label></div>` :
          `<label class="field"><span>Image</span><input class="input mono" name="image" value="${esc(a.source.image)}"></label>`}
        <div class="grid g2"><label class="field"><span>Port</span><input class="input" type="number" name="port" value="${esc(a.port || "")}"><small>The port the app listens on inside its container.</small></label>
          <label class="field"><span>Health check path</span><input class="input" name="health_path" value="${esc(a.health_path)}" placeholder="/health"><small>Blank: any answer counts as healthy.</small></label></div>
        <div class="grid g2"><label class="field"><span>Memory limit (MB)</span><input class="input" type="number" name="memory" value="${esc(res.memory || 0)}"></label><label class="field"><span>CPU limit</span><input class="input" type="number" step="0.25" name="cpus" value="${esc(res.cpus || 0)}"><small>0 = no limit.</small></label></div>
        ${a.kind === "git" ? `<div class="grid g3"><label class="field"><span>Build type</span><select class="input" name="build_mode">${[["auto", "Automatic"], ["detect", "Detect the stack"], ["compose", "Docker Compose"]].map(([v, l]) => `<option value="${v}" ${(a.build.mode || "auto") === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
          <label class="field"><span>Compose file</span><input class="input mono" name="compose_file" value="${esc(a.build.compose_file || "")}" placeholder="compose.yaml"></label>
          <label class="field"><span>Web service</span><input class="input mono" name="web_service" value="${esc(a.build.web_service || "")}" placeholder="web"></label></div>
          <small class="muted" style="display:block;margin:-6px 0 var(--s-4)">Automatic uses a Compose file only when the repo has nothing else to build. Compose projects update in place and go back by redeploying an earlier commit.</small>` : ""}
        ${a.kind === "git" ? `<label class="row" style="margin-bottom:var(--s-3)"><span class="switch"><input type="checkbox" name="auto_deploy" ${a.auto_deploy ? "checked" : ""}><i></i></span><span>Deploy automatically on every push</span></label>` : ""}
        ${a.kind === "git" && !a.preview_of ? `<label class="row" style="margin-bottom:var(--s-2)"><span class="switch"><input type="checkbox" name="pv_on" ${(a.build.previews || {}).enabled ? "checked" : ""}><i></i></span><span>Preview site for every pull request</span></label>
          <label class="check" style="margin:0 0 var(--s-4) 46px"><input type="checkbox" name="pv_env" ${(a.build.previews || {}).copy_env ? "checked" : ""}> Give previews this app's variables</label>` : ""}
        ${can("developer") ? `<button class="btn primary">Save changes</button>` : ""}</div></form>
      <div class="stack" style="margin:0">
        ${a.kind === "git" ? `<div class="card"><div class="card-h"><h2 class="grow">Push to deploy</h2>${I("webhook")}</div><div class="card-b"><p class="soft" style="margin-top:0">In GitHub: Settings > Webhooks > Add webhook. Content type <code>application/json</code>. Pick the push event, and pull requests too if you turned on preview sites.</p>
          <div class="field"><span>Payload URL</span><div class="copybox"><span id="whurl">${esc(location.origin + "/api/hooks/github/" + a.id)}</span><button class="btn ghost icon sm" data-copy="whurl">${I("copy", "sm")}</button></div></div>
          ${can("admin") ? `<button class="btn sm" id="whsec">${I("key", "sm")} Show the secret</button><div id="whs"></div>` : ""}</div></div>
          <div class="card"><div class="card-h"><h2>Private repository</h2></div><div class="card-b"><form id="tf" class="row"><input class="input grow" type="password" name="git_token" placeholder="${a.has_git_token ? "A token is saved. Paste a new one to replace it." : "github_pat_... (read-only)"}"><button class="btn">Save</button></form></div></div>` : ""}
        ${dbs.length && a.kind !== "service" ? `<div class="card"><div class="card-h"><h2 class="grow">Connect a database</h2>${I("db")}</div><div class="card-b"><div class="row"><select class="input grow" id="dbsel">${dbs.map((d) => `<option value="${d.id}">${esc(d.name)} (${esc(d.template)})</option>`).join("")}</select><button class="btn" id="link">${I("link")} Connect</button></div><small class="muted">Adds DATABASE_URL (or REDIS_URL, MONGO_URL) with the right password.</small></div></div>` : ""}
        ${a.kind === "git" ? `<div class="card"><div class="card-h"><h2 class="grow">Custom Dockerfile</h2></div><div class="card-b"><p class="soft" style="margin-top:0">Leave empty to let Ship detect the stack. The AI fills this when you apply its fix.</p>
          <textarea class="input mono" id="dfo" rows="8" placeholder="FROM node:22-alpine&#10;...">${esc((a.build && a.build.dockerfile_override) || "")}</textarea><div class="row" style="margin-top:10px"><button class="btn right" id="dfsave">Save Dockerfile</button></div></div></div>` : ""}
        ${a.kind === "service" ? `<div class="card"><div class="card-h"><h2>Storage</h2></div><div class="card-b">${(a.volumes || []).map((v) => `<div class="row"><span class="tag">${I("db", "sm")}rd-${esc(a.name)}-${esc(v.name)}</span><span class="mono soft">${esc(v.path)}</span></div>`).join("") || "No volumes."}<p class="muted" style="font-size:12px;margin-bottom:0">Data lives in these volumes and survives redeploys.</p></div></div>` : ""}
        ${can("admin") && a.kind !== "service" ? `<div class="card"><div class="card-h"><h2 class="grow">Move to another server</h2>${I("server")}</div><div class="card-b"><p class="soft" style="margin-top:0">The new server builds and starts the app first. The copy here stops only once the new one answers. Then point the domain's DNS at the new server.</p>
          <div class="row"><select class="input grow" id="mvsel"><option value="">Pick a server</option></select><button class="btn" id="mvgo">${I("rocket")} Move</button></div></div></div>` : ""}
        ${can("admin") ? `<div class="card" style="border-color:color-mix(in srgb,var(--danger) 30%,var(--border))"><div class="card-h"><h2 class="grow">Delete app</h2></div><div class="card-b"><p class="soft" style="margin-top:0">Stops and removes the app, its images and its domains. ${a.kind === "service" ? "Volumes are kept, so data isn't lost by accident." : ""}</p><button class="btn danger" id="delapp">${I("trash")} Delete ${esc(a.name)}</button></div></div>` : ""}
      </div></div>`;
    $("#sf").onsubmit = async (e) => {
      e.preventDefault();
      const f = Object.fromEntries(new FormData(e.target).entries());
      const body = { port: f.port ? +f.port : null, health_path: f.health_path || "", memory: +f.memory || 0, cpus: +f.cpus || 0 };
      if (a.kind === "git") { body.branch = f.branch; body.subdir = f.subdir; body.auto_deploy = !!f.auto_deploy; body.build_mode = f.build_mode; body.compose_file = f.compose_file; body.web_service = f.web_service; if (!a.preview_of) body.previews = { enabled: !!f.pv_on, copy_env: !!f.pv_env }; } else body.image = f.image;
      try { await patch(`/api/apps/${a.id}`, body); toast("Saved. Deploy to apply."); } catch (err) { fail(err); }
    };
    $$("[data-copy]").forEach((b) => (b.onclick = () => copy($("#" + b.dataset.copy).textContent)));
    const ws = $("#whsec"); if (ws) ws.onclick = async () => { try { const r = await get(`/api/apps/${a.id}/webhook-secret`); $("#whs").innerHTML = `<div class="field" style="margin-top:12px"><span>Secret</span><div class="copybox"><span id="whsv">${esc(r.secret)}</span><button class="btn ghost icon sm" data-c2>${I("copy", "sm")}</button></div></div>`; $("[data-c2]").onclick = () => copy(r.secret); } catch (e) { fail(e); } };
    const tf = $("#tf"); if (tf) tf.onsubmit = async (e) => { e.preventDefault(); try { await patch(`/api/apps/${a.id}`, { git_token: new FormData(tf).get("git_token") }); toast("Token saved"); route(); } catch (err) { fail(err); } };
    const lk = $("#link"); if (lk) lk.onclick = async () => { try { const r = await post(`/api/apps/${a.id}/link/${$("#dbsel").value}`); toast(r.note); } catch (e) { fail(e); } };
    const dfs = $("#dfsave"); if (dfs) dfs.onclick = async () => { try { await patch(`/api/apps/${a.id}`, { dockerfile_override: $("#dfo").value }); toast("Saved. Deploy to use it."); } catch (e) { fail(e); } };
    const mv = $("#mvsel");
    if (mv) {
      get("/api/servers").then((ss) => { mv.innerHTML = `<option value="">Pick a server</option>` + ss.filter((s) => s.id !== a.server_id).map((s) => `<option value="${s.id}" ${s.status !== "online" ? "disabled" : ""}>${esc(s.name)}${s.status !== "online" ? " (not online)" : ""}</option>`).join(""); }).catch(() => {});
      $("#mvgo").onclick = async () => {
        if (!mv.value) return toast("Pick a server first.", true);
        if (!(await confirmBox(`Move ${a.name}?`, "The app is built on the new server. The copy here keeps running until the new one answers.", "Move"))) return;
        try { const r = await post(`/api/apps/${a.id}/move`, { server_id: +mv.value }); toast("Move started"); location.hash = `#/apps/${a.id}/deploys/${r.deploy_id}`; } catch (e) { fail(e); }
      };
    }
    const da = $("#delapp"); if (da) da.onclick = async () => { if (!(await confirmBox(`Delete ${a.name}?`, "This can't be undone. The app goes offline now.", "Delete", true))) return; try { await del(`/api/apps/${a.id}`); toast("Deleted"); location.hash = "#/apps"; } catch (e) { fail(e); } };
  }

  async function tabBackups(a, el) {
    let b;
    try { b = await get(`/api/apps/${a.id}/backups`); } catch (e) { el.innerHTML = `<div class="callout warn">${I("alert")}<span>${esc(e.message)}</span></div>`; return; }
    if (b.kind === "none") { el.innerHTML = `<div class="card"><div class="empty"><div class="ico">${I("db", "lg")}</div><h3>Nothing to back up</h3><p>This app keeps no data of its own. Its code is safe in Git.</p></div></div>`; return; }
    const size = (n) => n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
    const sc = b.schedule || {};
    el.innerHTML = `<div class="grid split2"><div class="card"><div class="card-h"><h2 class="grow">Backups</h2>${can("developer") ? `<button class="btn primary sm" id="bnow">${I("db", "sm")} Back up now</button>` : ""}</div>
        <div class="list">${b.files.map((f) => `<div class="li"><span class="tile">${I(f.file.includes("-db.") ? "db" : "box")}</span><div class="grow"><div class="t">${new Date(f.ts * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}</div><div class="d mono">${esc(f.file)} · ${size(f.size)}</div></div>
          ${can("admin") ? `<a class="btn ghost sm" href="/api/apps/${a.id}/backups/${encodeURIComponent(f.file)}" download>${I("down", "sm")} Download</a>${b.restorable ? `<button class="btn ghost sm" data-restore="${esc(f.file)}">${I("undo", "sm")} Restore</button>` : ""}` : ""}</div>`).join("") || `<div class="li muted">No backups yet.</div>`}</div></div>
      <form class="card" id="bs"><div class="card-h"><h2>Schedule</h2></div><div class="card-b"><label class="row" style="margin-bottom:var(--s-4)"><span class="switch"><input type="checkbox" name="enabled" ${sc.enabled ? "checked" : ""}><i></i></span><span>Back up automatically</span></label>
        <div class="grid g2"><label class="field"><span>Every (hours)</span><input class="input" type="number" name="every_hours" min="1" max="168" value="${esc(sc.every_hours || 24)}"></label><label class="field"><span>Keep the last</span><input class="input" type="number" name="keep" min="1" max="90" value="${esc(sc.keep || 7)}"></label></div>
        <p class="muted" style="font-size:12px;margin-top:0">${b.kind === "db" ? "A full database dump, made while the database keeps running." : "A compressed copy of the app's stored files."} Backups stay on the server; download one now and then to keep a copy elsewhere.</p>
        ${can("admin") ? `<button class="btn">Save schedule</button>` : ""}</div></form></div>`;
    const bn = $("#bnow"); if (bn) bn.onclick = async () => { busy(bn, true, "Backing up"); try { await post(`/api/apps/${a.id}/backups`); toast("Backup made"); route(); } catch (e) { fail(e); busy(bn, false); } };
    $("#bs").onsubmit = async (e) => { e.preventDefault(); const f = new FormData(e.target); try { await put(`/api/apps/${a.id}/backups/schedule`, { enabled: !!f.get("enabled"), every_hours: +f.get("every_hours"), keep: +f.get("keep") }); toast("Schedule saved"); } catch (err) { fail(err); } };
    $$("[data-restore]").forEach((x) => (x.onclick = async () => {
      if (!(await confirmBox("Restore this backup?", `${esc(a.name)}'s current data is replaced with the copy from ${esc(x.dataset.restore)}. Make a fresh backup first if you might need today's data.`, "Restore", true))) return;
      busy(x, true, "Restoring"); try { const r = await post(`/api/apps/${a.id}/backups/${encodeURIComponent(x.dataset.restore)}/restore`); toast(r.message); } catch (e) { fail(e); } busy(x, false);
    }));
  }

  // ---- catalog -----------------------------------------------------------------------------------
  async function catalogPage() {
    const page = shell("#/catalog", loading());
    let items;
    try { items = await get("/api/catalog"); } catch (e) { return fail(e); }
    const cats = [...new Set(items.map((i) => i.category))];
    const ICON = { Databases: "db", Automation: "bolt", Messaging: "webhook", Monitoring: "activity", "Developer tools": "git", Security: "lock", Analytics: "activity", AI: "sparkle", Productivity: "apps", Websites: "globe" };
    const draw = (q) => cats.map((c) => { const list = items.filter((i) => i.category === c && (i.name + i.description).toLowerCase().includes(q)); return list.length ? `<div class="cat-head">${esc(c)}</div><div class="grid g3">${list.map((i) => `<div class="card appcard"><div class="top"><span class="tile ${i.database ? "b" : "g"}">${I(ICON[c] || "store")}</span><div class="grow"><h3>${esc(i.name)}</h3><div class="muted mono ellipsis" style="font-size:11px">${esc(i.image)}</div></div></div>
      <div class="soft" style="font-size:13px;min-height:40px">${esc(i.description)}</div><div class="row">${i.requires.length ? `<span class="tag">+ ${esc(i.requires.join(", "))}</span>` : ""}<span class="tag">${i.memory} MB</span>${can("developer") ? `<button class="btn sm primary right" data-i="${esc(i.id)}">Install</button>` : ""}</div></div>`).join("")}</div>` : ""; }).join("");
    page.innerHTML = head("One-click apps", "Databases and ready-made tools, set up securely with generated passwords. Databases stay private unless you open them.") +
      `<input class="input" id="q" placeholder="Search n8n, Postgres, WordPress..." style="max-width:360px"><div id="cat">${draw("")}</div>`;
    const wire = () => $$("[data-i]").forEach((b) => (b.onclick = () => install(items.find((i) => i.id === b.dataset.i))));
    wire();
    $("#q").oninput = () => { $("#cat").innerHTML = draw($("#q").value.toLowerCase()); wire(); };
  }
  function install(t) {
    const m = modal(`Install ${t.name}`, `<form id="inf"><label class="field"><span>Name</span><input class="input" name="name" value="${esc(t.id)}" required><small>Used for its address inside the server: rd-<i>name</i>.</small></label>
      ${t.web ? `<label class="field"><span>Domain <span class="muted">(optional)</span></span><input class="input" name="domain" placeholder="${esc(t.id)}.example.com"><small>Point the domain's A record at your server first. Leave empty to use a free sslip.io address.</small></label>` : ""}
      ${t.requires.length ? `<div class="callout" style="margin-bottom:var(--s-4)">${I("info")}<span>Also creates ${esc(t.requires.join(" and "))} for it, with generated passwords.</span></div>` : ""}
      ${t.note ? `<div class="callout warn" style="margin-bottom:var(--s-4)">${I("alert")}<span>${esc(t.note)}</span></div>` : ""}<button class="btn primary" style="width:100%">${I("rocket")} Install</button></form>`);
    $("#inf").onsubmit = async (e) => {
      e.preventDefault(); const f = Object.fromEntries(new FormData(e.target).entries()); const b = $("button", e.target); busy(b, true, "Installing");
      try {
        const r = await post(`/api/catalog/${t.id}`, f); m.close();
        if (r.connection) { const mm = modal(`${t.name} is installing`, `<p class="soft">Apps on this server can connect with:</p><div class="copybox"><span id="cs">${esc(r.connection.url)}</span><button class="btn ghost icon sm" id="cpy">${I("copy", "sm")}</button></div><p class="muted" style="font-size:12px">Or open any app's Settings and press Connect, which adds ${esc(r.connection.variable)} for you.</p>`, { foot: `<a class="btn primary" href="#/apps/${r.id}">Open ${esc(r.name)}</a>` }); $("#cpy").onclick = () => copy(r.connection.url); $("a.btn", mm.el).onclick = () => mm.close(); }
        else { toast(`Installing ${t.name}`); location.hash = `#/apps/${r.id}`; }
      } catch (err) { fail(err); busy(b, false); }
    };
  }

  // ---- servers -----------------------------------------------------------------------------------
  async function serversPage() {
    const page = shell("#/servers", loading());
    let servers;
    try { servers = await get("/api/servers"); } catch (e) { return fail(e); }
    page.innerHTML = head("Servers", "Where your apps run. Add any VPS with SSH, such as Hetzner, DigitalOcean or Contabo.", can("admin") ? `<button class="btn primary" id="add">${I("plus")} Add server</button>` : "") +
      `<div class="grid g2">${servers.map((s) => { const i = s.info || {}; return `<div class="card"><div class="card-h"><span class="tile">${I("server")}</span><div class="grow"><h2>${esc(s.name)}</h2><div class="muted" style="font-size:12px">${s.kind === "local" ? "The server Ship runs on" : esc(s.user + "@" + s.host + ":" + s.port)}</div></div>${pill(s.status)}</div>
        <div class="card-b">${i.mem_total ? `<div class="grid g3" style="gap:12px;margin-bottom:14px">${meter(i.mem_used, i.mem_total, "Memory")}${meter(i.disk_used, i.disk_total, "Disk")}${meter(Math.min(i.load || 0, i.cpus || 1), i.cpus || 1, "Load")}</div>
          <dl class="kv"><dt>System</dt><dd>${esc(i.os || "–")}</dd><dt>CPU cores</dt><dd>${i.cpus || "–"}</dd><dt>Memory</dt><dd>${i.mem_used} / ${i.mem_total} MB</dd><dt>Docker</dt><dd>${esc(i.docker || "not found")}</dd><dt>Containers</dt><dd>${i.containers}</dd><dt>Apps</dt><dd>${s.apps}</dd></dl>` : `<p class="soft" style="margin-top:0">Not checked yet.</p>`}
          ${s.kind === "ssh" && s.status === "waiting-for-key" ? `<div class="field" style="margin-top:14px"><span>1. Add this key to the server</span><small>Run this on the server as ${esc(s.user)}:</small><div class="copybox"><span id="k${s.id}">mkdir -p ~/.ssh && echo '${esc(s.public_key)}' >> ~/.ssh/authorized_keys</span><button class="btn ghost icon sm" data-copy="k${s.id}">${I("copy", "sm")}</button></div></div>` : ""}
          <div class="row" style="margin-top:14px">${s.kind === "ssh" && s.status === "docker-missing" && can("owner") ? `<button class="btn sm primary" data-docker="${s.id}">${I("box", "sm")} Install Docker</button>` : ""}<button class="btn sm" data-check="${s.id}">${I("refresh", "sm")} ${s.kind === "ssh" && s.status === "waiting-for-key" ? "2. Connect" : "Check now"}</button>${s.kind === "ssh" && can("owner") ? `<button class="btn sm ghost danger right" data-rm="${s.id}">${I("trash", "sm")}</button>` : ""}</div></div></div>`; }).join("")}</div>`;
    $$("[data-copy]").forEach((b) => (b.onclick = () => copy($("#" + b.dataset.copy).textContent)));
    $$("[data-check]").forEach((b) => (b.onclick = async () => { busy(b, true, "Checking"); try { const r = await post(`/api/servers/${b.dataset.check}/verify`); toast(r.ok ? "Connected" : r.message, !r.ok); route(); } catch (e) { fail(e); busy(b, false); } }));
    $$("[data-docker]").forEach((b) => (b.onclick = async () => {
      if (!(await confirmBox("Install Docker on this server?", "Docker is installed from Docker's official repository. It takes a few minutes and works on Ubuntu and Debian.", "Install"))) return;
      busy(b, true, "Installing, a few minutes"); try { const r = await post(`/api/servers/${b.dataset.docker}/install-docker`); toast(r.message); route(); } catch (e) { fail(e); busy(b, false); } }));
    $$("[data-rm]").forEach((b) => (b.onclick = async () => { if (!(await confirmBox("Remove this server?", "Ship forgets it. Nothing on the server is deleted.", "Remove", true))) return; try { await del(`/api/servers/${b.dataset.rm}`); route(); } catch (e) { fail(e); } }));
    const add = $("#add");
    if (add) add.onclick = () => {
      const m = modal("Add a server", `<form id="sv"><div class="grid g2"><label class="field"><span>Name</span><input class="input" name="name" placeholder="hetzner-1" required></label><label class="field"><span>IP address or host</span><input class="input" name="host" required></label></div>
        <div class="grid g2"><label class="field"><span>SSH user</span><input class="input" name="user" value="root"></label><label class="field"><span>SSH port</span><input class="input" type="number" name="port" value="22"></label></div>
        <div class="callout" style="margin-bottom:var(--s-4)">${I("key")}<span>Ship makes a new key just for this server. You add its public half to the server, then press Connect. The server's identity is pinned on the first connection.</span></div><button class="btn primary" style="width:100%">Continue</button></form>`);
      $("#sv").onsubmit = async (e) => { e.preventDefault(); try { await post("/api/servers", Object.fromEntries(new FormData(e.target).entries())); m.close(); route(); } catch (err) { fail(err); } };
    };
    servers.filter((s) => s.status !== "waiting-for-key").forEach((s) => get(`/api/servers/${s.id}/health`).catch(() => {}));
  }

  // ---- security ----------------------------------------------------------------------------------
  async function securityPage() {
    const page = shell("#/security", loading());
    let r;
    try { r = await get("/api/security"); } catch (e) { return fail(e); }
    const color = r.score >= 90 ? "var(--primary)" : r.score >= 70 ? "var(--amber-500)" : "var(--danger)";
    page.innerHTML = head("Security", "Live checks of the dashboard, your servers and every app.") +
      `<div class="card card-b row" style="gap:var(--s-6);margin-bottom:var(--s-5)"><div class="ring" style="--p:${r.score};--c:${color}"><div><b>${r.score}</b><small>of 100</small></div></div>
        <div class="grow"><h2 style="margin:0 0 4px">Grade ${esc(r.grade)}</h2><p class="soft" style="margin:0">${r.counts.bad ? `${r.counts.bad} thing${r.counts.bad > 1 ? "s" : ""} to fix now` : "Nothing urgent"}${r.counts.warn ? `, ${r.counts.warn} to improve` : ""}. ${r.counts.ok} ${r.counts.ok === 1 ? "check passes" : "checks pass"}.</p>
        <p class="muted" style="font-size:12px;margin:8px 0 0">Always on: encrypted secrets, signed webhooks, CSRF protection, no shell commands built from your input, non-root containers by default, audit log of every change.</p></div></div>
      <div class="card list">${r.checks.map((c) => `<div class="check-item"><span class="tile ${c.level === "ok" ? "g" : c.level === "warn" ? "a" : "r"}">${I(c.level === "ok" ? "check" : "alert", "sm")}</span><div class="grow"><b>${esc(c.title)}</b>${c.detail ? `<div class="soft" style="font-size:13px">${esc(c.detail)}</div>` : ""}${c.fix ? `<div style="font-size:13px;margin-top:2px"><b>Fix:</b> ${esc(c.fix)}</div>` : ""}</div>
        ${c.target.startsWith("app:") ? `<a class="btn sm" href="#/apps/${c.target.slice(4)}/settings">Open</a>` : c.target === "account" ? `<a class="btn sm" href="#/account">Open</a>` : ""}</div>`).join("")}</div>`;
  }

  async function activityPage() {
    const page = shell("#/activity", loading());
    let rows;
    try { rows = await get("/api/audit"); } catch (e) { return fail(e); }
    page.innerHTML = head("Activity", "Every sign-in, deploy and change, with who did it and from where.") +
      `<div class="card" style="overflow:auto"><table class="tbl"><thead><tr><th>When</th><th>Who</th><th>What</th><th>Target</th><th>From</th></tr></thead><tbody>${rows.map((r) => `<tr><td class="muted" title="${esc(new Date(r.ts * 1000).toLocaleString())}">${ago(r.ts)}</td><td>${esc(r.email || "system")}</td><td><span class="tag">${esc(r.action)}</span>${r.detail ? ` <span class="muted">${esc(r.detail)}</span>` : ""}</td><td>${esc(r.target || "")}</td><td class="mono muted">${esc(r.ip || "")}</td></tr>`).join("")}</tbody></table></div>`;
  }

  async function settingsPage() {
    const page = shell("#/settings", loading());
    let st, users, nt, ak, os;
    try { [st, users, nt, ak, os] = await Promise.all([get("/api/settings"), get("/api/users"), get("/api/settings/notify"), get("/api/agent-keys"), get("/api/settings/offsite")]); } catch (e) { return fail(e); }
    const nc = nt.config, tg = nc.telegram || {}, wa = nc.whatsapp || {}, wh = nc.webhook || {}, em = nc.email || {};
    const sw = (name, on, label) => `<label class="row" style="margin-bottom:var(--s-3)"><span class="switch"><input type="checkbox" name="${name}" ${on ? "checked" : ""}><i></i></span><b>${label}</b></label>`;
    page.innerHTML = head("Settings", "Domains, AI and your team.") + `<div class="grid g2" style="align-items:start">
      <form class="card" id="gs"><div class="card-h"><h2>Domains</h2></div><div class="card-b">
        <label class="field"><span>Base domain for new apps</span><input class="input" name="base_domain" value="${esc(st.base_domain)}" placeholder="apps.example.com"><small>New apps get name.apps.example.com. Add a wildcard A record (*.apps.example.com) pointing to your server.</small></label>
        <label class="field"><span>Dashboard domain</span><input class="input" name="dashboard_domain" value="${esc(st.dashboard_route ? st.dashboard_route.host : "")}" placeholder="deploy.example.com"><small>Gives this dashboard its own HTTPS address. Until then, reach it with an SSH tunnel.</small></label>
        ${can("owner") ? `<button class="btn primary">Save</button>` : ""}</div></form>
      <div class="card"><div class="card-h"><h2 class="grow">AI</h2><span class="pill ${st.ai.ready ? "live" : ""}">${st.ai.ready ? "On" : "Off"}</span></div><div class="card-b">
        <dl class="kv"><dt>Provider</dt><dd>${esc(st.ai.provider === "deepseek" ? "DeepSeek" : st.ai.provider === "none" ? "Not set up" : st.ai.provider)}</dd><dt>Model</dt><dd>${esc(st.ai.model || "–")}</dd><dt>Last 30 days</dt><dd>${st.ai_spend.calls_30d} requests, about $${st.ai_spend.usd_30d.toFixed(3)}</dd></dl>
        ${st.ai.ready ? "" : `<div class="callout" style="margin-top:14px">${I("info")}<span>Add <code>DEEPSEEK_API_KEY=...</code> to the <code>.env</code> file in the data folder and restart. The key never appears in the dashboard.</span></div>`}</div></div>
      <form class="card" id="al" style="grid-column:1/-1" autocomplete="off"><div class="card-h"><h2 class="grow">Alerts</h2>${I("bolt")}</div><div class="card-b">
        <p class="soft" style="margin-top:0">Get a message when a deploy fails, an app goes down or answers with errors, or a disk fills up.</p>
        <div style="margin-bottom:var(--s-4)">${sw("em_on", em.enabled, "Email")}<div class="grid g3">
          <label class="field"><span>Mail server</span><input class="input" name="em_host" value="${esc(em.host || "")}" placeholder="smtp.gmail.com"></label>
          <label class="field"><span>Port</span><input class="input" type="number" name="em_port" value="${esc(em.port || 587)}"><small>587 for most providers, 465 for some.</small></label>
          <label class="field"><span>Send to</span><input class="input" name="em_to" value="${esc((em.to || []).join(", "))}" placeholder="you@example.com"></label></div>
          <div class="grid g3"><label class="field"><span>Sign-in user</span><input class="input" name="em_user" value="${esc(em.user || "")}" placeholder="you@gmail.com"></label>
          <label class="field"><span>Password</span><input class="input" type="password" name="em_pw" placeholder="${em.has_secret ? "Saved. Paste a new one to replace it." : "For Gmail, an app password"}"></label>
          <label class="field"><span>From address</span><input class="input" name="em_from" value="${esc(em.from_addr || "")}" placeholder="Same as the user"></label></div></div>
        <div class="grid g3">
          <div>${sw("wa_on", wa.enabled, "WhatsApp")}<label class="field"><span>Evolution API address</span><input class="input" name="wa_base" value="${esc(wa.base_url || "")}" placeholder="https://wa.example.com or http://rd-evolution-api:8080"></label>
            <div class="grid g2"><label class="field"><span>Instance</span><input class="input" name="wa_inst" value="${esc(wa.instance || "")}"></label><label class="field"><span>Your number</span><input class="input" name="wa_num" value="${esc(wa.number || "")}" placeholder="923001234567"></label></div>
            <label class="field"><span>API key</span><input class="input" type="password" name="wa_key" placeholder="${wa.has_secret ? "Saved. Paste a new one to replace it." : ""}"></label></div>
          <div>${sw("tg_on", tg.enabled, "Telegram")}<label class="field"><span>Bot token</span><input class="input" type="password" name="tg_tok" placeholder="${tg.has_secret ? "Saved. Paste a new one to replace it." : "From @BotFather"}"></label>
            <label class="field"><span>Chat id</span><input class="input" name="tg_chat" value="${esc(tg.chat_id || "")}" placeholder="123456789"><small>Message your bot once, then ask @userinfobot for your id.</small></label></div>
          <div>${sw("wh_on", wh.enabled, "Webhook")}<label class="field"><span>URL</span><input class="input" name="wh_url" value="${esc(wh.url || "")}" placeholder="https://..."><small>Works with n8n: start a workflow with a Webhook node.</small></label>
            <label class="field"><span>Signing secret <span class="muted">(optional)</span></span><input class="input" type="password" name="wh_sec" placeholder="${wh.has_secret ? "Saved" : ""}"></label></div></div>
        <div class="row wrap" style="gap:14px;margin:6px 0 16px">${Object.entries(nt.events).map(([k, v]) => `<label class="check"><input type="checkbox" name="ev" value="${esc(k)}" ${(nc.events || []).includes(k) ? "checked" : ""}> ${esc(v)}</label>`).join("")}</div>
        <div class="row"><button class="btn primary">Save alerts</button><button type="button" class="btn" id="altest">${I("bolt")} Send a test</button></div></div></form>
      <form class="card" id="osf" style="grid-column:1/-1" autocomplete="off"><div class="card-h"><h2 class="grow">Off-server backups</h2>${os.enabled ? `<span class="pill live">On</span>` : `<span class="pill">Off</span>`}</div><div class="card-b">
        <p class="soft" style="margin-top:0">Every backup is also copied to S3-compatible storage, so a lost server doesn't take its backups with it. Works with Backblaze B2, Cloudflare R2, Hetzner Object Storage, Wasabi, MinIO and AWS.</p>
        <label class="row" style="margin-bottom:var(--s-4)"><span class="switch"><input type="checkbox" name="enabled" ${os.enabled ? "checked" : ""}><i></i></span><b>Copy backups off this server</b></label>
        <div class="grid g3"><label class="field"><span>Storage address</span><input class="input" name="endpoint" value="${esc(os.endpoint || "")}" placeholder="https://s3.eu-central-003.backblazeb2.com"></label>
          <label class="field"><span>Bucket</span><input class="input" name="bucket" value="${esc(os.bucket || "")}" placeholder="my-backups"></label>
          <label class="field"><span>Region</span><input class="input" name="region" value="${esc(os.region || "auto")}"><small>Use auto for Cloudflare R2.</small></label></div>
        <div class="grid g3"><label class="field"><span>Access key</span><input class="input" name="access_key" placeholder="${os.has_keys ? "Saved. Paste to replace." : ""}"></label>
          <label class="field"><span>Secret key</span><input class="input" type="password" name="secret_key" placeholder="${os.has_keys ? "Saved" : ""}"></label>
          <label class="field"><span>Folder in the bucket</span><input class="input" name="prefix" value="${esc(os.prefix || "radixyn-deploy")}"></label></div>
        ${can("owner") ? `<button class="btn primary">Save and test</button>` : ""}</div></form>
      <div class="card" style="grid-column:1/-1"><div class="card-h"><h2 class="grow">AI agents</h2><span class="tag">MCP</span>${can("admin") ? `<button class="btn sm" id="addkey">${I("plus", "sm")} New key</button>` : ""}</div>
        <div class="card-b" style="padding-bottom:0"><p class="soft" style="margin-top:0">Let Claude, Cursor or any MCP-capable assistant check your apps, read logs, deploy and roll back. Read keys can only look. Deploy keys can also deploy, roll back and set variables, and every change runs as a dry run until the agent confirms. No key can delete anything or see secret values.</p></div>
        <table class="tbl"><thead><tr><th>Name</th><th>Access</th><th>Last used</th><th>Expires</th><th></th></tr></thead><tbody>${ak.keys.length ? ak.keys.map((k) => `<tr><td><b>${esc(k.name)}</b><div class="muted mono">${esc(k.prefix)}…</div></td><td><span class="tag">${k.scope === "deploy" ? "Deploy" : "Read only"}</span></td><td class="muted">${ago(k.last_used)}</td>
          <td class="muted">${k.revoked ? `<span class="pill bad">Revoked</span>` : k.expires_at ? new Date(k.expires_at * 1000).toLocaleDateString() : "Never"}</td><td>${!k.revoked && can("admin") ? `<button class="btn ghost sm danger" data-rk="${k.id}">Revoke</button>` : ""}</td></tr>`).join("") : `<tr><td colspan="5" class="muted">No keys yet.</td></tr>`}</tbody></table></div>
      <div class="card" style="grid-column:1/-1"><div class="card-h"><h2 class="grow">Team</h2>${can("admin") ? `<button class="btn sm" id="adduser">${I("plus", "sm")} Add person</button>` : ""}</div>
        <table class="tbl"><thead><tr><th>Person</th><th>Role</th><th>Two-step</th><th>Last sign-in</th><th></th></tr></thead><tbody>${users.map((u) => `<tr><td><b>${esc(u.name)}</b><div class="muted">${esc(u.email)}</div></td><td><span class="tag">${esc(u.role)}</span></td><td>${u.totp_on ? `<span class="pill live">On</span>` : `<span class="pill warn">Off</span>`}</td><td class="muted">${ago(u.last_login)}</td><td>${u.role !== "owner" && u.id !== S.me.id ? `<button class="btn ghost sm danger" data-ru="${u.id}">${I("trash", "sm")}</button>` : ""}</td></tr>`).join("")}</tbody></table>
        <div class="card-b muted" style="font-size:12px;border-top:1px solid var(--border)">Viewer: read only. Developer: deploy, variables, domains. Admin: servers, team, secrets. Owner: everything.</div></div></div>`;
    $("#gs").onsubmit = async (e) => { e.preventDefault(); try { await put("/api/settings", Object.fromEntries(new FormData(e.target).entries())); toast("Saved"); } catch (err) { fail(err); } };
    $("#al").onsubmit = async (e) => {
      e.preventDefault(); const f = new FormData(e.target);
      const body = { events: f.getAll("ev"),
        whatsapp: { enabled: !!f.get("wa_on"), base_url: f.get("wa_base"), instance: f.get("wa_inst"), number: f.get("wa_num"), api_key: f.get("wa_key") },
        telegram: { enabled: !!f.get("tg_on"), bot_token: f.get("tg_tok"), chat_id: f.get("tg_chat") },
        webhook: { enabled: !!f.get("wh_on"), url: f.get("wh_url"), secret: f.get("wh_sec") },
        email: { enabled: !!f.get("em_on"), host: f.get("em_host"), port: +f.get("em_port") || 587, to: f.get("em_to"), user: f.get("em_user"), password: f.get("em_pw"), from_addr: f.get("em_from") } };
      try { await put("/api/settings/notify", body); toast("Alerts saved"); route(); } catch (err) { fail(err); }
    };
    $("#osf").onsubmit = async (e) => { e.preventDefault(); const b = $("#osf button.primary"); busy(b, true, "Testing");
      const fd = new FormData(e.target);
      try { const r = await put("/api/settings/offsite", Object.assign(Object.fromEntries(fd.entries()), { enabled: !!fd.get("enabled") })); toast(r.note); route(); } catch (err) { fail(err); busy(b, false); } };
    $$("[data-rk]").forEach((b) => (b.onclick = async () => { if (!(await confirmBox("Revoke this key?", "Any agent using it loses access right away.", "Revoke", true))) return; try { await del(`/api/agent-keys/${b.dataset.rk}`); route(); } catch (e) { fail(e); } }));
    const nk = $("#addkey");
    if (nk) nk.onclick = () => {
      const m = modal("New agent key", `<form id="kf"><label class="field"><span>Name</span><input class="input" name="name" placeholder="Claude on my laptop" required></label>
        <label class="field"><span>Access</span><select class="input" name="scope"><option value="read">Read only: apps, logs, status</option><option value="deploy">Deploy: also deploy, roll back, set variables</option></select></label>
        <label class="field"><span>Expires after</span><select class="input" name="days"><option value="30">30 days</option><option value="90">90 days</option><option value="0">Never</option></select></label><button class="btn primary" style="width:100%">Create key</button></form>`);
      $("#kf").onsubmit = async (e) => {
        e.preventDefault();
        try {
          const r = await post("/api/agent-keys", Object.fromEntries(new FormData(e.target).entries())); m.close();
          const url = location.origin + "/mcp";
          const cfg = JSON.stringify({ mcpServers: { "radixyn-deploy": { type: "http", url, headers: { Authorization: "Bearer " + r.token } } } }, null, 2);
          const mm = modal("Key created", `<p class="soft">Copy it now. It's shown only once.</p><div class="copybox"><span>${esc(r.token)}</span><button class="btn ghost icon sm" id="ck">${I("copy", "sm")}</button></div>
            <div class="field" style="margin-top:16px"><span>Add to your AI tool</span><small>For Claude Code, Cursor and other MCP clients: server address ${esc(url)} with this key as a Bearer token. Many tools accept this JSON:</small><div class="diff">${esc(cfg)}</div></div>`, { foot: `<button class="btn" id="cc">${I("copy", "sm")} Copy config</button><button class="btn primary" id="dk">Done</button>` });
          $("#ck").onclick = () => copy(r.token); $("#cc").onclick = () => copy(cfg); $("#dk").onclick = () => { mm.close(); route(); };
        } catch (err) { fail(err); }
      };
    };
    $("#altest").onclick = async () => { try { const r = await post("/api/settings/notify/test"); toast("Test sent to " + r.sent_to.join(", ")); } catch (e) { fail(e); } };
    const au = $("#adduser");
    if (au) au.onclick = () => {
      const m = modal("Add a person", `<form id="uf"><label class="field"><span>Email</span><input class="input" type="email" name="email" required></label><label class="field"><span>Name</span><input class="input" name="name"></label>
        <label class="field"><span>Role</span><select class="input" name="role"><option value="developer">Developer</option><option value="viewer">Viewer</option><option value="admin">Admin</option></select></label><button class="btn primary" style="width:100%">Add</button></form>`);
      $("#uf").onsubmit = async (e) => { e.preventDefault(); try { const r = await post("/api/users", Object.fromEntries(new FormData(e.target).entries())); m.close();
        const mm = modal("Person added", `<p class="soft">Share this one-time password with them privately. They should change it after signing in.</p><div class="copybox"><span>${esc(r.temporary_password)}</span><button class="btn ghost icon sm" id="cp">${I("copy", "sm")}</button></div>`, { foot: `<button class="btn primary" id="dn">Done</button>` });
        $("#cp").onclick = () => copy(r.temporary_password); $("#dn").onclick = () => { mm.close(); route(); }; } catch (err) { fail(err); } };
    };
    $$("[data-ru]").forEach((b) => (b.onclick = async () => { if (!(await confirmBox("Remove this person?", "They're signed out and can't sign in again.", "Remove", true))) return; try { await del(`/api/users/${b.dataset.ru}`); route(); } catch (e) { fail(e); } }));
  }

  async function accountPage() {
    const page = shell("", "");
    page.innerHTML = head("Your account", esc(S.me.email)) + `<div class="grid g2" style="align-items:start">
      <div class="card"><div class="card-h"><h2 class="grow">Two-step sign-in</h2>${S.me.totp_on ? `<span class="pill live">On</span>` : `<span class="pill warn">Off</span>`}</div><div class="card-b" id="tfa">
        ${S.me.totp_on ? `<p class="soft" style="margin-top:0">Each sign-in asks for a code from your authenticator app.</p><form id="off" class="row"><input class="input grow" type="password" name="password" placeholder="Your password" required><button class="btn danger">Turn off</button></form>` :
          `<p class="soft" style="margin-top:0">Protects the dashboard even if your password leaks. Works with Google Authenticator, Microsoft Authenticator, 1Password and others.</p><button class="btn primary" id="on">${I("shield")} Turn on</button>`}</div></div>
      <form class="card" id="pw"><div class="card-h"><h2>Password</h2></div><div class="card-b"><label class="field"><span>Current password</span><input class="input" type="password" name="current" required autocomplete="current-password"></label>
        <label class="field"><span>New password</span><input class="input" type="password" name="new" required minlength="12" autocomplete="new-password"></label><button class="btn primary">Change password</button></div></form></div>`;
    const on = $("#on");
    if (on) on.onclick = async () => {
      try {
        const r = await post("/api/2fa/start");
        $("#tfa").innerHTML = (r.qr_svg && /^<svg[^>]*>[\s\S]*<\/svg>$/.test(r.qr_svg.trim()) && !/<script|on\w+=/i.test(r.qr_svg) ? `<p class="soft" style="margin-top:0">Scan this with Google Authenticator, Microsoft Authenticator or 1Password:</p><div style="display:inline-block;padding:8px;background:#fff;border-radius:12px;border:1px solid var(--border)">${r.qr_svg}</div><p class="soft">Or type the setup key:</p>` : `<p class="soft" style="margin-top:0">In your authenticator app, add an account with this setup key (choose "enter a setup key"):</p>`) + `<div class="copybox"><span id="sk">${esc(r.secret.replace(/(.{4})/g, "$1 ").trim())}</span><button class="btn ghost icon sm" id="cpk">${I("copy", "sm")}</button></div>
          <form id="en" class="row" style="margin-top:14px"><input class="input grow mono" name="code" placeholder="6-digit code" inputmode="numeric" maxlength="7" required><button class="btn primary">Confirm</button></form>`;
        $("#cpk").onclick = () => copy(r.secret);
        $("#en").onsubmit = async (e) => { e.preventDefault(); try { await post("/api/2fa/enable", { code: new FormData(e.target).get("code") }); toast("Two-step sign-in is on"); S.me.totp_on = true; route(); } catch (err) { fail(err); } };
      } catch (e) { fail(e); }
    };
    const off = $("#off");
    if (off) off.onsubmit = async (e) => { e.preventDefault(); if (!(await confirmBox("Turn off two-step sign-in?", "Your account will only be protected by its password.", "Turn off", true))) return; try { await post("/api/2fa/disable", { password: new FormData(off).get("password") }); S.me.totp_on = false; toast("Turned off"); route(); } catch (err) { fail(err); } };
    $("#pw").onsubmit = async (e) => { e.preventDefault(); try { await post("/api/password", Object.fromEntries(new FormData(e.target).entries())); toast("Password changed. Other sessions were signed out."); e.target.reset(); } catch (err) { fail(err); } };
  }

  boot();
})();
