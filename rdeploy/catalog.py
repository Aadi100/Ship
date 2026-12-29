"""One-click apps and databases. Every image here was checked to exist on its registry (Dec 22 and Dec 28, 2026).

Databases are never published to the internet by default: apps reach them over the private `rdeploy` network
at rd-<name>:<port>. Passwords are generated, stored encrypted, and handed to linked apps as variables.
"""
from __future__ import annotations

import secrets
import string
from urllib.parse import quote

from . import security

T = {}


def _t(id_, **kw):
    kw.setdefault("volumes", [])
    kw.setdefault("env", {})
    kw.setdefault("memory", 512)
    kw.setdefault("web", False)
    kw.setdefault("database", False)
    kw.setdefault("requires", [])
    T[id_] = {"id": id_, **kw}


# ---- databases -----------------------------------------------------------------------------------------------
_t("postgres", name="PostgreSQL", category="Databases", image="postgres:17-alpine", port=5432, database=True,
   description="The most popular open-source SQL database.", volumes=[{"name": "data", "path": "/var/lib/postgresql/data"}],
   env={"POSTGRES_USER": "app", "POSTGRES_PASSWORD": "{gen}", "POSTGRES_DB": "app"},
   link={"var": "DATABASE_URL", "url": "postgresql://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{host}:5432/{POSTGRES_DB}"})
_t("mysql", name="MySQL", category="Databases", image="mysql:8.4", port=3306, database=True, memory=768,
   description="Classic SQL database, used by WordPress and many PHP apps.", volumes=[{"name": "data", "path": "/var/lib/mysql"}],
   env={"MYSQL_ROOT_PASSWORD": "{gen}", "MYSQL_DATABASE": "app", "MYSQL_USER": "app", "MYSQL_PASSWORD": "{gen}"},
   link={"var": "DATABASE_URL", "url": "mysql://{MYSQL_USER}:{MYSQL_PASSWORD}@{host}:3306/{MYSQL_DATABASE}"})
_t("mariadb", name="MariaDB", category="Databases", image="mariadb:11.4", port=3306, database=True,
   description="Open-source MySQL-compatible database.", volumes=[{"name": "data", "path": "/var/lib/mysql"}],
   env={"MARIADB_ROOT_PASSWORD": "{gen}", "MARIADB_DATABASE": "app", "MARIADB_USER": "app", "MARIADB_PASSWORD": "{gen}"},
   link={"var": "DATABASE_URL", "url": "mysql://{MARIADB_USER}:{MARIADB_PASSWORD}@{host}:3306/{MARIADB_DATABASE}"})
_t("redis", name="Redis", category="Databases", image="redis:7-alpine", port=6379, database=True, memory=256,
   description="In-memory cache and queue store.", volumes=[{"name": "data", "path": "/data"}],
   env={"REDIS_PASSWORD": "{gen}"}, command=["sh", "-c", 'exec redis-server --requirepass "$REDIS_PASSWORD" --appendonly yes'],
   link={"var": "REDIS_URL", "url": "redis://:{REDIS_PASSWORD}@{host}:6379/0"})
_t("valkey", name="Valkey", category="Databases", image="valkey/valkey:8-alpine", port=6379, database=True, memory=256,
   description="Fully open-source Redis replacement.", volumes=[{"name": "data", "path": "/data"}],
   env={"VALKEY_PASSWORD": "{gen}"}, command=["sh", "-c", 'exec valkey-server --requirepass "$VALKEY_PASSWORD" --appendonly yes'],
   link={"var": "REDIS_URL", "url": "redis://:{VALKEY_PASSWORD}@{host}:6379/0"})
_t("mongodb", name="MongoDB", category="Databases", image="mongo:8", port=27017, database=True, memory=1024,
   description="Document database.", volumes=[{"name": "data", "path": "/data/db"}],
   env={"MONGO_INITDB_ROOT_USERNAME": "app", "MONGO_INITDB_ROOT_PASSWORD": "{gen}"},
   link={"var": "MONGO_URL", "url": "mongodb://{MONGO_INITDB_ROOT_USERNAME}:{MONGO_INITDB_ROOT_PASSWORD}@{host}:27017/?authSource=admin"})

