"""The edge proxy: one Caddy container per server that owns ports 80/443, gets HTTPS certificates automatically and
routes each domain to the right app. Config is pushed over `docker exec` stdin, validated before it's swapped in,
and reloaded gracefully, so a bad config never takes sites down."""
from __future__ import annotations

import re

from .executor import Executor

NETWORK = "rdeploy"
CONTAINER = "rdeploy-proxy"

APPLY_SCRIPT = ("cat > /etc/caddy/Caddyfile.new && caddy fmt --overwrite /etc/caddy/Caddyfile.new >/dev/null 2>&1; "
                "caddy validate --config /etc/caddy/Caddyfile.new --adapter caddyfile >/tmp/validate.log 2>&1 "
                "|| { cat /tmp/validate.log; exit 3; }; mv /etc/caddy/Caddyfile.new /etc/caddy/Caddyfile && "
                "caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile")


def ensure_network(ex: Executor, docker: str = "docker") -> None:
    if not ex.run([docker, "network", "inspect", NETWORK]).ok:
        ex.run([docker, "network", "create", "--driver", "bridge", NETWORK], check=True)


def ensure(ex: Executor, image: str, http_port: int, https_port: int, docker: str = "docker") -> str:
    """Starts the proxy if it isn't running. Returns 'running', 'started' or raises."""
    ensure_network(ex, docker)
    st = ex.run([docker, "inspect", "-f", "{{.State.Status}}", CONTAINER])
    if st.ok and st.out.strip() == "running":
        return "running"
    if st.ok:
        ex.run([docker, "rm", "-f", CONTAINER])
    ex.run([docker, "run", "-d", "--name", CONTAINER, "--network", NETWORK, "--restart", "unless-stopped",
            "-p", f"{http_port}:80", "-p", f"{https_port}:443", "-p", f"{https_port}:443/udp",
            "-v", "rdeploy-caddy-data:/data", "-v", "rdeploy-caddy-config:/config", "-v", "rdeploy-caddy-etc:/etc/caddy",
            "--security-opt", "no-new-privileges", "--memory", "256m", "--pids-limit", "256",
            "--label", "rdeploy.managed=proxy", image], check=True, timeout=300)
    return "started"


_UP = re.compile(r"^[a-z0-9][a-z0-9.-]{0,80}:\d{1,5}$")


def render(sites: list[dict], email: str = "", dashboard: dict | None = None) -> str:
    """sites: [{host, https, upstream}] - every value was validated before it got here; checked again anyway."""
    from . import security
    lines = ["{"]
    if email and re.fullmatch(r"[^@\s{}]+@[^@\s{}]+\.[a-z]{2,}", email):
        lines.append(f"\temail {email}")
    lines += ["\tservers {", "\t\tprotocols h1 h2 h3", "\t}", "}", "",
              "(rdeploy_headers) {", "\theader {",
              "\t\t-Server", "\t\tX-Content-Type-Options nosniff", "\t\tReferrer-Policy strict-origin-when-cross-origin",
              "\t}", "}", ""]
    all_sites = list(sites)
    if dashboard:
        all_sites.append({**dashboard, "dashboard": True})
    seen = set()
    for s in all_sites:
        host = security.domain(s["host"])
        up = s["upstream"]
        if host in seen or not _UP.fullmatch(up):
            continue
        seen.add(host)
        addr = host if s.get("https", True) else f"http://{host}"
        lines.append(f"{addr} {{")
        lines.append("\timport rdeploy_headers")
        if s.get("https", True):
            lines.append('\theader Strict-Transport-Security "max-age=31536000; includeSubDomains"')
        lines.append("\tencode zstd gzip")
        if s.get("dashboard"):
            lines.append("\theader X-Frame-Options DENY")
        lines.append(f"\treverse_proxy {up} {{")
        lines.append("\t\tlb_try_duration 5s")
        lines.append("\t}")
        lines.append("}")
        lines.append("")
    if not seen:
        lines += [":80 {", '\trespond "Ship proxy is running." 200', "}", ""]
    return "\n".join(lines)


def apply(ex: Executor, caddyfile: str, docker: str = "docker") -> tuple[bool, str]:
    r = ex.run([docker, "exec", "-i", CONTAINER, "sh", "-c", APPLY_SCRIPT], input=caddyfile, timeout=60)
    return r.ok, r.out[-2000:]


def probe(ex: Executor, upstream: str, path: str = "/", docker: str = "docker") -> int | None:
    """HTTP status of upstream as seen from the proxy, or None if nothing answers."""
    if not _UP.fullmatch(upstream):
        return None
    url = f"http://{upstream}{path or '/'}"
    r = ex.run([docker, "exec", CONTAINER, "wget", "-S", "--spider", "-T", "4", "-t", "1", url], timeout=15)
    m = re.findall(r"HTTP/[\d.]+\s+(\d{3})", r.out)
    if m:
        return int(m[-1])
    if "Connection refused" in r.out or "can't connect" in r.out or "bad address" in r.out or "timed out" in r.out.lower():
        return None
    return None


def tcp_open(ex: Executor, host: str, port: int, docker: str = "docker") -> bool:
    """For databases and other non-HTTP services: is the port accepting connections?"""
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,80}", host):
        return False
    return ex.run([docker, "exec", CONTAINER, "nc", "-z", "-w", "3", host, str(int(port))], timeout=15).ok
