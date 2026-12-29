"""AI agent access over MCP (Model Context Protocol): Claude, Cursor or any MCP client can check apps, read logs,
deploy and roll back, using a scoped key instead of a person's password.

Safety, following what the best platforms do for agents:
- Keys are scoped: "read" can only look; "deploy" can also deploy, roll back and set variables. No key can delete
  anything, add servers, see secret values or change security settings.
- Every change needs confirm=true. Without it the tool answers with a dry run of what would happen.
- 30 calls a minute per key, every call written to the activity log under the key's name.
- Keys are shown once, stored only as a hash, can expire, and can be revoked at any time.
- Log text returned to the agent has secrets replaced with ••••••.
"""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict, deque

from . import security
from .db import jload

PROTOCOL = "2025-06-18"
SCOPES = {"read": "Look only: apps, statuses, logs, security report", "deploy": "Also deploy, roll back and set variables"}

TOOLS = [
    ("list_apps", "read", "List every app with its status, address and last deploy.", {}),
    ("app_status", "read", "Details of one app: status, domains, recent deploys.", {"app": "App name"}),
    ("deploy_logs", "read", "Build and start log of a deploy (last 300 lines).", {"deploy_id": "Deploy number"}),
    ("runtime_logs", "read", "Recent output of a running app (last 200 lines).", {"app": "App name"}),
    ("diagnose_deploy", "read", "Plain-English reason a deploy failed and a suggested fix.", {"deploy_id": "Deploy number"}),
    ("security_report", "read", "The security score and what to fix.", {}),
    ("deploy_app", "deploy", "Build and deploy the latest code of an app. Needs confirm=true.", {"app": "App name", "confirm": "true to run"}),
    ("rollback_app", "deploy", "Put an earlier deploy's image live again. Needs confirm=true.",
     {"app": "App name", "deploy_id": "The earlier deploy to restore", "confirm": "true to run"}),
    ("set_env", "deploy", "Add or change environment variables (values are stored encrypted). Needs confirm=true; redeploy to apply.",
     {"app": "App name", "variables": "Object of NAME: value", "confirm": "true to run"}),
]


def schema(params: dict) -> dict:
    props, req = {}, []
    for k, desc in params.items():
        t = "boolean" if k == "confirm" else "integer" if k == "deploy_id" else "object" if k == "variables" else "string"
        props[k] = {"type": t, "description": desc}
        if k != "confirm":
            req.append(k)
    return {"type": "object", "properties": props, "required": req, "additionalProperties": False}


