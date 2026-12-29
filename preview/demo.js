/* Demo backend for the Ship preview: answers the dashboard's API calls from sample data in the browser.
   Nothing here reaches a server; changes last until the page is reloaded. */
(function () {
  "use strict";
  const now = Date.now() / 1000, H = 3600, M = 60;
  const CATALOG = window.RD_CATALOG || [];
  const D = {
    me: { id: 1, email: "aadi@radixyn.com", name: "Aadi", role: "owner", totp_on: true },
    servers: [
      { id: 1, name: "hetzner-main", kind: "local", host: "localhost", port: null, user: null, status: "online", public_ip: "203.0.113.24", public_key: "", host_key_pinned: false, apps: 6,
        info: { cpus: 4, mem_total: 7820, mem_used: 3410, disk_total: 152000, disk_used: 61200, load: 0.82, docker: "29.1.0", containers: 9, os: "Ubuntu 24.04 LTS", ok: true } },
      { id: 2, name: "contabo-eu", kind: "ssh", host: "198.51.100.7", port: 22, user: "deploy", status: "online", public_ip: "198.51.100.7", public_key: "", host_key_pinned: true, apps: 2,
        info: { cpus: 6, mem_total: 15990, mem_used: 2950, disk_total: 400000, disk_used: 88000, load: 0.31, docker: "29.1.0", containers: 3, os: "Debian 12", ok: true } },
      { id: 3, name: "do-singapore", kind: "ssh", host: "192.0.2.44", port: 22, user: "root", status: "docker-missing", public_ip: "192.0.2.44", public_key: "", host_key_pinned: true, apps: 0,
        info: { cpus: 2, mem_total: 3920, mem_used: 410, disk_total: 80000, disk_used: 6100, load: 0.05, docker: "", containers: 0, os: "Ubuntu 24.04 LTS", ok: false } },
    ],
    apps: [], deps: [], logs: {}, env: {}, keys: [], seq: 100,
  };
  const dom = (h, https = true) => ({ id: ++D.seq, host: h, https });
  const app = (o) => Object.assign({ status: "live", port: 3000, server_id: 1, health_path: "", resources: { memory: 1024, cpus: 0 }, volumes: [], build: {}, auto_deploy: true,
    has_git_token: false, created_at: now - 20 * 86400, updated_at: now - 2 * H, template: null, preview_of: null, pr: null, domains: [] }, o);
  D.apps = [
    app({ id: 1, name: "shop-web", kind: "git", source: { repo: "https://github.com/aadi100/shop-web", branch: "main", subdir: "" }, domains: [dom("shop.radixyn.com")], build: { previews: { enabled: true, copy_env: false } } }),
    app({ id: 2, name: "notes-api", kind: "git", port: 8000, source: { repo: "https://github.com/aadi100/ai-summarizer", branch: "main", subdir: "" }, domains: [dom("api.notes.radixyn.com")], health_path: "/health" }),
    app({ id: 3, name: "billing-worker", kind: "git", status: "failed", port: 3000, source: { repo: "https://github.com/aadi100/billing", branch: "main", subdir: "" }, domains: [dom("billing.radixyn.com")] }),
    app({ id: 4, name: "maindb", kind: "service", port: 5432, template: "postgres", source: { image: "postgres:17-alpine", template: "postgres" }, volumes: [{ name: "data", path: "/var/lib/postgresql/data" }], auto_deploy: false, build: { backup: { enabled: true, every_hours: 24, keep: 7 } } }),
    app({ id: 5, name: "n8n", kind: "service", port: 5678, template: "n8n", source: { image: "n8nio/n8n:stable", template: "n8n" }, domains: [dom("n8n.radixyn.com")], volumes: [{ name: "data", path: "/home/node/.n8n" }], auto_deploy: false, build: { backup: { enabled: true, every_hours: 24, keep: 7 } } }),
    app({ id: 6, name: "wa-gateway", kind: "service", port: 8080, server_id: 2, template: "evolution-api", source: { image: "evoapicloud/evolution-api:latest", template: "evolution-api" }, domains: [dom("wa.radixyn.com")], volumes: [{ name: "instances", path: "/evolution/instances" }], auto_deploy: false }),
    app({ id: 7, name: "shop-web-pr42", kind: "git", source: { repo: "https://github.com/aadi100/shop-web", branch: "feature/new-checkout", subdir: "" }, domains: [dom("shop-web-pr42.apps.radixyn.com")], preview_of: 1, pr: 42, pr_title: "New checkout page", resources: { memory: 512, cpus: 0 } }),
    app({ id: 8, name: "slides-web", kind: "image", port: 8080, server_id: 2, status: "stopped", source: { image: "ghcr.io/aadi100/radixyn-slides:11" }, domains: [dom("slides.radixyn.com")] }),
    app({ id: 9, name: "crm-stack", kind: "git", port: 8080, source: { repo: "https://github.com/aadi100/radixyn-crm", branch: "main", subdir: "" }, domains: [dom("crm.radixyn.com")], build: { mode: "compose", web_service: "web" } }),
  ];
  const ST = { 1: "Next.js (pnpm)", 2: "FastAPI (Python 3.12)", 3: "Node.js server (npm)", 7: "Next.js (pnpm)", 9: "Docker Compose (3 services)" };
  const msgs = { 1: ["Add product reviews", "Faster image loading", "Fix cart total rounding"], 2: ["Urdu PDF export", "Cache transcripts"], 3: ["Move invoices to Stripe", "Retry failed charges"], 7: ["New checkout page"], 9: ["Add lead scoring worker", "Nightly CRM export"] };
  const mkDep = (aid, i, status, trig, ago, extra) => { const d = Object.assign({ id: ++D.seq, app_id: aid, status, trigger: trig, commit: Math.random().toString(16).slice(2, 12), commit_msg: (msgs[aid] || ["update"])[i % (msgs[aid] || [1]).length],
    image: "rdeploy/x:" + D.seq, error: null, stack: ST[aid] || null, created_at: now - ago, started_at: now - ago + 2, finished_at: now - ago + 48, rollback_of: null, diagnosis: null }, extra || {}); D.deps.push(d); return d; };
  [1, 2, 7, 9].forEach((aid) => { mkDep(aid, 2, "replaced", "webhook", 3 * 86400); mkDep(aid, 1, "replaced", "webhook", 86400); const live = mkDep(aid, 0, "live", aid === 7 ? "PR #42" : "webhook", 2 * H); D.apps.find((a) => a.id === aid).current_deploy = live.id; });
  [4, 5, 6, 8].forEach((aid) => { const d = mkDep(aid, 0, "live", "install", 5 * 86400, { commit: "", commit_msg: null, stack: null }); D.apps.find((a) => a.id === aid).current_deploy = d.id; });
  mkDep(3, 1, "replaced", "webhook", 2 * 86400);
  const bad = mkDep(3, 0, "failed", "webhook", 25 * M, { error: "The app stopped right after starting (exit code 1). Its last output is at the end of the log.", image: null });
  const okBuild = ["Deploy of the app on this server (webhook)", "Cloning https://github.com/aadi100/repo (main)", "Commit 3f9a1c2: latest changes", "Detected: Next.js (pnpm), port 3000",
    "Next.js standalone output: a small, fast image.", "Building the image", "#5 [build 1/6] FROM docker.io/library/node:22-alpine", "#8 [build 4/6] RUN corepack enable && pnpm install --frozen-lockfile",
    "#8 Packages: +412", "#9 [build 5/6] RUN pnpm build", "#9 ✓ Compiled successfully in 21.4s", "#9 ✓ Generating static pages (18/18)", "#12 exporting to image", "#12 naming to rdeploy/app done",
    "Starting the new version", "Waiting for the app to answer on port 3000...", "Answered with HTTP 200.", "Traffic switched to the new version.", "Old version stopped.", "Live in 47s."];
  const badLog = ["Deploy of billing-worker on this server (webhook)", "Cloning https://github.com/aadi100/billing (main)", "Commit 8be20d4: Move invoices to Stripe", "Detected: Node.js server (npm), port 3000",
    "Your code reads these variables, which aren't set here: STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET. Add them under Environment if the app needs them.", "Building the image", "#8 [4/6] RUN npm ci", "#8 added 188 packages in 6s", "#11 naming to rdeploy/billing-worker done",
    "Starting rd-billing-worker", "Waiting for the app to answer on port 3000...", "--- last lines from the app ---", "/app/src/stripe.js:4", "    throw new Error('STRIPE_SECRET_KEY is missing');", "Error: STRIPE_SECRET_KEY is missing",
    "    at Object.<anonymous> (/app/src/stripe.js:4:11)", "Node.js v22.12.0", "Deploy failed: The app stopped right after starting (exit code 1). Its last output is at the end of the log."];
  D.deps.forEach((d) => { D.logs[d.id] = (d.id === bad.id ? badLog : okBuild).map((l, i) => ({ seq: i + 1, ts: d.created_at + i, stream: /^(Deploy|Cloning|Commit|Detected|Building|Starting|Waiting|Answered|Traffic|Old|Live|Your code|Next\.js|---)/.test(l) ? (l.startsWith("Deploy failed") ? "err" : "sys") : (d.id === bad.id && i > 11 ? "app" : "out"), line: l })); });
  bad.diagnosis = null;
  D.env = { 1: [["NEXT_PUBLIC_SITE_URL", "https://shop.radixyn.com", false], ["DATABASE_URL", "x", true], ["STRIPE_KEY", "x", true]], 2: [["DEEPSEEK_API_KEY", "x", true], ["DATABASE_URL", "x", true]], 3: [["DATABASE_URL", "x", true]], 4: [["POSTGRES_USER", "app", true], ["POSTGRES_PASSWORD", "x", true], ["POSTGRES_DB", "app", true]], 5: [["N8N_HOST", "n8n.radixyn.com", false], ["N8N_ENCRYPTION_KEY", "x", true], ["WEBHOOK_URL", "https://n8n.radixyn.com/", false]] };
  D.keys = [{ id: 1, name: "Claude Code on laptop", prefix: "rdk_7Hq2xP", scope: "deploy", created_at: now - 3 * 86400, last_used: now - 40 * M, expires_at: now + 27 * 86400, revoked: 0 }];
  const metrics = (aid, hours) => { const pts = []; const base = { 1: [6, 180, 1024], 2: [14, 310, 1024], 4: [3, 120, 512], 5: [9, 690, 1024], 6: [5, 260, 1024], 7: [2, 140, 512] }[aid] || [4, 90, 1024];
    const n = Math.min(240, hours * 12); for (let i = 0; i < n; i++) { const t = now - hours * H + (hours * H * i) / n; const w = Math.sin(i / 9) + Math.sin(i / 23);
      pts.push({ ts: t, cpu: Math.max(0.2, +(base[0] + w * base[0] * 0.5 + (i % 17 === 0 ? base[0] * 2 : 0)).toFixed(1)), mem_mb: +(base[1] + w * base[1] * 0.08 + i * 0.05).toFixed(1), mem_limit_mb: base[2] }); }
    if (!pts.length) return { points: [], summary: {}, hours }; const c = pts.map((p) => p.cpu), m = pts.map((p) => p.mem_mb);
    return { points: pts, hours, summary: { cpu_avg: +(c.reduce((a, b) => a + b) / c.length).toFixed(1), cpu_max: Math.max(...c), mem_now: m[m.length - 1], mem_max: Math.max(...m), mem_limit: base[2] } }; };
  const depOut = (d) => d && Object.assign({}, d);
  const appOut = (a, full) => { const last = D.deps.filter((d) => d.app_id === a.id).sort((x, y) => y.id - x.id)[0];
    const o = Object.assign({}, a, { last_deploy: depOut(last) }); if (full) o.env = (D.env[a.id] || []).map(([k, v, s]) => ({ key: k, value: s ? "" : v, secret: s, build: false, set: true })); return o; };
  const audit = [["login", "aadi@radixyn.com", "", 5 * M], ["deploy.live", "app:shop-web", "deploy #" + D.apps[0].current_deploy, 2 * H], ["agent.deploy_app", "key:Claude Code on laptop", '{"app": "notes-api", "confirm": true}', 2 * H + 5 * M],
    ["backup.made", "maindb", "scheduled", 6 * H], ["preview.created", "shop-web-pr42", "PR #42: New checkout page", 3 * H], ["env.update", "notes-api", "2 variables", 26 * H], ["2fa.on", "aadi@radixyn.com", "", 4 * 86400]]
    .map(([a, t, d, ago], i) => ({ id: i + 1, ts: now - ago, action: a, target: t, detail: d, ip: "39.40.12.8", email: a.startsWith("agent") ? null : "aadi@radixyn.com" }));
  const security = { score: 88, grade: "B", counts: { bad: 0, warn: 3, ok: 3 }, checks: [
    { level: "warn", title: "wa-gateway uses the 'latest' tag", detail: "A redeploy can silently jump to a new major version.", fix: "Pin a version tag, like :2.3.", target: "app:6", weight: 2 },
    { level: "warn", title: "slides-web has no memory limit", detail: "One runaway app could take the whole server down.", fix: "Set a memory limit in its Settings.", target: "app:8", weight: 3 },
    { level: "warn", title: "contabo-eu disk is 22% full", detail: "Fine for now. Old images are cleaned up after every deploy.", fix: "Nothing to do yet.", target: "server:2", weight: 1 },
    { level: "ok", title: "Every admin uses two-step sign-in", detail: "", fix: "", target: "", weight: 15 }, { level: "ok", title: "The dashboard is only reachable privately or over HTTPS", detail: "", fix: "", target: "", weight: 15 },
    { level: "ok", title: "No database is open to the internet", detail: "", fix: "", target: "", weight: 10 }] };
  const plan = (text) => { const t = text.toLowerCase(), items = []; const gh = text.match(/github\.com\/[\w.-]+\/[\w.-]+/g) || [];
    gh.forEach((u) => items.push({ type: "git", name: u.split("/").pop().toLowerCase().replace(/[^a-z0-9-]/g, "-").slice(0, 30), repo: "https://" + u, branch: "main", why: "Your repository. Detected as a web app.", env: ["DATABASE_URL"], link: null }));
    [["postgres", "postgres"], ["mysql", "mysql"], ["redis", "redis"], ["n8n", "n8n"], ["wordpress", "wordpress"], ["whatsapp", "evolution-api"], ["uptime", "uptime-kuma"], ["mongo", "mongodb"]].forEach(([w, id]) => { if (t.includes(w)) items.push({ type: "template", name: id + (D.apps.some((a) => a.name === id) ? "-2" : ""), template: id, why: "One-click " + id + ", with generated passwords.", env: [] }); });
    const db = items.find((i) => ["postgres", "mysql", "mongodb"].includes(i.template)); if (db) items.filter((i) => i.type === "git").forEach((i) => (i.link = db.name));
    return { source: "ai", summary: items.length ? `${items.length} things to set up, databases first.` : "", items, questions: items.length ? [] : ["Paste a GitHub link or name the tools you want, for example n8n, Postgres or WordPress."], problems: [] }; };
  const diag = { source: "ai", confidence: "high", summary: "The app crashes on start because STRIPE_SECRET_KEY isn't set.",
    cause: "Your latest commit moved invoices to Stripe. src/stripe.js now throws an error when STRIPE_SECRET_KEY is missing, and this app has no such variable, so it stops right after starting. The previous version is still live, so nobody noticed.",
    fix_steps: ["Add STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET under Environment.", "Use your Stripe test keys first, then live keys once it works.", "Deploy again."], findings: [],
    changes: { env_add: [{ key: "STRIPE_SECRET_KEY", why: "read by src/stripe.js" }, { key: "STRIPE_WEBHOOK_SECRET", why: "read by src/webhooks.js" }] } };

  // ---- routing -------------------------------------------------------------------------------------------
  const findApp = (id) => D.apps.find((a) => a.id === +id);
  function simulateDeploy(a, trigger, extra) {
    const d = mkDep(a.id, 0, "building", trigger, 0, Object.assign({ finished_at: null, started_at: now, created_at: Date.now() / 1000, commit_msg: (msgs[a.id] || ["Latest changes"])[0] }, extra || {}));
    const lines = (a.kind === "git" ? okBuild : ["Pulling " + (a.source.image || "image"), "Digest: sha256:4c1f…", "Starting rd-" + a.name, "Waiting for the app to answer...", "Answered with HTTP 200.", "Traffic switched to the new version.", "Live in 6s."]);
    D.logs[d.id] = []; a.status = a.current_deploy ? "deploying" : "building"; let i = 0;
    const iv = setInterval(() => { if (i < lines.length) { const l = lines[i++]; D.logs[d.id].push({ seq: i, ts: Date.now() / 1000, stream: /^(Deploy|Cloning|Commit|Detected|Building|Starting|Waiting|Answered|Traffic|Old|Live|Pulling)/.test(l) ? "sys" : "out", line: l }); if (i > 12) d.status = "starting"; }
      else { clearInterval(iv); D.deps.filter((x) => x.app_id === a.id && x.status === "live").forEach((x) => (x.status = "replaced")); d.status = "live"; d.finished_at = Date.now() / 1000; a.current_deploy = d.id; a.status = "live"; } }, 450);
    return d;
  }
  const routes = [
    ["GET", /^\/api\/state$/, () => ({ version: "__RD_VERSION__", setup_needed: false, ai: { provider: "deepseek", model: "deepseek-flash", ready: true }, user: D.me, csrf: "demo" })],
    ["GET", /^\/api\/overview$/, () => ({ apps: D.apps.reduce((o, a) => ((o[a.status] = (o[a.status] || 0) + 1), o), {}), deploys_week: D.deps.filter((d) => d.created_at > now - 7 * 86400).reduce((o, d) => ((o[d.status] = (o[d.status] || 0) + 1), o), {}),
      recent: D.deps.slice().sort((a, b) => b.created_at - a.created_at).slice(0, 8).map((d) => Object.assign({}, d, { app: findApp(d.app_id).name })), servers: D.servers, security: security.score })],
    ["GET", /^\/api\/apps$/, () => D.apps.map((a) => appOut(a)).sort((a, b) => b.updated_at - a.updated_at)],
    ["GET", /^\/api\/apps\/(\d+)$/, (m) => appOut(findApp(m[1]), true)],
    ["GET", /^\/api\/apps\/(\d+)\/deployments$/, (m) => D.deps.filter((d) => d.app_id === +m[1]).sort((a, b) => b.id - a.id)],
    ["GET", /^\/api\/deployments\/(\d+)$/, (m) => D.deps.find((d) => d.id === +m[1])],
    ["GET", /^\/api\/apps\/(\d+)\/metrics/, (m, q) => metrics(+m[1], +(q.get("hours") || 24))],
    ["GET", /^\/api\/apps\/(\d+)\/services$/, (m) => +m[1] === 9 ? [
      { service: "db", state: "running", status: "Up 2 hours (healthy)", health: "healthy", exit_code: 0, container: "rdc-crm-stack-db-1" },
      { service: "web", state: "running", status: "Up 2 hours", health: "", exit_code: 0, container: "rdc-crm-stack-web-1" },
      { service: "worker", state: "running", status: "Up 2 hours", health: "", exit_code: 0, container: "rdc-crm-stack-worker-1" }] : []],
    ["POST", /^\/api\/apps\/(\d+)\/services\/([\w.-]+)\/(restart|stop|start)$/, () => ({ ok: true })],
    ["GET", /^\/api\/apps\/(\d+)\/runtime-logs/, (m) => { const a = findApp(m[1]); const t = (s) => new Date((Date.now() / 1000 - s) * 1000).toISOString();
      return [5, 4, 3, 2, 1].map((s, i) => `${t(s * 30)} ${["GET / 200 12ms", "GET /api/products 200 38ms", "POST /api/cart 201 54ms", "GET /checkout 200 21ms", "warn: slow query on orders (812ms)"][i]}`).concat([`${t(5)} ${a.name} ready, listening on 0.0.0.0:${a.port}`]).join("\n"); }],
    ["GET", /^\/api\/apps\/(\d+)\/backups$/, (m) => { const a = findApp(m[1]); const files = [0, 1, 2, 3].map((i) => ({ file: `${a.name}-2026122${2 - i}-020000-${a.template === "postgres" ? "db.sql" : "vol-data.tar"}.gz`, size: 3400000 - i * 90000, ts: now - (i * 24 + 20) * H }));
      return { kind: a.template === "postgres" ? "db" : "volumes", schedule: a.build.backup || { enabled: false, every_hours: 24, keep: 7 }, files, restorable: true }; }],
    ["GET", /^\/api\/catalog$/, () => CATALOG],
    ["GET", /^\/api\/servers$/, () => D.servers],
    ["POST", /^\/api\/servers\/(\d+)\/install-docker$/, (m) => { const sv = D.servers.find((s) => s.id === +m[1]); sv.status = "online"; Object.assign(sv.info, { docker: "29.1.0", ok: true }); return { ok: true, message: "Docker 29.1.0 installed.", info: sv.info }; }],
    ["GET", /^\/api\/servers\/(\d+)\/health$/, (m) => D.servers.find((s) => s.id === +m[1]).info],
    ["GET", /^\/api\/security$/, () => security],
    ["GET", /^\/api\/audit/, () => audit],
    ["GET", /^\/api\/settings$/, () => ({ base_domain: "apps.radixyn.com", public_url: "https://deploy.radixyn.com", ai: { provider: "deepseek", model: "deepseek-flash", ready: true }, ai_spend: { calls_30d: 41, usd_30d: 0.0182 }, dashboard_route: { host: "deploy.radixyn.com" }, version: "__RD_VERSION__" })],
    ["GET", /^\/api\/settings\/notify$/, () => ({ config: { events: ["deploy.failed", "app.down", "app.recovered", "app.errors", "backup.failed", "disk.full"], email: { enabled: true, host: "smtp.gmail.com", port: 587, user: "aadi@example.com", from_addr: "aadi@example.com", to: ["aadi@example.com"], has_secret: true }, whatsapp: { enabled: true, base_url: "http://rd-wa-gateway:8080", instance: "alerts", number: "923001234567", has_secret: true }, telegram: { enabled: false } },
      events: { "deploy.failed": "A deploy failed", "deploy.live": "A deploy went live", "app.down": "An app stopped running", "app.recovered": "An app is running again", "app.errors": "An app answers with errors", "backup.failed": "A backup failed", "disk.full": "A server disk is almost full" } })],
    ["GET", /^\/api\/settings\/offsite$/, () => ({ enabled: true, endpoint: "https://s3.eu-central-003.backblazeb2.com", bucket: "radixyn-backups", region: "eu-central-003", prefix: "radixyn-deploy", has_keys: true })],
    ["PUT", /^\/api\/settings\/offsite$/, () => ({ enabled: true, note: "Saved. A test file was written to the bucket." })],
    ["GET", /^\/api\/users$/, () => [Object.assign({ last_login: now - 5 * M }, D.me), { id: 2, email: "sana@radixyn.com", name: "Sana", role: "developer", totp_on: true, last_login: now - 26 * H }]],
    ["GET", /^\/api\/agent-keys$/, () => ({ keys: D.keys, scopes: {}, tools: [] })],
    ["GET", /^\/api\/apps\/(\d+)\/webhook-secret$/, () => ({ secret: "demo-webhook-secret", url: "" })],
    ["GET", /^\/api\/apps\/(\d+)\/env\/(\w+)$/, (m) => ({ value: "sk_test_demo_value_hidden_on_the_real_server" })],
    ["POST", /^\/api\/2fa\/start$/, () => ({ secret: "JBSWY3DPEHPK3PXPJBSWY3DP", uri: "otpauth://totp/Ship:demo", qr_svg: __RD_QR__ })],
    ["POST", /^\/api\/2fa\/enable$/, () => ({ ok: true })],
    ["POST", /^\/api\/ai\/ask$/, (m, q, b) => { const t = String((b && b.question) || "").toLowerCase();
      if (/memory|ram|cpu|slow|heavy/.test(t)) return { source: "ai", answer: "n8n uses the most memory, about 610 MB of its 1 GB limit, with CPU around 9%. shop-web is next at 280 MB. Both have room, so nothing needs changing today.", apps: ["n8n", "shop-web"] };
      if (/disk|space|full/.test(t)) return { source: "ai", answer: "hetzner-main is 40% full and contabo-eu 22%. do-singapore isn't running Docker yet, so press Install Docker on the Servers page before deploying there.", apps: [] };
      return { source: "ai", answer: "One app needs a look: billing-worker's last deploy, 25 minutes ago, stopped right after starting because STRIPE_KEY isn't set. Add it under Environment and deploy again. Everything else is live.", apps: ["billing-worker"] }; }],
    ["GET", /^\/api\/detect/, (m, q) => /compose|stack|crm/i.test(q.get("repo") || "") ? ({ found: true, key: "compose", label: "Docker Compose project (3 services)", port: 8080, compose_file: "compose.yaml",
      compose: { services: ["web", "worker", "db"], web: "web", port: 8080, notes: ["web: ports 8080:8080 aren't opened to the internet. Add a domain to reach the web service through HTTPS."] },
      notes: ["web: ports 8080:8080 aren't opened to the internet. Add a domain to reach the web service through HTTPS."], env_used: { names: ["DATABASE_URL", "SMTP_PASSWORD"] } }) : ({ found: true, label: "Next.js (pnpm)", port: 3000, notes: ["Next.js standalone output: a small, fast image."], env_used: { names: ["DATABASE_URL", "NEXT_PUBLIC_SITE_URL", "STRIPE_KEY"] } })],
    ["POST", /^\/api\/apps$/, (m, q, b) => { const a = app({ id: ++D.seq, name: b.name || "new-app", kind: b.kind, source: b.kind === "git" ? { repo: b.repo, branch: b.branch || "main", subdir: b.subdir || "" } : { image: b.image }, status: "new", port: b.port || 3000,
      domains: [dom((b.domains && b.domains[0]) || `${b.name}.apps.radixyn.com`)], created_at: Date.now() / 1000, updated_at: Date.now() / 1000 }); D.apps.push(a); const d = simulateDeploy(a, "first deploy"); return Object.assign(appOut(a, true), { deploy_id: d.id }); }],
    ["POST", /^\/api\/apps\/(\d+)\/deploy$/, (m) => ({ deploy_id: simulateDeploy(findApp(m[1]), "manual").id })],
    ["POST", /^\/api\/apps\/(\d+)\/move$/, (m, q, b) => { const a = findApp(m[1]); const sv = D.servers.find((x) => x.id === +b.server_id); a.server_id = sv.id; return { deploy_id: simulateDeploy(a, "move to " + sv.name).id }; }],
    ["POST", /^\/api\/apps\/(\d+)\/rollback\/(\d+)$/, (m) => ({ deploy_id: simulateDeploy(findApp(m[1]), "rollback", { rollback_of: +m[2] }).id })],
    ["POST", /^\/api\/apps\/(\d+)\/do\/(\w+)$/, (m) => { const a = findApp(m[1]); a.status = m[2] === "stop" ? "stopped" : "live"; return { status: a.status }; }],
    ["POST", /^\/api\/deployments\/(\d+)\/diagnose$/, (m) => (+m[1] === bad.id ? diag : { source: "rules", summary: "Nothing to fix here.", findings: [], changes: {} })],
    ["POST", /^\/api\/apps\/(\d+)\/ai\/apply$/, (m, q, b) => { const a = findApp(m[1]); (b.env_add || []).forEach((e) => (D.env[a.id] = (D.env[a.id] || []).concat([[e.key, "", true]]))); return { changed: ["variables"], deploy_id: null }; }],
    ["POST", /^\/api\/apps\/(\d+)\/ai\/logs$/, () => ({ source: "ai", health: "healthy", summary: "Healthy. Requests answer in 12 to 54 ms; one slow database query worth an index.", errors: 0, warnings: 1,
      issues: [{ title: "Slow query on orders", explain: "One query took 812 ms, about 20 times the others.", fix: "Add an index on orders(created_at).", count: 1 }], findings: [] })],
    ["POST", /^\/api\/ai\/plan$/, (m, q, b) => plan(b.text || "")],
    ["POST", /^\/api\/catalog\/([\w-]+)$/, (m, q, b) => { const t = CATALOG.find((c) => c.id === m[1]); const a = app({ id: ++D.seq, name: b.name || t.id, kind: "service", template: t.id, port: t.port, source: { image: t.image, template: t.id }, status: "new",
      domains: t.web ? [dom(b.domain || `${b.name || t.id}.apps.radixyn.com`)] : [], auto_deploy: false }); D.apps.push(a); const d = simulateDeploy(a, "install");
      return Object.assign(appOut(a, true), { deploy_id: d.id, connection: t.database ? { variable: "DATABASE_URL", url: `postgresql://app:••••••@rd-${a.name}:${t.port}/app`, host: "rd-" + a.name, port: t.port } : null, note: t.note }); }],
    ["POST", /^\/api\/agent-keys$/, (m, q, b) => { const k = { id: ++D.seq, name: b.name, prefix: "rdk_demo00", scope: b.scope, created_at: Date.now() / 1000, last_used: null, expires_at: +b.days ? Date.now() / 1000 + b.days * 86400 : null, revoked: 0 };
      D.keys.unshift(k); return Object.assign({ token: "rdk_demo_this_is_not_a_real_key_000000" }, k); }],
    ["DELETE", /^\/api\/agent-keys\/(\d+)$/, (m) => { const k = D.keys.find((x) => x.id === +m[1]); if (k) k.revoked = 1; return { ok: true }; }],
    ["PUT", /^\/api\/apps\/(\d+)\/env$/, (m, q, b) => { D.env[+m[1]] = (b.env || []).map((e) => [e.key, e.value, e.secret]); return { env: [], note: "Saved. Redeploy to use the new values." }; }],
    ["POST", /^\/api\/logout$/, () => { window.RD_DEMO_TOAST("This is a preview, so you stay signed in."); return { ok: true }; }],
  ];
  const nativeFetch = window.fetch;
  window.fetch = async function (input, opt) {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    if (!url.pathname.startsWith("/api/")) return nativeFetch.apply(this, arguments);
    const method = ((opt && opt.method) || "GET").toUpperCase();
    let body = {}; try { body = opt && opt.body ? JSON.parse(opt.body) : {}; } catch (e) { body = {}; }
    await new Promise((r) => setTimeout(r, 120 + Math.random() * 180));
    for (const [mth, re, fn] of routes) { const m = url.pathname.match(re); if (m && mth === method) { const data = fn(m, url.searchParams, body);
      return new Response(typeof data === "string" ? data : JSON.stringify(data), { status: 200, headers: { "content-type": typeof data === "string" ? "text/plain" : "application/json" } }); } }
    if (method !== "GET") return new Response(JSON.stringify({ ok: true, note: "Saved in this preview only.", deploy_id: null, changed: [], message: "Done (preview)." }), { status: 200, headers: { "content-type": "application/json" } });
    return new Response(JSON.stringify({ error: "Not in the preview." }), { status: 404, headers: { "content-type": "application/json" } });
  };
  window.EventSource = function (path) {
    const id = +(String(path).match(/deployments\/(\d+)/) || [])[1]; const ls = {}; let seq = 0, closed = false;
    this.addEventListener = (ev, fn) => (ls[ev] = fn); this.close = () => (closed = true);
    const tick = () => { if (closed) return; const lines = (D.logs[id] || []).filter((l) => l.seq > seq); if (lines.length) { seq = lines[lines.length - 1].seq; ls.lines && ls.lines({ data: JSON.stringify(lines) }); }
      const d = D.deps.find((x) => x.id === id); if (d && !["queued", "building", "starting"].includes(d.status) && !lines.length) { ls.done && ls.done({ data: JSON.stringify({ status: d.status }) }); return; } setTimeout(tick, 400); };
    setTimeout(tick, 60);
  };
  document.addEventListener("click", (e) => { if (e.target.closest("[data-demo-dl]")) { e.preventDefault(); window.RD_DEMO_TOAST("On your own server this downloads the backup file."); } });
  window.RD_DEMO_TOAST = (msg) => { const t = document.createElement("div"); t.className = "toast"; t.textContent = msg; const host = document.getElementById("toasts"); if (host) { host.appendChild(t); setTimeout(() => t.remove(), 3200); } };
})();
