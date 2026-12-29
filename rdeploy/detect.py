"""Looks at a repository and works out how to build and run it, then writes a production Dockerfile.

No AI needed for the common stacks (Node, Next.js, Vite/React/Vue static sites, Python FastAPI/Flask/Django, Go,
plain static sites). When nothing matches, the AI module can propose a Dockerfile instead.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Callable, Protocol


class Files(Protocol):
    def exists(self, rel: str) -> bool: ...
    def read(self, rel: str) -> str: ...
    def listing(self) -> list[str]: ...


@dataclass
class Stack:
    key: str                     # node-server, nextjs, static-spa, python-fastapi, ...
    label: str                   # what the person sees: "Next.js (pnpm)"
    language: str
    port: int | None
    dockerfile: str | None       # generated Dockerfile, None when the repo has its own
    dockerfile_path: str = "Dockerfile"
    start: str = ""
    notes: list[str] = field(default_factory=list)
    found: bool = True

    def dict(self):
        return asdict(self)


class DirFiles:
    def __init__(self, root: str):
        from pathlib import Path
        self.root = Path(root)

    def exists(self, rel):
        return (self.root / rel).exists()

    def read(self, rel):
        p = self.root / rel
        return p.read_text(errors="replace")[:200_000] if p.is_file() else ""

    def listing(self):
        out = []
        for p in self.root.rglob("*"):
            rel = p.relative_to(self.root).as_posix()
            if any(part in ("node_modules", ".git", ".venv", "venv", "__pycache__", "dist", "build") for part in rel.split("/")):
                continue
            if rel.count("/") <= 3 and p.is_file():
                out.append(rel)
        return sorted(out)[:3000]


DOCKERIGNORE = """.git
node_modules
.venv
venv
__pycache__
*.pyc
.env
.env.*
!.env.example
dist
.next/cache
coverage
.DS_Store
"""

HARDEN = "# Built by Ship. Runs as a non-root user.\n"


def _pkg_manager(f: Files) -> tuple[str, str, str]:
    """(name, install command, run prefix)"""
    if f.exists("pnpm-lock.yaml"):
        return "pnpm", "corepack enable && pnpm install --frozen-lockfile", "pnpm"
    if f.exists("yarn.lock"):
        return "yarn", "corepack enable && yarn install --frozen-lockfile", "yarn"
    if f.exists("bun.lockb") or f.exists("bun.lock"):
        return "bun", "npm i -g bun && bun install --frozen-lockfile", "bun run"
    if f.exists("package-lock.json"):
        return "npm", "npm ci", "npm run"
    return "npm", "npm install", "npm run"


def _node_version(f: Files, pkg: dict) -> str:
    for src in (f.read(".nvmrc"), f.read(".node-version")):
        m = re.search(r"(\d{2})", src or "")
        if m:
            return m.group(1)
    eng = str((pkg.get("engines") or {}).get("node", ""))
    m = re.search(r"(\d{2})", eng)
    if m and 18 <= int(m.group(1)) <= 26:
        return m.group(1)
    return "22"


def _python_version(f: Files) -> str:
    for src in (f.read(".python-version"), f.read("runtime.txt")):
        m = re.search(r"3\.(\d{1,2})", src or "")
        if m and 9 <= int(m.group(1)) <= 14:
            return f"3.{m.group(1)}"
    m = re.search(r'requires-python\s*=\s*"[^"]*3\.(\d{1,2})', f.read("pyproject.toml"))
    if m and 9 <= int(m.group(1)) <= 13:
        return f"3.{max(int(m.group(1)), 11)}"
    return "3.12"


def _expose(dockerfile: str) -> int | None:
    m = re.search(r"(?im)^\s*EXPOSE\s+(\d+)", dockerfile)
    return int(m.group(1)) if m else None


def _procfile(f: Files) -> str:
    m = re.search(r"(?m)^web:\s*(.+)$", f.read("Procfile"))
    return m.group(1).strip() if m else ""


NGINX_SPA = r"""server {
  listen 8080;
  root /usr/share/nginx/html;
  index index.html;
  location / { try_files $uri $uri/ /index.html; }
  location ~* \.(?:js|css|woff2?|png|jpg|jpeg|gif|svg|ico|webp|avif)$ { expires 30d; add_header Cache-Control "public, immutable"; }
  server_tokens off;
}
"""


def _static_stage(src: str) -> str:
    return ("FROM nginxinc/nginx-unprivileged:1.27-alpine\n"
            "COPY <<'NGINX' /etc/nginx/conf.d/default.conf\n" + NGINX_SPA + "NGINX\n"
            f"COPY --from=build {src} /usr/share/nginx/html\n"
            "EXPOSE 8080\n")


def detect(f: Files) -> Stack:
    files = f.listing()
    if f.exists("Dockerfile"):
        df = f.read("Dockerfile")
        notes = ["Using the repository's own Dockerfile."]
        if not re.search(r"(?im)^\s*USER\s+(?!root\b|0\b)", df):
            notes.append("Its Dockerfile runs as root. Adding a USER line makes the app safer.")
        return Stack("dockerfile", "Your Dockerfile", "docker", _expose(df), None, "Dockerfile", notes=notes)

    # PHP, Ruby, Rust, Java and .NET projects often carry a package.json for their front-end assets, so they come first
    from . import builders
    more = builders.detect_more(f, files, Stack)
    if more is not None:
        return more

    if f.exists("package.json"):
        try:
            pkg = json.loads(f.read("package.json") or "{}")
        except ValueError:
            pkg = {}
        deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
        scripts = pkg.get("scripts") or {}
        pm, install, run = _pkg_manager(f)
        nv = _node_version(f, pkg)
        base = f"FROM node:{nv}-alpine AS build\nWORKDIR /app\nCOPY . .\nRUN {install}\n"
        if "next" in deps:
            out = "standalone" in (f.read("next.config.js") + f.read("next.config.mjs") + f.read("next.config.ts"))
            df = HARDEN + base + "ENV NEXT_TELEMETRY_DISABLED=1\n" + f"RUN {run} build\n"
            if out:
                df += (f"\nFROM node:{nv}-alpine\nWORKDIR /app\nENV NODE_ENV=production PORT=3000 HOSTNAME=0.0.0.0\n"
                       "COPY --from=build --chown=node:node /app/.next/standalone ./\n"
                       "COPY --from=build --chown=node:node /app/.next/static ./.next/static\n"
                       "COPY --from=build --chown=node:node /app/public ./public\n"
                       'USER node\nEXPOSE 3000\nCMD ["node", "server.js"]\n')
                notes = ["Next.js standalone output: a small, fast image."]
            else:
                df += ('ENV NODE_ENV=production PORT=3000 HOSTNAME=0.0.0.0\nRUN chown -R node:node /app\nUSER node\n'
                       f'EXPOSE 3000\nCMD ["sh", "-c", "{run} start"]\n')
                notes = ["Tip: set output: 'standalone' in next.config for an image about 5 times smaller."]
            return Stack("nextjs", f"Next.js ({pm})", "node", 3000, df, start=f"{run} start", notes=notes)
        is_static = (("vite" in deps or "react-scripts" in deps or "@angular/cli" in deps or "astro" in deps
                      or "@vue/cli-service" in deps) and "start" not in scripts and "build" in scripts) or \
                    ("vite" in deps and "build" in scripts and not any(k in deps for k in ("express", "fastify", "koa", "hono", "@nestjs/core")))
        if is_static:
            outdir = "build" if "react-scripts" in deps else "dist"
            if "@angular/cli" in deps:
                outdir = f"dist/{pkg.get('name', 'app')}/browser"
            df = HARDEN + base + f"RUN {run} build\n\n" + _static_stage(f"/app/{outdir}")
            return Stack("static-spa", f"Static site built with {'Vite' if 'vite' in deps else 'Node'} ({pm})", "node", 8080, df,
                         notes=[f"Built once, served by nginx from /{outdir} with single-page-app routing."])
        start = "start" in scripts
        entry = pkg.get("main") or next((c for c in ("server.js", "index.js", "app.js", "src/index.js", "dist/index.js") if f.exists(c)), "")
        if not start and not entry:
            return Stack("unknown-node", "Node project with no start command", "node", None, None, found=False,
                         notes=["Add a \"start\" script to package.json, or ask the AI to write a Dockerfile."])
        build = f"RUN {run} build\n" if "build" in scripts else ""
        prune = "RUN npm prune --omit=dev || true\n" if pm == "npm" else ""
        cmd = f'CMD ["sh", "-c", "{run} start"]' if start else f'CMD ["node", "{entry}"]'
        port = 3000
        src_text = f.read(entry) if entry else ""
        m = re.search(r"\.listen\(\s*(?:process\.env\.PORT\s*\|\|\s*)?(\d{4,5})", src_text)
        if m:
            port = int(m.group(1))
        df = (HARDEN + base + build + prune + f"ENV NODE_ENV=production PORT={port}\nRUN chown -R node:node /app\nUSER node\n"
              f"EXPOSE {port}\n{cmd}\n")
        return Stack("node-server", f"Node.js server ({pm})", "node", port, df, start=cmd,
                     notes=["The app should listen on the PORT environment variable."])

    py = f.exists("requirements.txt") or f.exists("pyproject.toml") or f.exists("Pipfile")
    if py:
        pv = _python_version(f)
        reqs = (f.read("requirements.txt") + f.read("pyproject.toml") + f.read("Pipfile")).lower()
        if f.exists("requirements.txt"):
            install = "pip install --no-cache-dir -r requirements.txt"
        elif f.exists("pyproject.toml"):
            install = "pip install --no-cache-dir ."
        else:
            install = "pip install --no-cache-dir pipenv && pipenv install --system --deploy"
        proc = _procfile(f)
        port = 8000
        label, key = "Python app", "python"
        extra = ""
        if proc:
            cmd = proc.replace("$PORT", "${PORT}")
            label, key = "Python (Procfile)", "python-procfile"
        elif f.exists("manage.py") or "django" in reqs:
            wsgi = next((p[:-len("/wsgi.py")].replace("/", ".") for p in files if p.endswith("/wsgi.py")), "config")
            cmd = f"gunicorn {wsgi}.wsgi:application --bind 0.0.0.0:${{PORT}} --workers 3"
            extra = "RUN python manage.py collectstatic --noinput || true\n"
            if "gunicorn" not in reqs:
                install += " && pip install --no-cache-dir gunicorn"
            label, key = "Django", "python-django"
        elif "fastapi" in reqs or "starlette" in reqs:
            mod = _find_py_app(f, files, "FastAPI(") or "main:app"
            cmd = f"uvicorn {mod} --host 0.0.0.0 --port ${{PORT}} --proxy-headers --forwarded-allow-ips='*'"
            if "uvicorn" not in reqs:
                install += " && pip install --no-cache-dir 'uvicorn[standard]'"
            label, key = "FastAPI", "python-fastapi"
        elif "flask" in reqs:
            mod = _find_py_app(f, files, "Flask(") or "app:app"
            cmd = f"gunicorn {mod} --bind 0.0.0.0:${{PORT}} --workers 3"
            if "gunicorn" not in reqs:
                install += " && pip install --no-cache-dir gunicorn"
            label, key = "Flask", "python-flask"
        elif "streamlit" in reqs:
            main = next((p for p in ("app.py", "main.py", "streamlit_app.py") if f.exists(p)), "app.py")
            cmd = f"streamlit run {main} --server.port ${{PORT}} --server.address 0.0.0.0"
            port, label, key = 8501, "Streamlit", "python-streamlit"
        else:
            main = next((p for p in ("main.py", "app.py", "bot.py", "worker.py") if f.exists(p)), "")
            if not main:
                return Stack("unknown-python", "Python project with no clear start file", "python", None, None,
                             found=False, notes=["Add a Procfile with a web: line, or ask the AI to write a Dockerfile."])
            cmd = f"python {main}"
            port = None
            label, key = "Python script or worker", "python-worker"
        sysdeps = ""
        if any(k in reqs for k in ("psycopg2", "mysqlclient", "lxml", "pillow")) and "psycopg2-binary" not in reqs:
            sysdeps = "RUN apt-get update && apt-get install -y --no-install-recommends build-essential libpq-dev && rm -rf /var/lib/apt/lists/*\n"
        df = (HARDEN + f"FROM python:{pv}-slim\nENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1"
              + (f" PORT={port}" if port else "") + "\nWORKDIR /app\n" + sysdeps
              + "COPY requirements*.txt pyproject.toml* Pipfile* ./\n"
              + (f"RUN {install}\n" if f.exists("requirements.txt") else "")
              + "COPY . .\n" + ("" if f.exists("requirements.txt") else f"RUN {install}\n") + extra
              + "RUN useradd --create-home --uid 10001 app && chown -R app /app\nUSER app\n"
              + (f"EXPOSE {port}\n" if port else "") + f'CMD ["sh", "-c", "{cmd}"]\n')
        notes = [] if port else ["No web server found, so this runs as a background worker with no domain."]
        return Stack(key, f"{label} (Python {pv})", "python", port, df, start=cmd, notes=notes)

    if f.exists("go.mod"):
        mod = re.search(r"(?m)^go\s+(1\.\d+)", f.read("go.mod"))
        gv = mod.group(1) if mod else "1.23"
        main = "./cmd/server" if any(p.startswith("cmd/server/") for p in files) else "."
        df = (HARDEN + f"FROM golang:{gv}-alpine AS build\nWORKDIR /src\nCOPY go.* ./\nRUN go mod download\nCOPY . .\n"
              f"RUN CGO_ENABLED=0 go build -trimpath -ldflags='-s -w' -o /out/app {main}\n\n"
              "FROM gcr.io/distroless/static-debian12:nonroot\nCOPY --from=build /out/app /app\nENV PORT=8080\nEXPOSE 8080\n"
              'USER nonroot\nENTRYPOINT ["/app"]\n')
        return Stack("go", f"Go {gv}", "go", 8080, df, notes=["Tiny distroless image, no shell inside."])

    if f.exists("index.html"):
        df = HARDEN + "FROM alpine:3.20 AS build\nWORKDIR /app\nCOPY . .\nRUN rm -rf .git Dockerfile* .dockerignore\n\n" + _static_stage("/app")
        return Stack("static", "Static website", "html", 8080, df, notes=["Plain HTML served by nginx."])

    if f.exists("docker-compose.yml") or f.exists("compose.yaml") or f.exists("docker-compose.yaml"):
        return Stack("compose", "Docker Compose project", "docker", None, None, found=False,
                     notes=["Compose projects deploy as a stack: pick 'Docker Compose' as the build type."])

    return Stack("unknown", "Couldn't tell how to run this", "unknown", None, None, found=False,
                 notes=["Ask the AI to write a Dockerfile for it, or add one to the repository."])


def _find_py_app(f: Files, files: list[str], marker: str) -> str:
    cands = [p for p in ("main.py", "app.py", "app/main.py", "src/main.py", "api.py", "server.py", "wsgi.py", "src/app.py")
             if p in files] + [p for p in files if p.endswith(".py") and p.count("/") <= 2]
    for p in cands:
        src = f.read(p)
        m = re.search(r"(?m)^(\w+)\s*=\s*" + re.escape(marker), src)
        if m:
            return p[:-3].replace("/", ".") + ":" + m.group(1)
    return ""


# ---- variables the code reads ---------------------------------------------------------------------------------
_ENV_PATTERNS = [
    re.compile(r"process\.env\.([A-Z][A-Z0-9_]{1,80})"),
    re.compile(r"process\.env\[['\"]([A-Z][A-Z0-9_]{1,80})['\"]\]"),
    re.compile(r"import\.meta\.env\.([A-Z][A-Z0-9_]{1,80})"),
    re.compile(r"os\.environ\[['\"]([A-Z][A-Z0-9_]{1,80})['\"]\]"),
    re.compile(r"os\.environ\.get\(\s*['\"]([A-Z][A-Z0-9_]{1,80})['\"]"),
    re.compile(r"os\.getenv\(\s*['\"]([A-Z][A-Z0-9_]{1,80})['\"]"),
    re.compile(r"os\.Getenv\(\s*\"([A-Z][A-Z0-9_]{1,80})\""),
    re.compile(r"Deno\.env\.get\(\s*['\"]([A-Z][A-Z0-9_]{1,80})['\"]"),
]
_AUTO_ENV = {"PORT", "NODE_ENV", "HOSTNAME", "HOST", "PATH", "HOME", "PWD", "CI", "TZ", "LANG", "USER", "SHELL", "TERM",
             "VERCEL", "VERCEL_URL", "NEXT_RUNTIME", "NEXT_PHASE", "PYTHONPATH", "DEBUG", "LOG_LEVEL", "MODE", "DEV", "PROD",
             "SSR", "BASE_URL", "npm_package_version", "NEXT_TELEMETRY_DISABLED"}
_CODE_EXT = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".py", ".go", ".vue", ".svelte")


def scan_env(f: Files) -> dict:
    """Names of environment variables the code reads, and which ones .env.example says it needs."""
    used: dict[str, str] = {}
    files = [p for p in f.listing() if p.endswith(_CODE_EXT) and "/test" not in p and not p.startswith("test")][:300]
    for p in files:
        txt = f.read(p)[:100_000]
        for pat in _ENV_PATTERNS:
            for m in pat.finditer(txt):
                used.setdefault(m.group(1), p)
    example = []
    for ex in (".env.example", ".env.sample", ".env.template", "example.env"):
        for line in f.read(ex).splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Z][A-Z0-9_]{1,80})\s*=", line)
            if m:
                example.append(m.group(1))
    names = sorted((set(used) | set(example)) - _AUTO_ENV)
    return {"names": names[:60], "where": {k: used.get(k, ".env.example") for k in names[:60]}}