class AgentAPI:
    def __init__(self, db, eng, brain, guard_report):
        self.db, self.eng, self.brain, self.guard_report = db, eng, brain, guard_report
        self.calls: dict[int, deque] = defaultdict(deque)
        db.script("""CREATE TABLE IF NOT EXISTS api_keys (id BIGSERIAL PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL,
            prefix TEXT NOT NULL, scope TEXT NOT NULL, created_by INTEGER, created_at DOUBLE PRECISION NOT NULL, last_used DOUBLE PRECISION, expires_at DOUBLE PRECISION, revoked INTEGER NOT NULL DEFAULT 0);""")

    # ---- keys --------------------------------------------------------------------------------------------------
    def create(self, name: str, scope: str, days: int, user_id: int) -> dict:
        if scope not in SCOPES:
            raise security.Invalid("Pick read or deploy.")
        name = re.sub(r"[^\w .-]", "", str(name or ""))[:60].strip() or "agent"
        tok = "rdk_" + security.new_token(30)
        exp = time.time() + int(days) * 86400 if days else None
        kid = self.db.x("INSERT INTO api_keys(name,token_hash,prefix,scope,created_by,created_at,expires_at) VALUES(?,?,?,?,?,?,?)",
                        name, security.token_hash(tok), tok[:10], scope, user_id, time.time(), exp)
        self.db.audit(user_id, "agent_key.create", name, scope)
        return {"id": kid, "token": tok, "name": name, "scope": scope}

    def list(self) -> list[dict]:
        return self.db.q("SELECT id, name, prefix, scope, created_at, last_used, expires_at, revoked FROM api_keys ORDER BY id DESC")

    def revoke(self, kid: int, user_id: int) -> None:
        self.db.x("UPDATE api_keys SET revoked=1 WHERE id=?", kid)
        self.db.audit(user_id, "agent_key.revoke", f"key:{kid}")

    def auth(self, header: str | None) -> dict | None:
        if not header or not header.lower().startswith("bearer "):
            return None
        k = self.db.one("SELECT * FROM api_keys WHERE token_hash=? AND revoked=0", security.token_hash(header[7:].strip()))
        if not k or (k["expires_at"] and k["expires_at"] < time.time()):
            return None
        return k

    # ---- MCP -------------------------------------------------------------------------------------------------
    def handle(self, key: dict, msg: dict, ip: str) -> dict | None:
        mid, method = msg.get("id"), msg.get("method", "")
        if method.startswith("notifications/"):
            return None
        if method == "initialize":
            return self._ok(mid, {"protocolVersion": PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                                  "serverInfo": {"name": "radixyn-deploy", "version": "0.2.0"},
                                  "instructions": "Ship. Changes need confirm=true; call without it first to see a dry run."})
        if method == "ping":
            return self._ok(mid, {})
        if method == "tools/list":
            tools = [{"name": n, "description": d + ("" if sc == "read" else " (changes things)"), "inputSchema": schema(p),
                      "annotations": {"readOnlyHint": sc == "read", "destructiveHint": False}}
                     for n, sc, d, p in TOOLS if sc == "read" or key["scope"] == "deploy"]
            return self._ok(mid, {"tools": tools})
        if method == "tools/call":
            p = msg.get("params") or {}
            name, args = p.get("name"), p.get("arguments") or {}
            tool = next((t for t in TOOLS if t[0] == name), None)
            if not tool:
                return self._err(mid, -32602, f"Unknown tool {name}")
            if tool[1] == "deploy" and key["scope"] != "deploy":
                return self._text(mid, "This key can only read. Ask the owner for a deploy key.", True)
            q = self.calls[key["id"]]
            now = time.time()
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= 30:
                return self._text(mid, "Too many calls. Wait a minute.", True)
            q.append(now)
            self.db.x("UPDATE api_keys SET last_used=? WHERE id=?", now, key["id"])
            try:
                out = getattr(self, "t_" + name)(args)
                self.db.audit(None, f"agent.{name}", f"key:{key['name']}", json.dumps({k: v for k, v in args.items() if k != "variables"})[:300], ip)
                return self._text(mid, out if isinstance(out, str) else json.dumps(out, indent=1, default=str), False)
            except (security.Invalid, LookupError, ValueError) as e:
                return self._text(mid, str(e), True)
            except Exception as e:  # noqa: BLE001
                return self._text(mid, f"Failed: {security.redact(str(e))[:300]}", True)
        return self._err(mid, -32601, f"Method {method} isn't supported")

    @staticmethod
    def _ok(mid, result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    @staticmethod
    def _err(mid, code, msg):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": msg}}

    def _text(self, mid, text, err):
        return self._ok(mid, {"content": [{"type": "text", "text": text}], "isError": err})

    # ---- tools -----------------------------------------------------------------------------------------------
    def _app(self, name) -> dict:
        a = self.db.one("SELECT * FROM apps WHERE name=?", str(name or "").strip().lower())
        if not a:
            raise LookupError(f"No app called {name}. Call list_apps to see the names.")
        return a

    def _summary(self, a):
        d = self.db.one("SELECT id, status, trigger, commit_msg, error, created_at FROM deployments WHERE app_id=? ORDER BY id DESC LIMIT 1", a["id"])
        doms = [("https://" if x["https"] else "http://") + x["host"] for x in self.db.q("SELECT host, https FROM domains WHERE app_id=?", a["id"])]
        return {"app": a["name"], "status": a["status"], "kind": a["kind"], "urls": doms,
                "last_deploy": {"id": d["id"], "status": d["status"], "trigger": d["trigger"], "commit": d["commit_msg"], "error": d["error"]} if d else None}

    def t_list_apps(self, args):
        return [self._summary(a) for a in self.db.q("SELECT * FROM apps ORDER BY name")]

    def t_app_status(self, args):
        a = self._app(args.get("app"))
        out = self._summary(a)
        out["recent_deploys"] = self.db.q("SELECT id, status, trigger, commit_msg, error, image IS NOT NULL AS can_restore FROM deployments "
                                          "WHERE app_id=? ORDER BY id DESC LIMIT 8", a["id"])
        return out

    def t_deploy_logs(self, args):
        lines = self.eng.logs(int(args.get("deploy_id")), 0, 100000)
        return "\n".join(l["line"] for l in lines[-300:]) or "No log for that deploy."

    def t_runtime_logs(self, args):
        return self.eng.runtime_logs(self._app(args.get("app")), 200) or "No output yet."

    def t_diagnose_deploy(self, args):
        d = self.db.one("SELECT * FROM deployments WHERE id=?", int(args.get("deploy_id")))
        if not d:
            raise LookupError("No such deploy.")
        a = self.db.one("SELECT * FROM apps WHERE id=?", d["app_id"])
        r = self.brain.diagnose(a, jload(d["stack"], {}) or {}, [l["line"] for l in self.eng.logs(d["id"], 0, 5000)], d["error"] or "")
        return r

    def t_security_report(self, args):
        r = self.guard_report()
        return {"score": r["score"], "grade": r["grade"], "to_fix": [c for c in r["checks"] if c["level"] != "ok"]}

    def t_deploy_app(self, args):
        a = self._app(args.get("app"))
        if args.get("confirm") is not True:
            return f"Dry run: this would build and deploy the latest {jload(a['source'], {}).get('branch') or 'image'} of {a['name']}. The current version stays live until the new one answers. Call again with confirm=true to do it."
        dep = self.eng.queue(a["id"], "agent")
        return {"deploy_id": dep, "note": "Started. Poll app_status or deploy_logs to follow it."}

    def t_rollback_app(self, args):
        a = self._app(args.get("app"))
        d = self.db.one("SELECT * FROM deployments WHERE id=? AND app_id=?", int(args.get("deploy_id")), a["id"])
        if not d or not d["image"] or d["status"] not in ("live", "replaced"):
            raise ValueError("Only an earlier deploy that went live can be restored.")
        if args.get("confirm") is not True:
            return f"Dry run: this would put deploy #{d['id']} ({d['commit_msg'] or d['trigger']}) of {a['name']} live again. Call with confirm=true to do it."
        return {"deploy_id": self.eng.queue(a["id"], "agent rollback", rollback_of=d["id"])}

    def t_set_env(self, args):
        a = self._app(args.get("app"))
        vars_ = args.get("variables")
        if not isinstance(vars_, dict) or not vars_ or len(vars_) > 30:
            raise ValueError("variables must be an object with 1 to 30 NAME: value pairs.")
        clean = {security.env_key(str(k)): security.env_value(str(v)) for k, v in vars_.items()}
        if args.get("confirm") is not True:
            return f"Dry run: this would set {', '.join(sorted(clean))} on {a['name']} (values stored encrypted). Call with confirm=true to do it."
        cur = self.eng.env(a["id"], reveal=True)
        cur = [e for e in cur if e["key"] not in clean] + [{"key": k, "value": v, "secret": True} for k, v in clean.items()]
        self.eng.set_env(a["id"], cur, replace=True)
        return f"Set {', '.join(sorted(clean))} on {a['name']}. Deploy it to use them."
