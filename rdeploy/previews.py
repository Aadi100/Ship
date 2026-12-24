"""Preview deployments: every pull request gets its own live copy on its own address, updated on each push to the
PR and removed when the PR is merged or closed.

Safety: pull requests from forks are skipped, because a fork's code would otherwise run with this app's secrets.
Previews get a copy of the app's variables only when the owner turns that on.
"""
from __future__ import annotations

import json
import re
import time

from . import security
from .db import jload


def preview_name(base: str, number: int) -> str:
    suffix = f"-pr{int(number)}"
    return (base[: 40 - len(suffix)].rstrip("-") + suffix)


def settings_of(app: dict) -> dict:
    return {"enabled": False, "copy_env": False, **(jload(app["build"], {}).get("previews") or {})}


def handle(db, eng, box, app: dict, payload: dict, default_domain) -> dict:
    cfg = settings_of(app)
    if not cfg["enabled"]:
        return {"ok": True, "ignored": "preview deployments are off for this app"}
    pr = payload.get("pull_request") or {}
    action = str(payload.get("action", ""))
    try:
        number = int(payload.get("number") or pr.get("number"))
    except (TypeError, ValueError):
        return {"ok": False, "ignored": "no pull request number"}
    head = pr.get("head") or {}
    base = pr.get("base") or {}
    head_repo = (head.get("repo") or {}).get("full_name")
    base_repo = (base.get("repo") or {}).get("full_name")
    if head_repo and base_repo and head_repo != base_repo:
        db.audit(None, "preview.skipped_fork", app["name"], f"PR #{number} from {str(head_repo)[:80]}")
        return {"ok": True, "ignored": "pull request from a fork (skipped so your secrets stay safe)"}
    name = preview_name(app["name"], number)
    existing = db.one("SELECT * FROM apps WHERE name=?", name)
    if action == "closed":
        if existing and jload(existing["build"], {}).get("preview_of") == app["id"]:
            eng.delete_app(existing)
            db.audit(None, "preview.removed", name, f"PR #{number}")
            return {"ok": True, "removed": name}
        return {"ok": True, "ignored": "no preview to remove"}
    if action not in ("opened", "reopened", "synchronize", "ready_for_review"):
        return {"ok": True, "ignored": f"pull request {action}"}
    branch = security.branch(str(head.get("ref") or ""))
    sha = str(head.get("sha") or "")[:40]
    title = str(pr.get("title") or "")[:120]
    if existing:
        if jload(existing["build"], {}).get("preview_of") != app["id"]:
            return {"ok": False, "ignored": f"an app called {name} already exists"}
        src = jload(existing["source"], {})
        src["branch"] = branch
        db.x("UPDATE apps SET source=?, updated_at=? WHERE id=?", json.dumps(src), time.time(), existing["id"])
        aid = existing["id"]
    else:
        src = {**jload(app["source"], {}), "branch": branch}
        build = {k: v for k, v in jload(app["build"], {}).items() if k in ("dockerfile_override", "health_timeout", "target")}
        build.update(preview_of=app["id"], pr=number, pr_title=title)
        now = time.time()
        res = jload(app["resources"], {})
        res["memory"] = min(int(res.get("memory") or 512), 512)
        aid = db.x("INSERT INTO apps(project_id,server_id,name,kind,source,build,port,health_path,resources,webhook_secret,auto_deploy,git_token,created_at,updated_at) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,0,?,?,?)", app["project_id"], app["server_id"], name, "git", json.dumps(src),
                   json.dumps(build), app["port"], app["health_path"], json.dumps(res), box.enc(security.new_token(24)),
                   app["git_token"], now, now)
        if cfg["copy_env"]:
            eng.set_env(aid, eng.env(app["id"], reveal=True), replace=True)
        dom = default_domain(name, app["server_id"])
        if dom and not db.one("SELECT 1 FROM domains WHERE host=?", dom[0]):
            db.x("INSERT INTO domains(app_id,host,https,created_at) VALUES(?,?,?,?)", aid, dom[0], 1 if dom[1] else 0, now)
        db.audit(None, "preview.created", name, f"PR #{number}: {title}")
    dep = eng.queue(aid, f"PR #{number}", None, commit_sha=sha if re.fullmatch(r"[0-9a-f]{7,40}", sha) else "")
    d = db.one("SELECT host, https FROM domains WHERE app_id=?", aid)
    url = (("https://" if d["https"] else "http://") + d["host"]) if d else None
    return {"ok": True, "preview": name, "deploy_id": dep, "url": url}