# ---- apps ------------------------------------------------------------------------------------------------------
_t("n8n", name="n8n", category="Automation", image="n8nio/n8n:stable", port=5678, web=True, memory=1024,
   description="Workflow automation. Your own n8n with HTTPS and a saved encryption key.",
   volumes=[{"name": "data", "path": "/home/node/.n8n"}], health_path="/healthz",
   env={"N8N_HOST": "{host_public}", "N8N_PROTOCOL": "https", "N8N_PORT": "5678", "WEBHOOK_URL": "{url}/",
        "N8N_ENCRYPTION_KEY": "{gen}", "GENERIC_TIMEZONE": "{tz}", "TZ": "{tz}", "N8N_RUNNERS_ENABLED": "true",
        "N8N_PROXY_HOPS": "1", "N8N_DIAGNOSTICS_ENABLED": "false"})
_t("evolution-api", name="Evolution API", category="Messaging", image="evoapicloud/evolution-api:latest", port=8080, web=True,
   memory=1024, description="WhatsApp API (unofficial, connects by QR). Comes with its own PostgreSQL and Redis.",
   volumes=[{"name": "instances", "path": "/evolution/instances"}],
   requires=[{"template": "postgres", "suffix": "db"}, {"template": "redis", "suffix": "cache"}],
   env={"SERVER_URL": "{url}", "AUTHENTICATION_API_KEY": "{gen}", "DATABASE_PROVIDER": "postgresql",
        "DATABASE_CONNECTION_URI": "{dep:db:url}", "CACHE_REDIS_ENABLED": "true", "CACHE_REDIS_URI": "{dep:cache:url}",
        "CACHE_LOCAL_ENABLED": "false", "DEL_INSTANCE": "false", "LANGUAGE": "en"},
   note="Unofficial WhatsApp connections can get numbers banned. Use with care.")
_t("uptime-kuma", name="Uptime Kuma", category="Monitoring", image="louislam/uptime-kuma:2", port=3001, web=True, memory=384,
   description="Uptime monitoring with alerts to WhatsApp, Telegram, email and more.",
   volumes=[{"name": "data", "path": "/app/data"}])
_t("gitea", name="Gitea", category="Developer tools", image="gitea/gitea:1-rootless", port=3000, web=True,
   description="Your own lightweight GitHub.", volumes=[{"name": "data", "path": "/var/lib/gitea"}, {"name": "config", "path": "/etc/gitea"}],
   env={"GITEA__server__ROOT_URL": "{url}/", "GITEA__security__INSTALL_LOCK": "false"})
_t("vaultwarden", name="Vaultwarden", category="Security", image="vaultwarden/server:latest-alpine", port=80, web=True, memory=256,
   description="Password manager that works with the Bitwarden apps.", volumes=[{"name": "data", "path": "/data"}],
   env={"DOMAIN": "{url}", "SIGNUPS_ALLOWED": "true", "ADMIN_TOKEN": ""}, health_path="/alive",
   note="Turn SIGNUPS_ALLOWED to false once your accounts exist.")
_t("metabase", name="Metabase", category="Analytics", image="metabase/metabase:latest", port=3000, web=True, memory=1536,
   description="Dashboards and charts on top of your databases.", volumes=[{"name": "data", "path": "/metabase-data"}],
   env={"MB_DB_FILE": "/metabase-data/metabase.db", "MB_SITE_URL": "{url}"}, health_path="/api/health")
_t("open-webui", name="Open WebUI", category="AI", image="ghcr.io/open-webui/open-webui:main", port=8080, web=True, memory=2048,
   description="A ChatGPT-style interface for DeepSeek, OpenAI-compatible APIs or local models.",
   volumes=[{"name": "data", "path": "/app/backend/data"}],
   env={"WEBUI_SECRET_KEY": "{gen}", "OPENAI_API_BASE_URL": "https://api.deepseek.com/v1", "OPENAI_API_KEY": "",
        "ENABLE_SIGNUP": "true"}, note="Add your DeepSeek key as OPENAI_API_KEY to chat with DeepSeek.")
_t("flowise", name="Flowise", category="AI", image="flowiseai/flowise:latest", port=3000, web=True, memory=1024,
   description="Build AI agents and chatbots visually.", volumes=[{"name": "data", "path": "/root/.flowise"}],
   env={"PORT": "3000", "DATABASE_PATH": "/root/.flowise", "SECRETKEY_PATH": "/root/.flowise"})
