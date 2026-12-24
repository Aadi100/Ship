"""Docker Compose projects: read a repo's compose file, check it is safe to run, and rewrite it for Ship.

The rewritten file keeps the project's own services, volumes and build steps, and changes only what the platform
must control: no ports opened straight to the internet (traffic goes through the proxy and its HTTPS), no
privileged or host-level settings, no host folders outside the repository, capped logs, a restart policy, and the
web service joined to the proxy network.
"""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field

import yaml

from . import security

FILES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml")
WEB_NAMES = ("web", "app", "frontend", "site", "server", "api", "nginx", "caddy", "ui", "dashboard")
SERVICE_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}")
BLOCKED_KEYS = {
    "privileged": "runs with full access to the server (privileged)",
    "devices": "uses the server's hardware devices",
    "pid": "shares the server's process list",
    "ipc": "shares the server's memory",
    "userns_mode": "turns off user isolation",
    "cgroup_parent": "picks its own resource group",
    "uts": "shares the server's host name",
}
SAFE_CAPS = {"CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID", "KILL", "SETGID", "SETUID", "SETPCAP", "NET_BIND_SERVICE",
             "SYS_CHROOT", "AUDIT_WRITE", "MKNOD", "SYS_NICE", "SYS_RESOURCE"}
SENSITIVE_MOUNTS = ("/var/run/docker.sock", "/run/docker.sock", "/", "/etc", "/root", "/home", "/proc", "/sys", "/dev",
                    "/var/run", "/run", "/var/lib/docker", "/boot")
MAX_SERVICES = 25


class ComposeError(ValueError):
    pass


@dataclass
class Plan:
    services: list[str]
    web: str | None
    port: int | None
    text: str
    notes: list[str] = field(default_factory=list)
    images: dict[str, str] = field(default_factory=dict)

    def dict(self) -> dict:
        return {"services": self.services, "web": self.web, "port": self.port, "notes": self.notes, "images": self.images}


def find_file(files, preferred: str = "") -> str | None:
    if preferred:
        p = security.subdir(preferred)
        if not p.endswith((".yml", ".yaml")):
            raise ComposeError("The compose file name must end in .yml or .yaml.")
        return p if files.exists(p) else None
    for n in FILES:
        if files.exists(n):
            return n
    return None


def _inside(path: str, what: str) -> str:
    """A path relative to the project folder that can't climb out of it."""
    p = str(path).strip()
    if not p or p.startswith(("/", "~")) or "\x00" in p:
        raise ComposeError(f"{what} must be a folder inside the repository, not {p or 'empty'}.")
    norm = posixpath.normpath(p)
    if norm == ".." or norm.startswith("../"):
        raise ComposeError(f"{what} points outside the repository ({p}).")
    return norm


def _port_of(spec) -> int | None:
    """The container side of a ports entry, like 8080, '3000:3000', '127.0.0.1:80:8080/tcp' or a long-form mapping."""
    if isinstance(spec, dict):
        t = spec.get("target")
        return int(t) if str(t).isdigit() else None
    s = str(spec).split("/")[0]
    last = s.rsplit(":", 1)[-1]
    if "-" in last:
        last = last.split("-")[0]
    return int(last) if last.isdigit() else None


def _expose_of(svc: dict) -> list[int]:
    out = []
    for e in svc.get("expose") or []:
        v = str(e).split("/")[0].split("-")[0]
        if v.isdigit():
            out.append(int(v))
    return out


def _mounts(svc_name: str, svc: dict, named: set, allow_host: bool, notes: list[str]) -> list:
    out = []
    for v in svc.get("volumes") or []:
        if isinstance(v, dict):
            typ, src = v.get("type", "volume"), v.get("source")
            if typ == "bind":
                if str(src).startswith("/"):
                    _host_ok(svc_name, str(src), allow_host)
                else:
                    v = dict(v, source="./" + _inside(src, f"The folder mounted into {svc_name}"))
            elif typ == "volume" and src and src not in named:
                named.add(src)
            elif typ not in ("volume", "tmpfs", "bind"):
                raise ComposeError(f"Service {svc_name} uses a {typ} mount, which isn't supported.")
            out.append(v)
            continue
        parts = str(v).split(":")
        src = parts[0]
        if len(parts) == 1:
            out.append(v)  # anonymous volume
            continue
        if src.startswith("/"):
            _host_ok(svc_name, src, allow_host)
        elif src.startswith((".", "~")) or "/" in src:
            parts[0] = "./" + _inside(src, f"The folder mounted into {svc_name}")
        else:
            named.add(src)
        out.append(":".join(parts))
    return out


