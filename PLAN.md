# Ship: plan and roadmap

Goal (Aadi, Dec 22, 2026): his own product in the Coolify space, newer and AI-first. DeepSeek is the only AI.

## Done in v0.1.0 (Dec 22, 2026)
- Deploy engine: Git/image/template, stack detection for 10 stacks, zero-downtime switch, rollback, cancel, push webhooks
- Caddy edge proxy with automatic HTTPS, sslip.io defaults, base domain, dashboard domain; routes re-pushed on restart
- AI: describe-to-deploy plans, build doctor with one-press fixes, log doctor, Dockerfile writer, 18 offline rules, injection guard
- 16 one-click apps with dependencies (Evolution API brings its own Postgres + Redis), database linking
- Backups with schedule, download and restore (proved: Postgres dump, drop table, restore, data back)
- Multi-server over SSH with per-server keys and pinned host keys (proved against a real SSH server)
- Auth: setup code, scrypt, 2-step codes, roles, CSRF, throttling, audit log; security center with score
- Dashboard: 12 screens, Radixyn design tokens, light/dark, phone layout, live deploy logs
- Alerts to WhatsApp (Evolution API), Telegram and signed webhooks; app-down monitor every minute; disk-full check
- Installer (install.sh), Dockerfile, compose; 23 fast tests + real-Docker end-to-end test

## Done in v0.2.0 (Dec 22, 2026, night)
- World scan: Coolify 4.x (MCP, Railpack, previews, S3 backups, metrics), Railway/Render/Vercel 2026 (agent MCPs, per-PR previews)
- Preview deployments per pull request (opt-in per app; forks skipped; secrets copied only if allowed; removed on close)
- MCP endpoint /mcp for AI agents: read and deploy keys, dry run unless confirm=true, 30 calls/min, audited
- NOT yet: dashboard screens for previews and agent keys (API works), clickable preview artifact

## Done in v0.3.0 (Dec 23, 1 AM)
- Dashboard: previews switch + PR badges, AI agents card (create/revoke keys, MCP config), Usage tab with CPU/memory charts and advice
- Metrics sampled every minute (7 days kept); code scan for env vars the app reads but doesn't have (logged, shown at create, used by the build doctor)
- Clickable preview artifact "Ship preview" (preview/index.html from scripts/build_preview.py, demo backend in preview/demo.js)

## Old resume list (done)
1. Dashboard: Previews switch in app Settings, PR badge on preview apps, Settings > AI agents (create/revoke keys, MCP config snippet)
2. Round 8: per-app CPU/memory history (sample docker stats each minute, 24h, sparklines) + scan code for env var names not set
3. Clickable preview artifact: dashboard with a demo backend (mock API in JS), then send Aadi the link
4. Then S3 off-server backups, compose stacks, install-Docker button

## Done in v0.4.0 (Dec 23, 1 to 1:20 AM)
- Off-server backups to S3-compatible storage (Backblaze B2, Cloudflare R2, Wasabi, AWS): Settings > Off-server backups, tested on save, every backup uploaded (rdeploy/offsite.py, SigV4 checked against botocore)
- Install Docker on a new Ubuntu/Debian server with one press (Servers page, owner only, Docker's official apt repo, rdeploy/dockerinstall.py)
- Preview artifact updated (third demo server waits for Docker); 30 tests pass
- Not tried for real: S3 upload to a real bucket, Docker install over SSH on a real VPS

## Done in v0.5.0 (Dec 24, 1:15 to 1:45 AM)
- Docker Compose projects from a repo (rdeploy/compose.py): safety check (no privileged, host network, docker.sock, host folders, extra capabilities, outside-repo builds), ports not opened (proxy + HTTPS instead), web service joined to the proxy, env in rdeploy.env, logs capped, restart policy. Auto-used when a repo only has a compose file. Real Docker test passed (tests/e2e_compose.py): build, domain, file mount, restart, redeploy, delete keeps volumes
- Urdu interface (web/i18n.js, right to left, Noto Naskh font, picker in the sidebar); long help sentences stay English for now
- Services card for Compose apps: each service's state, its logs, restart one service (checked on real Docker)
- Preview: compose demo app crm-stack, Compose detection on the New app page, Urdu switch; 52 tests pass

## Done in v0.6.0 and v0.7.0 (Dec 28, on the weekly credit)
- Compose rollback rebuilds the saved commit; apps whose old image was cleaned up do the same
- Email alerts (SMTP, STARTTLS or SSL); "app answers with errors" alerts after 3 failed HTTP checks; Compose apps no longer flagged as down
- Builders for PHP/Laravel, Ruby/Rails/Rack, Rust, Java (Maven, Gradle, Spring Boot) and .NET (rdeploy/builders.py)
- Move an app to another server (Settings tab): the new copy must answer before the old one stops; a failed move leaves the app where it was
- Ask Ship (Overview): questions about your apps and servers, answered by DeepSeek from live data, read only; simple answers without a key
- QR code for two-step sign-in (drawn on the server with segno)
- Six more one-click apps: Ghost, Umami, listmonk, Directus, Grafana, Nextcloud (22 in all). Grafana and Umami installed on real Docker
- Fixed: a failed first install now shows as Failed (was stuck on Building); installs refuse to reuse an old database volume whose password no longer matches
- Not tried for real: sending email through a real mail server, moving between two real VPS, Ruby/Rust/Java/.NET builds (need package downloads)

## Resume here
0. Next ideas: data apps move with their volumes, uptime history page, per-app cost estimate, more one-click apps (Plausible, Supabase, Mattermost)
1. Translate the remaining long help sentences to Urdu; Urdu on sign-in pages
2. DONE Dec 28: Compose rollback rebuilds the saved commit (also used when an app's old image was cleaned up); real Docker checked
3. DONE Dec 28: email alerts (SMTP with STARTTLS/SSL) and 'app answers with errors' alerts (3 failed HTTP checks in a row); Compose apps no longer reported as down. Still to do: move an app between servers
4. DONE Dec 28: builders for PHP/Laravel, Ruby/Rails/Rack, Rust, Java (Maven, Gradle, Spring Boot) and .NET (rdeploy/builders.py; plain PHP checked on real Docker, the rest need network for their packages and were checked by tests only). AI ops chat and QR for 2-step setup DONE Dec 28 (see below)
5. DONE Dec 28: move an app between servers (stateless apps; data apps move by backup + restore)

## Next rounds (older list; 1, 3 part, 5, 6 done)
1. Preview deployments for pull requests (own subdomain per PR, removed on merge)
2. Docker Compose stacks from a repo; Nixpacks/Railpack-style builders for more languages (PHP, Ruby, Rust, Java)
3. Install Docker on a new server from the dashboard; move an app between servers
4. Email alerts; alert when an app answers with errors (HTTP health over time)
5. Off-server backups to S3-compatible storage (Backblaze B2, Cloudflare R2, Hetzner Storage Box)
6. Metrics history (CPU, memory per app over time) and uptime checks
7. AI cost and scaling advice from real usage; "AI ops chat" that answers questions about your servers
8. Urdu interface option; QR code for 2-step setup
9. Multi-tenant mode if Aadi wants to sell it as a hosted service (teams, billing, quotas)
