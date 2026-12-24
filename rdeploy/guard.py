"""Security center: checks the platform, servers and every app against safe defaults and says what to fix."""
from __future__ import annotations

import re

from .db import jload

SECRETISH = re.compile(r"(?i)(pass|secret|token|key|private|credential|auth)")


def report(db, eng, s, sess) -> dict:
    checks: list[dict] = []

    def add(level, title, detail="", fix="", target="", weight=5):
        checks.append({"level": level, "title": title, "detail": detail, "fix": fix, "target": target, "weight": weight})

    # people
    no2fa = [u["email"] for u in db.q("SELECT email FROM users WHERE role IN ('owner','admin') AND totp_on=0")]
    if no2fa:
        add("bad", "Two-step sign-in is off for admins", ", ".join(no2fa), "Turn it on under Account > Two-step sign-in.", "account", 15)
    else:
        add("ok", "Every admin uses two-step sign-in", weight=15)

    # dashboard exposure
    import os
    local_only = s.bind in ("127.0.0.1", "localhost", "::1") or os.environ.get("RDEPLOY_LOCAL_ONLY") == "1"
    if not local_only and not s.public_url.startswith("https://"):
        add("bad", "The dashboard is open without HTTPS", f"It listens on {s.bind}:{s.port}.",
            "Give it a domain in Settings (it gets HTTPS automatically), or bind it to 127.0.0.1 and use an SSH tunnel.", "settings", 15)
    else:
        add("ok", "The dashboard is only reachable privately or over HTTPS", weight=15)
    if s.public_url.startswith("https://") and not s.secure_cookies:
        add("warn", "Sign-in cookies aren't marked secure", fix="Set RDEPLOY_SECURE_COOKIES=1.", weight=5)

    if eng.s.allow_host_mounts:
        add("warn", "Apps may mount folders from the server", fix="Turn RDEPLOY_ALLOW_HOST_MOUNTS off unless you need it.", weight=5)

    # servers
    for srv in db.q("SELECT * FROM servers"):
        info = jload(srv["info"], {}) or {}
        if info.get("disk_total"):
            pct = 100 * info["disk_used"] / max(1, info["disk_total"])
            if pct > 85:
                add("bad" if pct > 93 else "warn", f"{srv['name']} disk is {pct:.0f}% full", fix="Remove old images (docker image prune -a) or grow the disk.", target=f"server:{srv['id']}", weight=8)
        if info.get("mem_total") and info["mem_used"] / max(1, info["mem_total"]) > 0.9:
            add("warn", f"{srv['name']} memory is almost full", fix="Lower app memory limits, add swap or a bigger server.", target=f"server:{srv['id']}", weight=5)
        if srv["kind"] == "ssh" and srv["user"] == "root":
            add("warn", f"{srv['name']} is managed as root over SSH", "Works, but a dedicated user in the docker group limits damage if the key leaks.",
                "Create a 'deploy' user, add it to the docker group, and use it here.", f"server:{srv['id']}", 3)

    # apps
    for a in db.q("SELECT * FROM apps"):
        src, res = jload(a["source"], {}), jload(a["resources"], {})
        tgt = f"app:{a['id']}"
        if not res.get("memory"):
            add("warn", f"{a['name']} has no memory limit", "One runaway app could take the whole server down.", "Set a memory limit in its Settings.", tgt, 3)
        if src.get("public_port"):
            add("bad", f"{a['name']} is open to the internet on port {src['public_port']}", "Databases should only be reachable inside the server.",
                "Turn off public access unless you really need it, and use a strong password.", tgt, 10)
        img = src.get("image", "")
        if img and (img.endswith(":latest") or ":" not in img.split("/")[-1]):
            add("warn", f"{a['name']} uses the 'latest' tag", "A redeploy can silently jump to a new major version.", "Pin a version tag, like :1.2.", tgt, 2)
        for e in db.q("SELECT key FROM env WHERE app_id=? AND secret=0", a["id"]):
            if SECRETISH.search(e["key"]):
                add("warn", f"{a['name']}: {e['key']} is shown in plain text", "It looks like a secret.", "Mark it as secret in Environment.", tgt, 2)
        for d in db.q("SELECT host FROM domains WHERE app_id=? AND https=0", a["id"]):
            if not d["host"].endswith("localhost"):
                add("warn", f"{d['host']} has no HTTPS", fix="Turn HTTPS on for this domain.", target=tgt, weight=4)
        dep = db.one("SELECT stack FROM deployments WHERE app_id=? AND status='live' ORDER BY id DESC LIMIT 1", a["id"])
        st = jload(dep["stack"], {}) if dep else {}
        if st and any("runs as root" in n for n in st.get("notes", [])):
            add("warn", f"{a['name']} runs as root inside its container", fix="Add a USER line to its Dockerfile.", target=tgt, weight=3)
        if a["kind"] == "service" and src.get("template") == "vaultwarden":
            env = {e["key"]: e["value"] for e in eng.env(a["id"], reveal=True)}
            if env.get("SIGNUPS_ALLOWED", "true") == "true":
                add("warn", f"{a['name']} lets anyone sign up", fix="Set SIGNUPS_ALLOWED=false once your accounts exist.", target=tgt, weight=4)

    total = sum(c["weight"] for c in checks) or 1
    lost = sum(c["weight"] * (1 if c["level"] == "bad" else 0.5 if c["level"] == "warn" else 0) for c in checks)
    score = max(0, round(100 * (1 - lost / total)))
    order = {"bad": 0, "warn": 1, "ok": 2}
    checks.sort(key=lambda c: (order[c["level"]], -c["weight"]))
    grade = "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 55 else "D"
    return {"score": score, "grade": grade, "checks": checks,
            "counts": {k: sum(1 for c in checks if c["level"] == k) for k in ("bad", "warn", "ok")}}
