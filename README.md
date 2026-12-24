# Ship

Your own Coolify-style platform, rebuilt AI-first. Install it on any Ubuntu or Debian VPS, then deploy apps from
GitHub, Docker images and one-click templates, each with automatic HTTPS. When a build breaks, DeepSeek reads the log,
explains the cause in plain words and offers a fix you apply with one press.

Version 0.1.0. Original code, written from scratch. No code is copied from Coolify, Dokploy or CapRover.

## What it does

| Area | What you get |
|---|---|
| Deploy | Git repo (public, or private with a token), Docker image or one-click template. Push to deploy through a signed GitHub webhook. Zero-downtime switch: the new version must answer before traffic moves. Rollback to any earlier image in one click, with no rebuild. |
| Stack detection | Writes a production, non-root Dockerfile for Next.js (standalone too), Vite/React/Vue/Angular static sites, Node servers, FastAPI, Flask, Django, Streamlit, Python workers, Go and plain HTML. Uses your own Dockerfile when the repo has one. |
| HTTPS and domains | One Caddy proxy per server. Let's Encrypt certificates automatically. Free `name.IP.sslip.io` addresses until you have a domain. Wildcard base domain option. |
| AI (DeepSeek only) | **Describe it:** "my FastAPI repo with Postgres and n8n" turns into a checked plan. **Build doctor:** explains failed deploys and proposes a Dockerfile, port, memory or variable fix. **Log doctor:** reads a running app's logs. **Dockerfile writer** for stacks it can't detect. Works without a key too, using 18 built-in rules for the most common failures. |
| One-click apps | PostgreSQL, MySQL, MariaDB, Redis, Valkey, MongoDB, n8n, Evolution API (with its own Postgres and Redis), Uptime Kuma, Gitea, Vaultwarden, Metabase, Open WebUI (DeepSeek-ready), Flowise, NocoDB and WordPress. Passwords generated and stored encrypted. "Connect" gives an app its DATABASE_URL. |
| Backups | Daily database dumps (Postgres, MySQL, MariaDB, MongoDB, Redis, Valkey) and volume archives, kept for 7 days by default. Download and restore from the dashboard. |
| Servers | This server plus any number of VPSes over SSH. Each gets its own key, and its identity is pinned on first contact. CPU, memory and disk shown live. |
| Alerts | WhatsApp (through your own Evolution API), Telegram or a signed webhook (works with n8n) when a deploy fails, an app goes down or comes back, a backup fails or a disk passes 90%. An app monitor checks every minute. |
| Team | Owner, admin, developer and viewer roles. Two-step sign-in. Full activity log. |
| Security center | Live score with fixes: 2-step sign-in, dashboard exposure, open database ports, missing memory limits, `latest` tags, secrets stored as plain text, root containers, full disks. |

## Secure by default

These choices respond to the class of problems in Coolify's January 2026 advisories (command injection and key leaks):

- No command is ever built as a shell string from your input. Docker and Git run as argument lists; every name, domain,
  branch, image, path and port goes through a strict validator first (tests try injection payloads).
- Server SSH keys, Git tokens, variable values and 2-step secrets are encrypted at rest (Fernet). The key lives
  outside the database. Private keys are never sent to the browser.
- Variable values travel to containers in a 0600 file that's deleted right away, never on a command line, and are
  replaced with •••••• in every log line.
- Containers run with `no-new-privileges`, a process limit, a memory limit and capped logs. Generated images run as a
  non-root user. Host folder mounts and the Docker socket are off limits to apps.
- Dashboard: 127.0.0.1 only by default (SSH tunnel), or its own HTTPS domain. Strict CSP, CSRF tokens, SameSite
  cookies, scrypt passwords, sign-in throttling, a one-time setup code so nobody can claim a fresh install.
- AI safety: logs and repository files are treated as untrusted data, secrets are redacted before anything goes to
  DeepSeek, and the AI can only propose changes from a fixed list. AI-written Dockerfiles that pipe downloads into a
  shell, touch the Docker socket or open reverse shells are blocked.

## Install

See [SETUP.md](SETUP.md). Short version, on a fresh Ubuntu 22.04/24.04 VPS (2 GB RAM or more):

```
sudo bash install.sh
```

## Develop and test

```
pip install -r requirements-dev.txt
python -m pytest -q tests            # fast suite, fake Docker
python tests/e2e_engine.py file:///path/to/repo   # real Docker (needs RDEPLOY_ALLOW_LOCAL_REPOS=1 semantics built in)
RDEPLOY_DATA_DIR=/tmp/rd python -m rdeploy.main   # dashboard on http://127.0.0.1:8800
```

## Layout

- `rdeploy/engine.py` deploy pipeline, health checks, zero-downtime switch, rollback
- `rdeploy/detect.py` stack detection and Dockerfile writer
- `rdeploy/proxy.py` Caddy config, validation and graceful reload
- `rdeploy/ai.py` DeepSeek features, offline rules, Dockerfile guard
- `rdeploy/catalog.py` one-click apps; `rdeploy/backups.py` backups and restore
- `rdeploy/security.py` validators, encryption, passwords, 2-step codes; `rdeploy/guard.py` security center
- `rdeploy/main.py` API and auth; `web/` dashboard (plain JS, Radixyn design tokens, light and dark)