_t("nocodb", name="NocoDB", category="Productivity", image="nocodb/nocodb:latest", port=8080, web=True,
   description="Turns a database into a smart spreadsheet, like Airtable.", volumes=[{"name": "data", "path": "/usr/app/data"}],
   requires=[{"template": "postgres", "suffix": "db"}],
   env={"NC_DB": "{dep:db:nc}", "NC_AUTH_JWT_SECRET": "{gen}", "NC_PUBLIC_URL": "{url}"})
_t("wordpress", name="WordPress", category="Websites", image="wordpress:6-apache", port=80, web=True,
   description="The world's most used website builder, with its own MySQL.", volumes=[{"name": "html", "path": "/var/www/html"}],
   requires=[{"template": "mysql", "suffix": "db"}],
   env={"WORDPRESS_DB_HOST": "{dep:db:host}:3306", "WORDPRESS_DB_USER": "{dep:db:MYSQL_USER}",
        "WORDPRESS_DB_PASSWORD": "{dep:db:MYSQL_PASSWORD}", "WORDPRESS_DB_NAME": "{dep:db:MYSQL_DATABASE}"})
_t("ghost", name="Ghost", category="Websites", image="ghost:5-alpine", port=2368, web=True, memory=768,
   description="A fast blog and newsletter platform, with its own MySQL.", volumes=[{"name": "content", "path": "/var/lib/ghost/content"}],
   requires=[{"template": "mysql", "suffix": "db"}],
   env={"url": "{url}", "database__client": "mysql", "database__connection__host": "{dep:db:host}",
        "database__connection__user": "{dep:db:MYSQL_USER}", "database__connection__password": "{dep:db:MYSQL_PASSWORD}",
        "database__connection__database": "{dep:db:MYSQL_DATABASE}"},
   note="Open your-domain/ghost to create the owner account.")
_t("umami", name="Umami", category="Analytics", image="umamisoftware/umami:postgresql-latest", port=3000, web=True,
   description="Simple, private website analytics (a Google Analytics alternative), with its own PostgreSQL.",
   requires=[{"template": "postgres", "suffix": "db"}], health_path="/api/heartbeat",
   env={"DATABASE_URL": "{dep:db:url}", "APP_SECRET": "{gen}"},
   note="Sign in with admin / umami, then change the password right away.")
_t("listmonk", name="listmonk", category="Messaging", image="listmonk/listmonk:latest", port=9000, web=True, memory=256,
   description="Newsletters and mailing lists, with its own PostgreSQL.", requires=[{"template": "postgres", "suffix": "db"}],
   volumes=[{"name": "uploads", "path": "/listmonk/uploads"}],
   command=["sh", "-c", "./listmonk --install --idempotent --yes --config '' && ./listmonk --upgrade --yes --config '' && exec ./listmonk --config ''"],
   env={"LISTMONK_app__address": "0.0.0.0:9000", "LISTMONK_db__host": "{dep:db:host}", "LISTMONK_db__port": "5432",
        "LISTMONK_db__user": "{dep:db:POSTGRES_USER}", "LISTMONK_db__password": "{dep:db:POSTGRES_PASSWORD}",
        "LISTMONK_db__database": "{dep:db:POSTGRES_DB}", "LISTMONK_db__ssl_mode": "disable",
        "LISTMONK_ADMIN_USER": "admin", "LISTMONK_ADMIN_PASSWORD": "{gen}", "TZ": "{tz}"},
   note="The admin password is under Environment (LISTMONK_ADMIN_PASSWORD).")
_t("directus", name="Directus", category="Developer tools", image="directus/directus:11", port=8055, web=True, memory=768,
   description="Instant API and admin panel for your content.", health_path="/server/health",
   volumes=[{"name": "database", "path": "/directus/database"}, {"name": "uploads", "path": "/directus/uploads"}],
   env={"DB_CLIENT": "sqlite3", "DB_FILENAME": "/directus/database/data.db", "SECRET": "{gen}", "PUBLIC_URL": "{url}",
        "ADMIN_EMAIL": "admin@example.com", "ADMIN_PASSWORD": "{gen}"},
   note="Sign in as admin@example.com with ADMIN_PASSWORD from Environment, then change both.")