def _host_ok(svc: str, src: str, allow: bool) -> None:
    norm = posixpath.normpath(src)
    if any(norm == s or norm.startswith(s.rstrip("/") + "/") for s in SENSITIVE_MOUNTS if s != "/") or norm == "/":
        raise ComposeError(f"Service {svc} mounts {src} from the server. That would give it control of the server, so it's blocked.")
    if not allow:
        raise ComposeError(f"Service {svc} mounts the server folder {src}. Use a named volume instead, or have the owner "
                           "allow host folders (RDEPLOY_ALLOW_HOST_MOUNTS=1).")


def plan(text: str, app: str, *, web: str = "", port: int | None = None, allow_host_mounts: bool = False,
         env_file: str = "rdeploy.env", network: str = "rdeploy") -> Plan:
    """Checks a compose file and returns the version Ship runs. Raises ComposeError with a plain reason."""
    if len(text) > 200_000:
        raise ComposeError("The compose file is too large.")
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark else ""
        raise ComposeError(f"The compose file isn't valid YAML{where}.") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("services"), dict) or not doc["services"]:
        raise ComposeError("The compose file has no services.")
    if "include" in doc:
        raise ComposeError("Compose 'include' isn't supported yet. Put all services in one file.")
    services = doc["services"]
    if len(services) > MAX_SERVICES:
        raise ComposeError(f"This file has {len(services)} services; the limit is {MAX_SERVICES}.")
    notes: list[str] = []
    named = set((doc.get("volumes") or {}).keys()) if isinstance(doc.get("volumes"), dict) else set()
    used_named: set = set()
    candidates: list[tuple[int, str, int]] = []
    images: dict[str, str] = {}

    for name, svc in list(services.items()):
        if not SERVICE_RE.fullmatch(str(name)):
            raise ComposeError(f"The service name {name!r} isn't allowed. Use letters, digits, dashes and dots.")
        if svc is None:
            svc = services[name] = {}
        if not isinstance(svc, dict):
            raise ComposeError(f"Service {name} isn't written as a mapping.")
        for k, why in BLOCKED_KEYS.items():
            if svc.get(k) not in (None, False, [], ""):
                raise ComposeError(f"Service {name} {why}. That's blocked for safety.")
        nm = svc.get("network_mode")
        if nm and nm not in ("bridge", "none") and not str(nm).startswith("service:"):
            raise ComposeError(f"Service {name} uses network_mode {nm}. Only the project's own network is allowed.")
        for c in svc.get("cap_add") or []:
            if str(c).upper().removeprefix("CAP_") not in SAFE_CAPS:
                raise ComposeError(f"Service {name} asks for the {c} capability, which could reach outside its container.")
        for so in svc.get("security_opt") or []:
            if "unconfined" in str(so) or "no-new-privileges:false" in str(so).replace(" ", ""):
                raise ComposeError(f"Service {name} turns off a security setting ({so}).")
        if "extends" in svc:
            ext = svc["extends"]
            if isinstance(ext, dict) and ext.get("file"):
                ext["file"] = _inside(ext["file"], f"The file {name} extends")
        if "build" in svc:
            b = svc["build"]
            if isinstance(b, str):
                b = svc["build"] = {"context": b}
            if not isinstance(b, dict):
                raise ComposeError(f"Service {name} has a build section Ship can't read.")
            ctx = str(b.get("context", "."))
            if re.match(r"^[a-z]+://|^git@", ctx):
                raise ComposeError(f"Service {name} builds from {ctx}. Builds must use folders inside this repository.")
            b["context"] = "./" + _inside(ctx, f"The build folder of {name}") if ctx not in (".", "./") else "."
            if b.get("dockerfile") and str(b["dockerfile"]).startswith("/"):
                raise ComposeError(f"Service {name} uses a Dockerfile outside the repository.")
            b.pop("network", None)
            lab = b.get("labels") or {}
            if isinstance(lab, list):
                lab = dict(x.split("=", 1) if "=" in x else (x, "") for x in lab)
            lab["rdeploy.app"] = app
            b["labels"] = lab
        elif svc.get("image"):
            try:
                images[name] = security.image(str(svc["image"]))
            except security.Invalid:
                if "$" not in str(svc["image"]):
                    raise ComposeError(f"Service {name} uses the image {svc['image']!r}, which isn't a valid image name.") from None
        else:
            raise ComposeError(f"Service {name} has neither an image nor a build section.")
        if svc.pop("container_name", None):
            notes.append(f"Removed container_name from {name}, so two copies of the project can't clash.")
        for ef in (svc.get("env_file") or []) if isinstance(svc.get("env_file"), list) else ([svc["env_file"]] if svc.get("env_file") else []):
            path = ef.get("path") if isinstance(ef, dict) else ef
            _inside(path, f"The env file of {name}")

        # ports: the container side is a hint for the web port; nothing is opened on the server
        published = [p for p in (_port_of(x) for x in (svc.get("ports") or [])) if p]
        if svc.get("ports"):
            notes.append(f"{name}: ports {', '.join(str(x) for x in svc['ports'])} aren't opened to the internet. "
                         "Add a domain to reach the web service through HTTPS.")
            svc.pop("ports", None)
        exposes = published + _expose_of(svc)
        if exposes:
            rank = WEB_NAMES.index(name) if name in WEB_NAMES else (len(WEB_NAMES) if published else len(WEB_NAMES) + 1)
            candidates.append((rank, name, exposes[0]))

        svc["volumes"] = _mounts(name, svc, used_named, allow_host_mounts, notes) if svc.get("volumes") else svc.get("volumes")
        if svc["volumes"] is None:
            svc.pop("volumes")
        svc.setdefault("restart", "unless-stopped")
        so = list(svc.get("security_opt") or [])
        if not any("no-new-privileges" in str(x) for x in so):
            so.append("no-new-privileges:true")
        svc["security_opt"] = so
        svc.setdefault("logging", {"driver": "json-file", "options": {"max-size": "20m", "max-file": "3"}})
        lab = svc.get("labels") or {}
        if isinstance(lab, list):
            lab = dict(x.split("=", 1) if "=" in x else (x, "") for x in lab)
        lab.update({"rdeploy.app": app, "rdeploy.managed": "compose", "rdeploy.service": str(name)})
        svc["labels"] = lab
        efs = svc.get("env_file") or []
        efs = efs if isinstance(efs, list) else [efs]
        if env_file not in efs:
            efs = efs + [{"path": env_file, "required": False}]
        svc["env_file"] = efs

    # named volumes used by services must be declared; compose fails otherwise, so declare them
    vols = doc.get("volumes") if isinstance(doc.get("volumes"), dict) else {}
    for v in used_named:
        vols.setdefault(v, None)
    for vname, vdef in list(vols.items()):
        if isinstance(vdef, dict) and vdef.get("driver_opts"):
            dev = str((vdef.get("driver_opts") or {}).get("device", ""))
            if dev.startswith("/"):
                _host_ok("the volume " + str(vname), dev, allow_host_mounts)
    if vols:
        doc["volumes"] = vols

    # pick the web service
    chosen = None
    if web:
        if web not in services:
            raise ComposeError(f"There is no service called {web} in the compose file.")
        chosen = web
    elif candidates:
        chosen = sorted(candidates)[0][1]
    web_port = port
    if chosen and not web_port:
        for _, n, p in sorted(candidates):
            if n == chosen:
                web_port = p
                break
    if chosen:
        svc = services[chosen]
        if svc.get("network_mode"):
            raise ComposeError(f"The web service {chosen} uses network_mode, so the proxy can't reach it.")
        nets = svc.get("networks")
        if nets is None:
            nets = {"default": None}
        elif isinstance(nets, list):
            nets = {n: None for n in nets}
        nets[network] = None
        svc["networks"] = nets
        top = doc.get("networks") if isinstance(doc.get("networks"), dict) else {}
        top[network] = {"name": network, "external": True}
        doc["networks"] = top
        if not web_port:
            notes.append(f"Couldn't tell which port {chosen} listens on. Set the port in the app's Settings.")
    else:
        notes.append("No service shows a web port, so the project runs without a domain. Set the web service in Settings to give it one.")
    for n, d in (doc.get("networks") or {}).items():
        if isinstance(d, dict) and d.get("driver") in ("host", "macvlan", "ipvlan"):
            raise ComposeError(f"The network {n} uses the {d['driver']} driver, which reaches outside the project.")

    out = yaml.safe_dump(doc, sort_keys=False, default_flow_style=False, allow_unicode=True)
    return Plan(list(services.keys()), chosen, web_port, out, notes, images)


def container(app: str, service: str) -> str:
    """The container compose names for a service of the project rdc-<app>."""
    return f"rdc-{app}-{service}-1"


def project(app: str) -> str:
    return f"rdc-{app}"