_t("grafana", name="Grafana", category="Monitoring", image="grafana/grafana:latest", port=3000, web=True, memory=384,
   description="Dashboards and alerts for metrics and logs.", volumes=[{"name": "data", "path": "/var/lib/grafana"}],
   health_path="/api/health", env={"GF_SERVER_ROOT_URL": "{url}", "GF_SECURITY_ADMIN_PASSWORD": "{gen}", "GF_ANALYTICS_REPORTING_ENABLED": "false"},
   note="Sign in as admin with GF_SECURITY_ADMIN_PASSWORD from Environment.")
_t("nextcloud", name="Nextcloud", category="Productivity", image="nextcloud:apache", port=80, web=True, memory=1024,
   description="Your own Google Drive: files, calendar and contacts, with its own MariaDB.",
   volumes=[{"name": "html", "path": "/var/www/html"}], requires=[{"template": "mariadb", "suffix": "db"}],
   env={"MYSQL_HOST": "{dep:db:host}", "MYSQL_DATABASE": "{dep:db:MARIADB_DATABASE}", "MYSQL_USER": "{dep:db:MARIADB_USER}",
        "MYSQL_PASSWORD": "{dep:db:MARIADB_PASSWORD}", "NEXTCLOUD_TRUSTED_DOMAINS": "{host_public}", "OVERWRITEPROTOCOL": "https",
        "TRUSTED_PROXIES": "172.16.0.0/12"})

TEMPLATES = T


def public() -> list[dict]:
    keep = ("id", "name", "category", "image", "port", "web", "database", "description", "note", "memory")
    return [{k: t.get(k) for k in keep} | {"requires": [r["template"] for r in t["requires"]]} for t in T.values()]


def get(tid: str) -> dict:
    if tid not in T:
        raise security.Invalid("No such one-click app.")
    return T[tid]


def _gen(n: int = 32) -> str:
    a = string.ascii_letters + string.digits
    return "".join(secrets.choice(a) for _ in range(n))


def link_url(t: dict, name: str, env: dict) -> tuple[str, str]:
    vals = {k: quote(str(v), safe="") for k, v in env.items()}
    return t["link"]["var"], t["link"]["url"].format(host=f"rd-{name}", **vals)


def plan(tid: str, name: str, domain: str | None, tz: str = "UTC") -> list[dict]:
    """Every container to create for one install, dependencies first."""
    t = get(tid)
    specs: list[dict] = []
    deps: dict[str, dict] = {}
    for r in t["requires"]:
        dn = f"{name}-{r['suffix']}"
        sub = plan(r["template"], security.name(dn), None, tz)
        specs += sub
        deps[r["suffix"]] = sub[-1]
    url = f"https://{domain}" if domain else ""
    env = {}
    for k, v in t["env"].items():
        v = str(v)
        v = v.replace("{gen}", _gen()).replace("{url}", url).replace("{host_public}", domain or "").replace("{tz}", tz)
        if "{dep:" in v:
            import re
            def sub_dep(m):
                d = deps[m.group(1)]
                tpl = T[d["template"]]
                if m.group(2) == "url":
                    return link_url(tpl, d["name"], d["env_map"])[1]
                if m.group(2) == "host":
                    return f"rd-{d['name']}"
                if m.group(2) == "nc":     # NocoDB's own pg:// format
                    e = d["env_map"]
                    return f"pg://rd-{d['name']}:5432?u={e['POSTGRES_USER']}&p={e['POSTGRES_PASSWORD']}&d={e['POSTGRES_DB']}"
                return d["env_map"].get(m.group(2), "")
            v = re.sub(r"\{dep:([a-z]+):([A-Za-z_]+)\}", sub_dep, v)
        env[k] = v
    spec = {"name": name, "template": tid, "web": t["web"], "domain": domain if t["web"] else None, "port": t["port"],
            "health_path": t.get("health_path", ""), "env_map": env,
            "env": [{"key": k, "value": v, "secret": True} for k, v in env.items()],
            "volumes": [dict(v) for v in t["volumes"]], "resources": {"memory": t["memory"], "cpus": 0},
            "source": {"image": t["image"], "template": tid, "command": t.get("command") or [], "container_port": t["port"]}}
    specs.append(spec)
    return specs


def connection(t: dict, name: str, env: dict) -> dict | None:
    if not t.get("database"):
        return None
    var, url = link_url(t, name, env)
    return {"variable": var, "url": url, "host": f"rd-{name}", "port": t["port"]}
