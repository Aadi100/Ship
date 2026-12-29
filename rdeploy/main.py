"""Ship web server: JSON API + the dashboard."""
from __future__ import annotations

import asyncio
import json
import os
import secrets as pysecrets
import time
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, agents, ai, backups, catalog, compose, config, notify, offsite, previews, security
from .db import DB, jload
from .engine import ACTIVE, STATEFUL, DeployFailed, Engine
from .executor import SSHExecutor, ssh_keygen

WEB = Path(__file__).resolve().parent.parent / "web"
ROLES = {"viewer": 0, "developer": 1, "admin": 2, "owner": 3}
COOKIE = "rd_session"
SESSION_DAYS = 7


def create_app(settings: config.Settings | None = None) -> FastAPI:
    s = settings or config.load()
    db = DB(s.database_url)
    box = security.Box(s.secret_key, s.data_dir)
    eng = Engine(db, box, s)
    eng.recover()
    local_id = eng.ensure_local_server()
    if not db.one("SELECT 1 FROM projects"):
        db.x("INSERT INTO projects(name,created_at) VALUES('default',?)", time.time())
    if not db.one("SELECT 1 FROM users"):
        tok_file = s.data_dir / "setup-token.txt"
        if not tok_file.exists():
            tok_file.write_text(pysecrets.token_urlsafe(18))
            os.chmod(tok_file, 0o600)
        print(f"\n  Ship first-run setup code: {tok_file.read_text().strip()}\n  (also saved in {tok_file})\n", flush=True)
    brain = ai.Brain(s, db)
    bk = backups.Backups(eng)
    notifier = notify.Notifier(db, box)
    eng.notifier = notifier
    app_state_notifier = notifier
    if not os.environ.get("RDEPLOY_NO_SCHEDULER"):
        bk.start()
        notify.Monitor(eng, notifier).start()

        def resync():
            # After a restart, push the current routes to every server's proxy so no site is left out.
            for srv in db.q("SELECT id FROM servers WHERE kind='local' OR host_key IS NOT NULL"):
                try:
                    if db.one("SELECT 1 FROM apps WHERE server_id=?", srv["id"]) or db.setting("dashboard_route"):
                        eng.sync_proxy(srv["id"])
                except Exception as e:  # noqa: BLE001
                    db.audit(None, "proxy.resync_failed", f"server:{srv['id']}", str(e)[:300])
        import threading
        threading.Thread(target=resync, daemon=True).start()

    app = FastAPI(title="Ship", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.engine, app.state.db, app.state.settings, app.state.box = eng, db, s, box

    # ---- security headers --------------------------------------------------------------------------------------
    @app.middleware("http")
    async def headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
                                                   "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.exception_handler(security.Invalid)
    async def invalid(_, e: security.Invalid):
        return JSONResponse({"error": str(e)}, 400)

    @app.exception_handler(DeployFailed)
    async def failed(_, e: DeployFailed):
        return JSONResponse({"error": str(e)}, 409)

    @app.exception_handler(ai.AIError)
    async def ai_failed(_, e: ai.AIError):
        return JSONResponse({"error": str(e)}, 502)

    # ---- auth --------------------------------------------------------------------------------------------------
    def ip_of(req: Request) -> str:
        return req.client.host if req.client else ""

    def session(req: Request) -> dict | None:
        tok = req.cookies.get(COOKIE)
        if not tok:
            return None
        row = db.one("SELECT s.*, u.email, u.name, u.role, u.totp_on FROM sessions s JOIN users u ON u.id=s.user_id "
                     "WHERE s.token_hash=? AND s.expires_at>?", security.token_hash(tok), time.time())
        return row

    def need(role: str = "viewer"):
        def dep(req: Request) -> dict:
            sess = session(req)
            if not sess or not sess["mfa_ok"]:
                raise HTTPException(401, "Sign in first.")
            if req.method not in ("GET", "HEAD") and req.headers.get("x-csrf-token") != sess["csrf"]:
                raise HTTPException(403, "This request didn't come from the dashboard. Reload the page.")
            if ROLES.get(sess["role"], 0) < ROLES[role]:
                raise HTTPException(403, f"You need the {role} role for this.")
            return sess
        return dep

    def start_session(resp: Response, req: Request, user: dict, mfa_ok: bool) -> str:
        tok, csrf = security.new_token(), security.new_token(16)
        db.x("INSERT INTO sessions(token_hash,user_id,csrf,created_at,expires_at,ip,ua,mfa_ok) VALUES(?,?,?,?,?,?,?,?)",
             security.token_hash(tok), user["id"], csrf, time.time(), time.time() + SESSION_DAYS * 86400, ip_of(req),
             (req.headers.get("user-agent") or "")[:200], 1 if mfa_ok else 0)
        resp.set_cookie(COOKIE, tok, max_age=SESSION_DAYS * 86400, httponly=True, samesite="strict", secure=s.secure_cookies, path="/")
        return csrf

    def throttle(key: str) -> None:
        cutoff = time.time() - 900
        db.x("DELETE FROM login_attempts WHERE ts<?", cutoff)
        n = db.one("SELECT COUNT(*) n FROM login_attempts WHERE key=?", key)["n"]
        if n >= 8:
            raise HTTPException(429, "Too many tries. Wait 15 minutes and try again.")

    def user_out(sess_or_user: dict) -> dict:
        return {"id": sess_or_user.get("user_id", sess_or_user.get("id")), "email": sess_or_user["email"],
                "name": sess_or_user["name"], "role": sess_or_user["role"], "totp_on": bool(sess_or_user["totp_on"])}

    @app.get("/api/state")
    def state(req: Request):
        sess = session(req)
        out = {"version": __version__, "setup_needed": not db.one("SELECT 1 FROM users"), "ai": brain.status()}
        if sess and sess["mfa_ok"]:
            out.update(user=user_out(sess), csrf=sess["csrf"])
        elif sess:
            out.update(need_2fa=True, csrf=sess["csrf"])
        return out

    @app.post("/api/setup")
    async def setup(req: Request, resp: Response):
        if db.one("SELECT 1 FROM users"):
            raise HTTPException(409, "Setup is already done. Sign in instead.")
        b = await req.json()
        tok_file = s.data_dir / "setup-token.txt"
        throttle("setup:" + ip_of(req))
        if not tok_file.exists() or not pysecrets.compare_digest(str(b.get("setup_code", "")).strip(), tok_file.read_text().strip()):
            db.x("INSERT INTO login_attempts(key,ts) VALUES(?,?)", "setup:" + ip_of(req), time.time())
            raise HTTPException(403, "That setup code is wrong. It's printed in the server log and saved in setup-token.txt.")
        email = str(b.get("email", "")).strip().lower()
        if not (3 < len(email) < 200 and "@" in email):
            raise security.Invalid("Enter a valid email.")
        prob = security.password_problem(str(b.get("password", "")), email)
        if prob:
            raise security.Invalid(prob)
        uid = db.x("INSERT INTO users(email,name,pw_hash,role,created_at) VALUES(?,?,?,?,?)", email,
                   str(b.get("name") or email.split("@")[0])[:80], security.hash_password(b["password"]), "owner", time.time())
        tok_file.unlink(missing_ok=True)
        db.audit(uid, "setup.owner", email, ip=ip_of(req))
        user = db.one("SELECT * FROM users WHERE id=?", uid)
        csrf = start_session(resp, req, user, True)
        return {"user": user_out(user), "csrf": csrf}

    @app.post("/api/login")
    async def login(req: Request, resp: Response):
        b = await req.json()
        email = str(b.get("email", "")).strip().lower()
        for k in ("ip:" + ip_of(req), "email:" + email):
            throttle(k)
        user = db.one("SELECT * FROM users WHERE email=?", email)
        if not user or not security.check_password(str(b.get("password", "")), user["pw_hash"]):
            if not user:
                security.check_password("x", "scrypt$AAAAAAAAAAAAAAAAAAAAAA==$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
            for k in ("ip:" + ip_of(req), "email:" + email):
                db.x("INSERT INTO login_attempts(key,ts) VALUES(?,?)", k, time.time())
            db.audit(user["id"] if user else None, "login.failed", email, ip=ip_of(req))
            raise HTTPException(401, "Wrong email or password.")
        csrf = start_session(resp, req, user, not user["totp_on"])
        if user["totp_on"]:
            return {"need_2fa": True, "csrf": csrf}
        db.x("UPDATE users SET last_login=? WHERE id=?", time.time(), user["id"])
        db.audit(user["id"], "login", email, ip=ip_of(req))
        return {"user": user_out(user), "csrf": csrf}

    @app.post("/api/login/2fa")
    async def login_2fa(req: Request):
        sess = session(req)
        if not sess or sess["mfa_ok"]:
            raise HTTPException(400, "Sign in first.")
        if req.headers.get("x-csrf-token") != sess["csrf"]:
            raise HTTPException(403, "Reload the page and try again.")
        throttle("2fa:" + str(sess["user_id"]))
        b = await req.json()
        user = db.one("SELECT * FROM users WHERE id=?", sess["user_id"])
        if not security.totp_check(box.dec(user["totp_secret"]), str(b.get("code", ""))):
            db.x("INSERT INTO login_attempts(key,ts) VALUES(?,?)", "2fa:" + str(user["id"]), time.time())
            raise HTTPException(401, "That code didn't match. Use the newest code from your app.")
        db.x("UPDATE sessions SET mfa_ok=1 WHERE token_hash=?", sess["token_hash"])
        db.audit(user["id"], "login", user["email"] + " (2-step)", ip=ip_of(req))
        return {"user": user_out(user), "csrf": sess["csrf"]}

    @app.post("/api/logout")
    def logout(req: Request, resp: Response, sess=Depends(need())):
        db.x("DELETE FROM sessions WHERE token_hash=?", sess["token_hash"])
        resp.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.post("/api/2fa/start")
    def tfa_start(sess=Depends(need())):
        secret = security.totp_new_secret()
        db.x("UPDATE users SET totp_secret=?, totp_on=0 WHERE id=?", box.enc(secret), sess["user_id"])
        uri = security.totp_uri(secret, sess["email"])
        qr = None
        try:
            import segno  # draws the QR code here, so the secret never goes to an outside service
            qr = segno.make(uri, error="m").svg_inline(scale=5, border=2, dark="#111111", light="#ffffff")
        except Exception:  # noqa: BLE001
            qr = None
        return {"secret": secret, "uri": uri, "qr_svg": qr}

    @app.post("/api/2fa/enable")
    async def tfa_enable(req: Request, sess=Depends(need())):
        b = await req.json()
        u = db.one("SELECT * FROM users WHERE id=?", sess["user_id"])
        if not u["totp_secret"] or not security.totp_check(box.dec(u["totp_secret"]), str(b.get("code", ""))):
            raise security.Invalid("That code didn't match. Check your phone's clock and try the newest code.")
        db.x("UPDATE users SET totp_on=1 WHERE id=?", u["id"])
        db.x("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", u["id"], sess["token_hash"])
        db.audit(u["id"], "2fa.on", u["email"], ip=ip_of(req))
        return {"ok": True}

    @app.post("/api/2fa/disable")
    async def tfa_disable(req: Request, sess=Depends(need())):
        b = await req.json()
        u = db.one("SELECT * FROM users WHERE id=?", sess["user_id"])
        if not security.check_password(str(b.get("password", "")), u["pw_hash"]):
            raise HTTPException(401, "Wrong password.")
        db.x("UPDATE users SET totp_on=0, totp_secret=NULL WHERE id=?", u["id"])
        db.audit(u["id"], "2fa.off", u["email"], ip=ip_of(req))
        return {"ok": True}

    # ---- users (team) -----------------------------------------------------------------------------------------
    @app.get("/api/users")
    def users(sess=Depends(need("admin"))):
        return [{**user_out(u), "last_login": u["last_login"]} for u in db.q("SELECT * FROM users ORDER BY id")]

    @app.post("/api/users")
    async def add_user(req: Request, sess=Depends(need("admin"))):
        b = await req.json()
        role = b.get("role", "developer")
        if role not in ROLES or (role == "owner" and sess["role"] != "owner"):
            raise security.Invalid("Pick viewer, developer or admin.")
        email = str(b.get("email", "")).strip().lower()
        if "@" not in email:
            raise security.Invalid("Enter a valid email.")
        pw = security.new_token(12)
        try:
            uid = db.x("INSERT INTO users(email,name,pw_hash,role,created_at) VALUES(?,?,?,?,?)", email,
                       str(b.get("name") or email.split("@")[0])[:80], security.hash_password(pw), role, time.time())
        except Exception:  # noqa: BLE001
            raise security.Invalid("Someone with that email already exists.") from None
        db.audit(sess["user_id"], "user.add", email, role, ip_of(req))
        return {"id": uid, "temporary_password": pw}

    @app.delete("/api/users/{uid}")
    def del_user(uid: int, req: Request, sess=Depends(need("admin"))):
        u = db.one("SELECT * FROM users WHERE id=?", uid)
        if not u or u["role"] == "owner" or uid == sess["user_id"]:
            raise security.Invalid("That person can't be removed.")
        db.x("DELETE FROM sessions WHERE user_id=?", uid)
        db.x("DELETE FROM users WHERE id=?", uid)
        db.audit(sess["user_id"], "user.remove", u["email"], ip=ip_of(req))
        return {"ok": True}

    @app.post("/api/password")
    async def change_pw(req: Request, sess=Depends(need())):
        b = await req.json()
        u = db.one("SELECT * FROM users WHERE id=?", sess["user_id"])
        if not security.check_password(str(b.get("current", "")), u["pw_hash"]):
            raise HTTPException(401, "Your current password is wrong.")
        prob = security.password_problem(str(b.get("new", "")), u["email"])
        if prob:
            raise security.Invalid(prob)
        db.x("UPDATE users SET pw_hash=? WHERE id=?", security.hash_password(b["new"]), u["id"])
        db.x("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", u["id"], sess["token_hash"])
        db.audit(u["id"], "password.change", u["email"], ip=ip_of(req))
        return {"ok": True}

    # ---- servers -----------------------------------------------------------------------------------------------
    def server_out(r: dict) -> dict:
        info = jload(r["info"], {})
        pub = ""
        if r["kind"] == "ssh" and r["key_enc"]:
            pub = db.setting(f"server_pub_{r['id']}", "")
        return {"id": r["id"], "name": r["name"], "kind": r["kind"], "host": r["host"], "port": r["port"], "user": r["user"],
                "status": r["status"], "info": info, "public_ip": r["public_ip"], "public_key": pub,
                "host_key_pinned": bool(r["host_key"]),
                "apps": db.one("SELECT COUNT(*) n FROM apps WHERE server_id=?", r["id"])["n"]}

    @app.get("/api/servers")
    def servers(sess=Depends(need())):
        return [server_out(r) for r in db.q("SELECT * FROM servers ORDER BY id")]

    @app.post("/api/servers")
    async def add_server(req: Request, sess=Depends(need("admin"))):
        b = await req.json()
        nm = security.name(b.get("name", ""), "Server name")
        host = security.ssh_host(b.get("host", ""))
        port = security.port(b.get("port") or 22)
        user = security.ssh_user(b.get("user") or "root")
        priv, pub = ssh_keygen()
        try:
            sid = db.x("INSERT INTO servers(name,kind,host,port,\"user\",key_enc,status,created_at) VALUES(?,?,?,?,?,?,?,?)",
                       nm, "ssh", host, port, user, box.enc(priv), "waiting-for-key", time.time())
        except Exception:  # noqa: BLE001
            raise security.Invalid("A server with that name already exists.") from None
        db.set_setting(f"server_pub_{sid}", pub)
        db.audit(sess["user_id"], "server.add", nm, host, ip_of(req))
        return server_out(db.one("SELECT * FROM servers WHERE id=?", sid))

    @app.post("/api/servers/{sid}/verify")
    def verify_server(sid: int, req: Request, sess=Depends(need("admin"))):
        srv = db.one("SELECT * FROM servers WHERE id=?", sid)
        if not srv:
            raise HTTPException(404, "No such server.")
        if srv["kind"] == "ssh" and not srv["host_key"]:
            tmp = SSHExecutor(srv["host"], srv["port"], srv["user"], box.dec(srv["key_enc"]), "")
            try:
                hk = tmp.host_key()
            except Exception as e:  # noqa: BLE001
                raise DeployFailed(str(e)) from None
            finally:
                tmp.close()
            if not hk:
                raise DeployFailed(f"Couldn't reach {srv['host']}:{srv['port']} over SSH. Check the address, port and firewall.")
            db.x("UPDATE servers SET host_key=? WHERE id=?", hk, sid)
            eng._ex.pop(sid, None)
        info = eng.server_health(sid)
        if not info.get("ok"):
            return {"ok": False, "info": info, "message": "Connected, but Docker isn't installed or this user can't use it."}
        db.audit(sess["user_id"], "server.verify", srv["name"], ip=ip_of(req))
        return {"ok": True, "info": info}

    @app.post("/api/servers/{sid}/install-docker")
    def install_docker(sid: int, req: Request, sess=Depends(need("owner"))):
        """Installs Docker from Docker's official apt repository on a connected Ubuntu or Debian server."""
        from .dockerinstall import INSTALL_DOCKER
        srv = db.one("SELECT * FROM servers WHERE id=?", sid)
        if not srv or srv["kind"] != "ssh" or not srv["host_key"]:
            raise security.Invalid("Connect the server first.")
        r = eng.executor(sid).run(["sh", "-c", INSTALL_DOCKER], timeout=900)
        db.audit(sess["user_id"], "server.install_docker", srv["name"], "ok" if r.ok else f"exit {r.rc}", ip_of(req))
        if not r.ok:
            raise DeployFailed("Docker couldn't be installed: " + (r.out.strip().splitlines() or ["no output"])[-1][:300])
        info = eng.server_health(sid)
        return {"ok": True, "message": (r.out.strip().splitlines() or ["Installed."])[-1], "info": info}

    @app.get("/api/servers/{sid}/health")
    def server_health(sid: int, sess=Depends(need())):
        return eng.server_health(sid)

    @app.delete("/api/servers/{sid}")
    def del_server(sid: int, req: Request, sess=Depends(need("owner"))):
        srv = db.one("SELECT * FROM servers WHERE id=?", sid)
        if not srv or srv["kind"] == "local":
            raise security.Invalid("This server can't be removed.")
        if db.one("SELECT 1 FROM apps WHERE server_id=?", sid):
            raise security.Invalid("Move or delete its apps first.")
        db.x("DELETE FROM servers WHERE id=?", sid)
        eng._ex.pop(sid, None)
        db.audit(sess["user_id"], "server.remove", srv["name"], ip=ip_of(req))
        return {"ok": True}

    # ---- apps --------------------------------------------------------------------------------------------------
    def app_row(aid: int) -> dict:
        a = db.one("SELECT * FROM apps WHERE id=?", aid)
        if not a:
            raise HTTPException(404, "No such app.")
        return a

    def dep_out(d: dict | None) -> dict | None:
        if not d:
            return None
        stack = jload(d.get("stack"), None)
        return {"id": d["id"], "status": d["status"], "trigger": d["trigger"], "commit": (d.get("commit_sha") or "")[:10],
                "commit_msg": d.get("commit_msg"), "image": d.get("image"), "error": d.get("error"),
                "stack": stack.get("label") if stack else None, "created_at": d["created_at"], "started_at": d.get("started_at"),
                "finished_at": d.get("finished_at"), "rollback_of": d.get("rollback_of"),
                "diagnosis": jload(d.get("diagnosis"), None)}

    def app_out(a: dict, full: bool = False) -> dict:
        src = jload(a["source"], {})
        out = {"id": a["id"], "name": a["name"], "kind": a["kind"], "status": a["status"], "port": a["port"],
               "server_id": a["server_id"], "source": {k: v for k, v in src.items() if k != "token"},
               "domains": [{"id": d["id"], "host": d["host"], "https": bool(d["https"])}
                           for d in db.q("SELECT * FROM domains WHERE app_id=? ORDER BY id", a["id"])],
               "updated_at": a["updated_at"], "created_at": a["created_at"],
               "last_deploy": dep_out(db.one("SELECT * FROM deployments WHERE app_id=? ORDER BY id DESC LIMIT 1", a["id"])),
               "template": src.get("template"), "preview_of": jload(a["build"], {}).get("preview_of"),
               "pr": jload(a["build"], {}).get("pr"), "pr_title": jload(a["build"], {}).get("pr_title")}
        if full:
            build = jload(a["build"], {})
            out.update(health_path=a["health_path"] or "", resources=jload(a["resources"], {}), volumes=jload(a["volumes"], []),
                       build={k: v for k, v in build.items()}, auto_deploy=bool(a["auto_deploy"]),
                       has_git_token=bool(a["git_token"]), webhook_url=f"{s.public_url or ''}/api/hooks/github/{a['id']}",
                       env=eng.env(a["id"]), current_deploy=a["current_deploy"])
        return out

    @app.get("/api/apps")
    def apps(sess=Depends(need())):
        return [app_out(a) for a in db.q("SELECT * FROM apps ORDER BY updated_at DESC")]

    @app.get("/api/apps/{aid}")
    def get_app(aid: int, sess=Depends(need())):
        return app_out(app_row(aid), full=True)

    def _build_fields(b: dict, build: dict) -> dict:
        """Build type for Git apps: detect (default) or a Docker Compose project."""
        if "build_mode" in b:
            m = b.get("build_mode") or "auto"
            if m not in ("auto", "compose", "detect"):
                raise security.Invalid("Build type must be automatic, detect, or Docker Compose.")
            if m == "auto":
                build.pop("mode", None)
            else:
                build["mode"] = m
        if "compose_file" in b:
            cf = str(b.get("compose_file") or "").strip()
            if cf:
                cf = security.subdir(cf)
                if not cf.endswith((".yml", ".yaml")):
                    raise security.Invalid("The compose file name must end in .yml or .yaml.")
                build["compose_file"] = cf
            else:
                build.pop("compose_file", None)
        if "web_service" in b:
            ws = str(b.get("web_service") or "").strip()
            if ws and not compose.SERVICE_RE.fullmatch(ws):
                raise security.Invalid("That isn't a valid service name.")
            if ws:
                build["web_service"] = ws
            else:
                build.pop("web_service", None)
        return build

    def _create(b: dict, sess: dict, ip: str) -> dict:
        kind = b.get("kind", "git")
        if kind not in ("git", "image"):
            raise security.Invalid("Pick a Git repository or a Docker image.")
        nm = security.name(b.get("name", ""), "App name")
        if db.one("SELECT 1 FROM apps WHERE name=?", nm):
            raise security.Invalid(f"An app called {nm} already exists.")
        sid = int(b.get("server_id") or local_id)
        if not db.one("SELECT 1 FROM servers WHERE id=?", sid):
            raise security.Invalid("Pick a server.")
        if kind == "git":
            src = {"repo": security.repo_url(b.get("repo", ""), s.allow_local_repos), "branch": security.branch(b.get("branch") or "main"),
                   "subdir": security.subdir(b.get("subdir", ""))}
        else:
            src = {"image": security.image(b.get("image", ""))}
        port = security.port(b["port"]) if b.get("port") else None
        res = {"memory": security.memory(b.get("memory", 1024)), "cpus": security.cpus(b.get("cpus", 0))}
        now = time.time()
        aid = db.x("INSERT INTO apps(project_id,server_id,name,kind,source,port,health_path,resources,webhook_secret,created_at,updated_at) "
                   "VALUES(1,?,?,?,?,?,?,?,?,?,?)", sid, nm, kind, json.dumps(src), port, security.health_path(b.get("health_path", "")),
                   json.dumps(res), box.enc(security.new_token(24)), now, now)
        if b.get("git_token"):
            db.x("UPDATE apps SET git_token=? WHERE id=?", box.enc(str(b["git_token"]).strip()), aid)
        if kind == "git":
            bf = _build_fields(b, {})
            if bf:
                db.x("UPDATE apps SET build=? WHERE id=?", json.dumps(bf), aid)
        if b.get("env"):
            eng.set_env(aid, b["env"], replace=True)
        for h in b.get("domains") or []:
            _add_domain(aid, h if isinstance(h, str) else h.get("host"), True if isinstance(h, str) else h.get("https", True))
        if b.get("auto_domain", True) and not b.get("domains"):
            dom = default_domain(nm, sid)
            if dom:
                _add_domain(aid, dom[0], dom[1])
        db.audit(sess["user_id"], "app.create", nm, kind, ip)
        return db.one("SELECT * FROM apps WHERE id=?", aid)

    def default_domain(nm: str, sid: int) -> tuple[str, bool] | None:
        base = db.setting("base_domain", "")
        if base:
            return f"{nm}.{base}", True
        srv = db.one("SELECT * FROM servers WHERE id=?", sid)
        ip = (srv or {}).get("public_ip") or (srv["host"] if srv and srv["kind"] == "ssh" else "")
        if ip and all(p.isdigit() for p in ip.split(".")) and ip.count(".") == 3:
            return f"{nm}.{ip.replace('.', '-')}.sslip.io", True
        return None

    def _add_domain(aid: int, host: str, https: bool = True) -> None:
        h = security.domain(host)
        if db.one("SELECT 1 FROM domains WHERE host=?", h):
            raise security.Invalid(f"{h} is already used by another app.")
        if h.endswith("localhost"):
            https = False
        db.x("INSERT INTO domains(app_id,host,https,created_at) VALUES(?,?,?,?)", aid, h, 1 if https else 0, time.time())

    @app.post("/api/apps")
    async def create(req: Request, sess=Depends(need("developer"))):
        b = await req.json()
        a = _create(b, sess, ip_of(req))
        dep = eng.queue(a["id"], "first deploy", sess["user_id"]) if b.get("deploy", True) else None
        return {**app_out(a, True), "deploy_id": dep}

    @app.patch("/api/apps/{aid}")
    async def update_app(aid: int, req: Request, sess=Depends(need("developer"))):
        a = app_row(aid)
        b = await req.json()
        src, build, res = jload(a["source"], {}), jload(a["build"], {}), jload(a["resources"], {})
        if "branch" in b and a["kind"] == "git":
            src["branch"] = security.branch(b["branch"])
        if "repo" in b and a["kind"] == "git":
            src["repo"] = security.repo_url(b["repo"], s.allow_local_repos)
        if "subdir" in b and a["kind"] == "git":
            src["subdir"] = security.subdir(b["subdir"])
        if "image" in b and a["kind"] != "git":
            src["image"] = security.image(b["image"])
        if "port" in b:
            db.x("UPDATE apps SET port=? WHERE id=?", security.port(b["port"]) if b["port"] else None, aid)
        if "health_path" in b:
            db.x("UPDATE apps SET health_path=? WHERE id=?", security.health_path(b["health_path"]), aid)
        if "memory" in b:
            res["memory"] = security.memory(b["memory"])
        if "cpus" in b:
            res["cpus"] = security.cpus(b["cpus"])
        if "auto_deploy" in b:
            db.x("UPDATE apps SET auto_deploy=? WHERE id=?", 1 if b["auto_deploy"] else 0, aid)
        if "git_token" in b:
            db.x("UPDATE apps SET git_token=? WHERE id=?", box.enc(b["git_token"].strip()) if b["git_token"] else None, aid)
        if "dockerfile_override" in b:
            df = str(b["dockerfile_override"] or "")
            if len(df) > 50000:
                raise security.Invalid("That Dockerfile is too long.")
            if df:
                build["dockerfile_override"] = df
            else:
                build.pop("dockerfile_override", None)
        if a["kind"] == "git":
            build = _build_fields(b, build)
        if "previews" in b:
            pv = b["previews"] or {}
            build["previews"] = {"enabled": bool(pv.get("enabled")), "copy_env": bool(pv.get("copy_env"))}
        if "health_timeout" in b:
            build["health_timeout"] = max(10, min(900, int(b["health_timeout"])))
        if "volumes" in b:
            vols = []
            for v in b["volumes"][:10]:
                vols.append({"name": security.name(v.get("name", ""), "Volume name"), "path": security.mount_path(v.get("path", ""))})
            db.x("UPDATE apps SET volumes=? WHERE id=?", json.dumps(vols), aid)
        db.x("UPDATE apps SET source=?, build=?, resources=?, updated_at=? WHERE id=?", json.dumps(src), json.dumps(build),
             json.dumps(res), time.time(), aid)
        db.audit(sess["user_id"], "app.update", a["name"], ",".join(sorted(b.keys())), ip_of(req))
        return app_out(app_row(aid), True)

    @app.delete("/api/apps/{aid}")
    def delete(aid: int, req: Request, sess=Depends(need("admin"))):
        a = app_row(aid)
        eng.delete_app(a)
        db.audit(sess["user_id"], "app.delete", a["name"], ip=ip_of(req))
        return {"ok": True}

    @app.post("/api/apps/{aid}/deploy")
    def deploy(aid: int, req: Request, sess=Depends(need("developer"))):
        a = app_row(aid)
        dep = eng.queue(aid, "manual", sess["user_id"])
        db.audit(sess["user_id"], "deploy.start", a["name"], f"#{dep}", ip_of(req))
        return {"deploy_id": dep}

    @app.post("/api/apps/{aid}/move")
    async def move_app(aid: int, req: Request, sess=Depends(need("admin"))):
        a = app_row(aid)
        b = await req.json()
        try:
            sid = int(b.get("server_id"))
        except (TypeError, ValueError):
            raise security.Invalid("Pick a server.") from None
        dep = eng.move(a, sid, sess["user_id"])
        db.audit(sess["user_id"], "app.move", a["name"], f"to server {sid}", ip_of(req))
        return {"deploy_id": dep}

    @app.post("/api/apps/{aid}/rollback/{dep_id}")
    def rollback(aid: int, dep_id: int, req: Request, sess=Depends(need("developer"))):
        a = app_row(aid)
        d = db.one("SELECT * FROM deployments WHERE id=? AND app_id=?", dep_id, aid)
        if not d or not d["image"] or d["status"] not in ("live", "replaced"):
            raise security.Invalid("Only a deploy that went live can be restored.")
        dep = eng.queue(aid, "rollback", sess["user_id"], rollback_of=dep_id)
        db.audit(sess["user_id"], "deploy.rollback", a["name"], f"to #{dep_id}", ip_of(req))
        return {"deploy_id": dep}

    @app.post("/api/apps/{aid}/do/{action}")
    def act(aid: int, action: str, req: Request, sess=Depends(need("developer"))):
        if action not in ("restart", "stop", "start"):
            raise HTTPException(404, "Unknown action.")
        a = app_row(aid)
        st = eng.action(a, action)
        db.audit(sess["user_id"], f"app.{action}", a["name"], ip=ip_of(req))
        return {"status": st}

    @app.put("/api/apps/{aid}/env")
    async def put_env(aid: int, req: Request, sess=Depends(need("developer"))):
        a = app_row(aid)
        b = await req.json()
        eng.set_env(aid, b.get("env", []), replace=True)
        db.audit(sess["user_id"], "env.update", a["name"], f"{len(b.get('env', []))} variables", ip_of(req))
        return {"env": eng.env(aid), "note": "Saved. Redeploy to use the new values."}

    @app.get("/api/apps/{aid}/env/{key}")
    def reveal(aid: int, key: str, req: Request, sess=Depends(need("admin"))):
        app_row(aid)
        security.env_key(key)
        v = next((e["value"] for e in eng.env(aid, reveal=True) if e["key"] == key), None)
        if v is None:
            raise HTTPException(404, "No such variable.")
        db.audit(sess["user_id"], "env.reveal", f"app:{aid}", key, ip_of(req))
        return {"value": v}

    @app.post("/api/apps/{aid}/domains")
    async def add_domain(aid: int, req: Request, sess=Depends(need("developer"))):
        a = app_row(aid)
        b = await req.json()
        _add_domain(aid, b.get("host", ""), bool(b.get("https", True)))
        ok, out = eng.sync_proxy(a["server_id"]) if a["status"] in ("live", "deploying") else (True, "")
        db.audit(sess["user_id"], "domain.add", a["name"], b.get("host", ""), ip_of(req))
        return {"ok": ok, "detail": out[-300:] if not ok else "", "app": app_out(app_row(aid), True)}

    @app.delete("/api/apps/{aid}/domains/{did}")
    def del_domain(aid: int, did: int, req: Request, sess=Depends(need("developer"))):
        a = app_row(aid)
        d = db.one("SELECT * FROM domains WHERE id=? AND app_id=?", did, aid)
        if not d:
            raise HTTPException(404, "No such domain.")
        db.x("DELETE FROM domains WHERE id=?", did)
        eng.sync_proxy(a["server_id"])
        db.audit(sess["user_id"], "domain.remove", a["name"], d["host"], ip_of(req))
        return {"ok": True}

    @app.get("/api/apps/{aid}/deployments")
    def deployments(aid: int, sess=Depends(need())):
        app_row(aid)
        return [dep_out(d) for d in db.q("SELECT * FROM deployments WHERE app_id=? ORDER BY id DESC LIMIT 50", aid)]

    @app.get("/api/apps/{aid}/metrics")
    def metrics(aid: int, hours: int = 24, sess=Depends(need())):
        app_row(aid)
        hours = max(1, min(168, hours))
        rows = db.q("SELECT ts, cpu, mem_mb, mem_limit_mb FROM metrics WHERE app_id=? AND ts>? ORDER BY ts", aid, time.time() - hours * 3600)
        step = max(1, len(rows) // 240)
        pts = rows[::step]
        summary = {}
        if rows:
            summary = {"cpu_avg": round(sum(r["cpu"] for r in rows) / len(rows), 1), "cpu_max": max(r["cpu"] for r in rows),
                       "mem_now": rows[-1]["mem_mb"], "mem_max": max(r["mem_mb"] for r in rows), "mem_limit": rows[-1]["mem_limit_mb"]}
        return {"points": pts, "summary": summary, "hours": hours}

    @app.get("/api/apps/{aid}/runtime-logs")
    def runtime_logs(aid: int, tail: int = 300, service: str = "", sess=Depends(need())):
        return PlainTextResponse(eng.runtime_logs(app_row(aid), max(10, min(tail, 5000)), service))

    @app.get("/api/apps/{aid}/services")
    def compose_services(aid: int, sess=Depends(need())):
        a = app_row(aid)
        if not eng.is_compose(a):
            return []
        return eng.compose_services(a)

    @app.post("/api/apps/{aid}/services/{service}/{what}")
    def compose_service_action(aid: int, service: str, what: str, req: Request, sess=Depends(need("developer"))):
        a = app_row(aid)
        if not eng.is_compose(a):
            raise security.Invalid("This app isn't a Compose project.")
        eng.compose_service_action(a, service, what)
        db.audit(sess["user_id"], f"service.{what}", a["name"], service, ip_of(req))
        return {"ok": True}

    @app.get("/api/apps/{aid}/webhook-secret")
    def webhook_secret(aid: int, sess=Depends(need("admin"))):
        a = app_row(aid)
        return {"secret": box.dec(a["webhook_secret"]), "url": f"{s.public_url or ''}/api/hooks/github/{aid}"}

    @app.get("/api/deployments/{dep_id}")
    def deployment(dep_id: int, sess=Depends(need())):
        d = db.one("SELECT * FROM deployments WHERE id=?", dep_id)
        if not d:
            raise HTTPException(404, "No such deploy.")
        return dep_out(d)

    @app.get("/api/deployments/{dep_id}/logs")
    def dep_logs(dep_id: int, after: int = 0, sess=Depends(need())):
        d = db.one("SELECT status FROM deployments WHERE id=?", dep_id)
        if not d:
            raise HTTPException(404, "No such deploy.")
        return {"status": d["status"], "lines": eng.logs(dep_id, after)}

    @app.get("/api/deployments/{dep_id}/events")
    async def dep_events(dep_id: int, request: Request, after: int = 0, sess=Depends(need())):
        async def gen():
            seq = after
            idle = 0
            while True:
                if await request.is_disconnected():
                    return
                lines = eng.logs(dep_id, seq, 500)
                if lines:
                    seq = lines[-1]["seq"]
                    yield f"event: lines\ndata: {json.dumps(lines)}\n\n"
                d = db.one("SELECT status FROM deployments WHERE id=?", dep_id)
                if not d:
                    return
                if d["status"] not in ACTIVE and not lines:
                    idle += 1
                    if idle > 1:
                        yield f"event: done\ndata: {json.dumps({'status': d['status']})}\n\n"
                        return
                yield ": ping\n\n"
                await asyncio.sleep(0.7)
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.post("/api/deployments/{dep_id}/cancel")
    def cancel(dep_id: int, req: Request, sess=Depends(need("developer"))):
        ok = eng.cancel(dep_id)
        db.audit(sess["user_id"], "deploy.cancel", f"#{dep_id}", ip=ip_of(req))
        return {"ok": ok}

    @app.get("/api/stats")
    def stats(sess=Depends(need())):
        out = {}
        for srv in db.q("SELECT id FROM servers WHERE status IN ('online','unknown')"):
            try:
                out.update(eng.stats(srv["id"]))
            except Exception:  # noqa: BLE001
                pass
        return out

    @app.get("/api/overview")
    def overview(sess=Depends(need())):
        apps_ = db.q("SELECT status, COUNT(*) n FROM apps GROUP BY status")
        week = time.time() - 7 * 86400
        deps = db.q("SELECT status, COUNT(*) n FROM deployments WHERE created_at>? GROUP BY status", week)
        recent = [dict(dep_out(d), app=d["name"], app_id=d["app_id"]) for d in
                  db.q("SELECT d.*, a.name FROM deployments d JOIN apps a ON a.id=d.app_id ORDER BY d.id DESC LIMIT 8")]
        return {"apps": {r["status"]: r["n"] for r in apps_}, "deploys_week": {r["status"]: r["n"] for r in deps},
                "recent": recent, "servers": [server_out(r) for r in db.q("SELECT * FROM servers ORDER BY id")],
                "security": security_report(sess)["score"]}

    # ---- webhooks (public, signed) -----------------------------------------------------------------------------
    @app.post("/api/hooks/github/{aid}")
    async def github_hook(aid: int, req: Request):
        a = db.one("SELECT * FROM apps WHERE id=?", aid)
        body = await req.body()
        if not a or not security.github_signature_ok(box.dec(a["webhook_secret"]), body, req.headers.get("x-hub-signature-256")):
            raise HTTPException(401, "Bad signature.")
        ev = req.headers.get("x-github-event", "")
        if ev == "ping":
            return {"ok": True, "pong": True}
        if ev == "pull_request":
            try:
                return previews.handle(db, eng, box, a, json.loads(body), default_domain)
            except ValueError:
                raise HTTPException(400, "Bad JSON.") from None
        if ev != "push":
            return {"ok": True, "ignored": ev}
        try:
            payload = json.loads(body)
        except ValueError:
            raise HTTPException(400, "Bad JSON.") from None
        ref = str(payload.get("ref", ""))
        br = jload(a["source"], {}).get("branch", "main")
        if ref != f"refs/heads/{br}":
            return {"ok": True, "ignored": f"push to {ref}"}
        if not a["auto_deploy"]:
            return {"ok": True, "ignored": "auto deploy is off"}
        sha = str((payload.get("head_commit") or {}).get("id", ""))[:40]
        dep = eng.queue(aid, "webhook", None, commit_sha=sha if all(c in "0123456789abcdef" for c in sha) else "")
        db.audit(None, "deploy.webhook", a["name"], sha[:10], ip_of(req))
        return {"ok": True, "deploy_id": dep}

    # ---- catalog (one-click apps and databases) ----------------------------------------------------------------
    @app.get("/api/catalog")
    def get_catalog(sess=Depends(need())):
        return catalog.public()

    @app.post("/api/catalog/{tid}")
    async def install(tid: str, req: Request, sess=Depends(need("developer"))):
        b = await req.json()
        t = catalog.get(tid)
        nm = security.name(b.get("name") or tid, "Name")
        sid = int(b.get("server_id") or local_id)
        if not db.one("SELECT 1 FROM servers WHERE id=?", sid):
            raise security.Invalid("Pick a server.")
        dom = None
        if t["web"]:
            if b.get("domain"):
                dom = security.domain(b["domain"])
            else:
                dd = default_domain(nm, sid)
                dom = dd[0] if dd else None
        specs = catalog.plan(tid, nm, dom, str(b.get("timezone") or db.setting("timezone", "UTC"))[:40])
        for sp in specs:
            if db.one("SELECT 1 FROM apps WHERE name=?", sp["name"]):
                raise security.Invalid(f"Something called {sp['name']} already exists. Pick another name.")
            if sp["domain"] and db.one("SELECT 1 FROM domains WHERE host=?", sp["domain"]):
                raise security.Invalid(f"{sp['domain']} is already used by another app.")
        # a database volume left by an earlier install keeps its old password, so the new app couldn't sign in to it
        ex_ = eng.executor(sid)
        left = [f"rd-{sp['name']}-{v['name']}" for sp in specs if catalog.T[sp["template"]].get("database") for v in sp["volumes"]
                if ex_.run([eng.docker, "volume", "inspect", f"rd-{sp['name']}-{v['name']}"], timeout=30).ok]
        if left:
            raise security.Invalid("Data from an earlier install with this name is still on the server (" + ", ".join(left) +
                                   "), and it has a different password. Pick another name, or restore that data's backup, or remove it "
                                   "with: docker volume rm " + " ".join(left))
        ids = []
        now = time.time()
        for sp in specs:
            build = {"backup": {"enabled": bool(sp["volumes"]), "every_hours": 24, "keep": 7}}
            aid = db.x("INSERT INTO apps(project_id,server_id,name,kind,source,build,port,health_path,resources,volumes,webhook_secret,auto_deploy,created_at,updated_at) "
                       "VALUES(1,?,?,'service',?,?,?,?,?,?,?,0,?,?)", sid, sp["name"], json.dumps(sp["source"]), json.dumps(build), sp["port"],
                       sp["health_path"], json.dumps(sp["resources"]), json.dumps(sp["volumes"]),
                       box.enc(security.new_token(24)), now, now)
            eng.set_env(aid, sp["env"], replace=True)
            if sp["domain"]:
                _add_domain(aid, sp["domain"], not sp["domain"].endswith("localhost"))
            ids.append(aid)
        main_id = ids[-1]
        deps = ids[:-1]

        def chain():
            for d in deps:
                dep = eng.queue(d, "install", sess["user_id"])
                while db.one("SELECT status FROM deployments WHERE id=?", dep)["status"] in ACTIVE:
                    time.sleep(2)
            return eng.queue(main_id, "install", sess["user_id"])

        if deps:
            import threading
            threading.Thread(target=chain, daemon=True).start()
            dep = None
        else:
            dep = chain()
        db.audit(sess["user_id"], "catalog.install", nm, tid, ip_of(req))
        return {**app_out(db.one("SELECT * FROM apps WHERE id=?", main_id), True), "deploy_id": dep,
                "created": [sp["name"] for sp in specs], "connection": catalog.connection(t, nm, specs[-1]["env_map"]),
                "note": t.get("note")}

    @app.post("/api/apps/{aid}/link/{target}")
    def link(aid: int, target: int, req: Request, sess=Depends(need("developer"))):
        """Gives app `aid` the connection string of database `target` as DATABASE_URL (or REDIS_URL, MONGO_URL)."""
        a, t = app_row(aid), app_row(target)
        tpl = catalog.TEMPLATES.get(jload(t["source"], {}).get("template", ""))
        if not tpl or not tpl.get("database"):
            raise security.Invalid("Pick a database to connect.")
        env = {e["key"]: e["value"] for e in eng.env(target, reveal=True)}
        var, url = catalog.link_url(tpl, t["name"], env)
        cur = eng.env(aid, reveal=True)
        cur = [e for e in cur if e["key"] != var] + [{"key": var, "value": url, "secret": True}]
        eng.set_env(aid, cur, replace=True)
        db.audit(sess["user_id"], "app.link", a["name"], f"{var} -> {t['name']}", ip_of(req))
        return {"ok": True, "variable": var, "note": f"{a['name']} now has {var}. Redeploy it to use the database."}

    # ---- backups -----------------------------------------------------------------------------------------------
    @app.get("/api/apps/{aid}/backups")
    def list_backups(aid: int, sess=Depends(need())):
        a = app_row(aid)
        kind = backups.kind_of(a)
        sched = jload(a["build"], {}).get("backup") or {"enabled": False, "every_hours": 24, "keep": 7}
        files = bk.list(a) if kind != "none" else []
        return {"kind": kind, "schedule": sched, "files": files,
                "restorable": kind == "volumes" or jload(a["source"], {}).get("template") in ("postgres", "mysql", "mariadb", "mongodb")}

    @app.post("/api/apps/{aid}/backups")
    def backup_now(aid: int, sess=Depends(need("developer"))):
        return bk.run(app_row(aid), sess["user_id"])

    @app.put("/api/apps/{aid}/backups/schedule")
    async def backup_schedule(aid: int, req: Request, sess=Depends(need("admin"))):
        a = app_row(aid)
        b = await req.json()
        build = jload(a["build"], {})
        cur = build.get("backup") or {}
        cur.update(enabled=bool(b.get("enabled")), every_hours=max(1, min(168, int(b.get("every_hours") or 24))),
                   keep=max(1, min(90, int(b.get("keep") or 7))))
        build["backup"] = cur
        db.x("UPDATE apps SET build=? WHERE id=?", json.dumps(build), aid)
        db.audit(sess["user_id"], "backup.schedule", a["name"], json.dumps(cur), ip_of(req))
        return cur

    @app.get("/api/apps/{aid}/backups/{file}")
    def download_backup(aid: int, file: str, req: Request, sess=Depends(need("admin"))):
        a = app_row(aid)
        bk.path(a, file)
        db.audit(sess["user_id"], "backup.download", a["name"], file, ip_of(req))
        return StreamingResponse(bk.stream(a, file), media_type="application/gzip",
                                 headers={"Content-Disposition": f'attachment; filename="{file}"'})

    @app.post("/api/apps/{aid}/backups/{file}/restore")
    def restore_backup(aid: int, file: str, sess=Depends(need("admin"))):
        return {"message": bk.restore(app_row(aid), file, sess["user_id"])}

    # ---- AI ----------------------------------------------------------------------------------------------------
    @app.post("/api/ai/plan")
    async def ai_plan(req: Request, sess=Depends(need("developer"))):
        b = await req.json()
        return brain.plan(str(b.get("text", ""))[:4000], catalog.public())

    @app.post("/api/deployments/{dep_id}/diagnose")
    def diagnose(dep_id: int, sess=Depends(need("developer"))):
        d = db.one("SELECT * FROM deployments WHERE id=?", dep_id)
        if not d:
            raise HTTPException(404, "No such deploy.")
        a = app_row(d["app_id"])
        lines = [l["line"] for l in eng.logs(dep_id, 0, 5000)]
        stack = jload(d["stack"], {}) or {}
        result = brain.diagnose(a, stack, lines, d["error"] or "")
        db.x("UPDATE deployments SET diagnosis=? WHERE id=?", json.dumps(result), dep_id)
        return result

    @app.post("/api/apps/{aid}/ai/logs")
    def ai_logs(aid: int, sess=Depends(need("developer"))):
        a = app_row(aid)
        return brain.read_logs(a, eng.runtime_logs(a, 400))

    @app.post("/api/apps/{aid}/ai/apply")
    async def ai_apply(aid: int, req: Request, sess=Depends(need("developer"))):
        """Applies a fix the person reviewed: a Dockerfile, a port, a health path, or env names to add."""
        a = app_row(aid)
        b = await req.json()
        changed = []
        build = jload(a["build"], {})
        if b.get("dockerfile"):
            df = str(b["dockerfile"])
            problems = ai.dockerfile_problems(df)
            if problems:
                raise security.Invalid("That Dockerfile was blocked: " + "; ".join(problems))
            build["dockerfile_override"] = df
            changed.append("Dockerfile")
        if b.get("port"):
            db.x("UPDATE apps SET port=? WHERE id=?", security.port(b["port"]), aid)
            changed.append("port")
        if "health_path" in b:
            db.x("UPDATE apps SET health_path=? WHERE id=?", security.health_path(b["health_path"] or ""), aid)
            changed.append("health check")
        if b.get("memory"):
            res = jload(a["resources"], {})
            res["memory"] = security.memory(b["memory"])
            db.x("UPDATE apps SET resources=? WHERE id=?", json.dumps(res), aid)
            changed.append("memory")
        if b.get("env_add"):
            cur = eng.env(aid, reveal=True)
            have = {e["key"] for e in cur}
            for e in b["env_add"][:20]:
                k = security.env_key(e.get("key", ""))
                if k not in have:
                    cur.append({"key": k, "value": security.env_value(e.get("value", "")), "secret": True})
            eng.set_env(aid, cur, replace=True)
            changed.append("variables")
        db.x("UPDATE apps SET build=?, updated_at=? WHERE id=?", json.dumps(build), time.time(), aid)
        db.audit(sess["user_id"], "ai.apply", a["name"], ",".join(changed), ip_of(req))
        dep = eng.queue(aid, "ai fix", sess["user_id"]) if b.get("redeploy", True) else None
        return {"changed": changed, "deploy_id": dep}

    def ops_facts() -> dict:
        since = time.time() - 86400
        apps_ = []
        for a in db.q("SELECT a.*, s.name server FROM apps a LEFT JOIN servers s ON s.id=a.server_id ORDER BY a.name"):
            last = db.one("SELECT status, error, trigger, created_at FROM deployments WHERE app_id=? ORDER BY id DESC LIMIT 1", a["id"])
            m = db.one("SELECT AVG(cpu) cpu, MAX(mem_mb) mem, MAX(mem_limit_mb) lim FROM metrics WHERE app_id=? AND ts>?", a["id"], since)
            apps_.append({"name": a["name"], "kind": a["kind"], "status": a["status"], "server": a["server"],
                          "domains": [d["host"] for d in db.q("SELECT host FROM domains WHERE app_id=?", a["id"])],
                          "last_deploy": last["status"] if last else None,
                          "last_error": security.redact((last or {}).get("error") or "")[:300] or None,
                          "last_deploy_hours_ago": round((time.time() - last["created_at"]) / 3600, 1) if last else None,
                          "cpu": round(m["cpu"] or 0, 1) if m else 0, "mem_mb": round(m["mem"] or 0) if m else 0,
                          "mem_limit_mb": round(m["lim"] or 0) if m else 0})
        servers_ = []
        for srv in db.q("SELECT * FROM servers"):
            i = jload(srv.get("info"), {}) or {}
            servers_.append({"name": srv["name"], "status": srv["status"], "os": i.get("os"), "cpus": i.get("cpus"),
                             "mem_pct": round(100 * i["mem_used"] / i["mem_total"]) if i.get("mem_total") else None,
                             "disk_pct": round(100 * i["disk_used"] / i["disk_total"]) if i.get("disk_total") else None})
        fails = db.q("SELECT a.name, d.error, d.created_at FROM deployments d JOIN apps a ON a.id=d.app_id "
                     "WHERE d.status='failed' AND d.created_at>? ORDER BY d.id DESC LIMIT 10", time.time() - 7 * 86400)
        return {"apps": apps_, "servers": servers_,
                "failed_deploys_7d": [{"app": f["name"], "error": security.redact(f["error"] or "")[:200]} for f in fails]}

    @app.post("/api/ai/ask")
    async def ai_ask(req: Request, sess=Depends(need())):
        b = await req.json()
        try:
            out = brain.ops_answer(str(b.get("question") or ""), ops_facts())
        except ai.AIError as e:
            raise security.Invalid(str(e)) from None
        db.audit(sess["user_id"], "ai.ask", "", str(b.get("question") or "")[:120], ip_of(req))
        return out

    @app.get("/api/detect")
    def detect_preview(repo: str, branch: str = "main", subdir: str = "", sess=Depends(need("developer"))):
        return brain.detect_preview(eng, security.repo_url(repo, s.allow_local_repos), security.branch(branch), security.subdir(subdir))

    # ---- security center -----------------------------------------------------------------------------------------
    def security_report(sess) -> dict:
        from . import guard
        return guard.report(db, eng, s, sess)

    @app.get("/api/security")
    def sec(sess=Depends(need())):
        return security_report(sess)

    @app.get("/api/audit")
    def audit(limit: int = 200, sess=Depends(need("admin"))):
        rows = db.q("SELECT a.*, u.email FROM audit a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT ?", min(limit, 1000))
        return rows

    @app.get("/api/settings")
    def get_settings(sess=Depends(need("admin"))):
        return {"base_domain": db.setting("base_domain", ""), "public_url": s.public_url, "acme_email": s.acme_email,
                "ai": brain.status(), "ai_spend": brain.spend(), "dashboard_route": db.setting("dashboard_route"),
                "version": __version__}

    @app.put("/api/settings")
    async def put_settings(req: Request, sess=Depends(need("owner"))):
        b = await req.json()
        if "base_domain" in b:
            db.set_setting("base_domain", security.domain(b["base_domain"]) if b["base_domain"] else "")
        if "dashboard_domain" in b:
            if b["dashboard_domain"]:
                dh = security.domain(b["dashboard_domain"])
                db.set_setting("dashboard_route", {"host": dh, "https": not dh.endswith("localhost"),
                                                   "upstream": str(b.get("dashboard_upstream") or "rdeploy:8800")})
            else:
                db.set_setting("dashboard_route", None)
            eng.sync_proxy(local_id)
        db.audit(sess["user_id"], "settings.update", ",".join(b.keys()), ip=ip_of(req))
        return get_settings(sess)

    # ---- AI agents (MCP) ---------------------------------------------------------------------------------------
    agent_api = agents.AgentAPI(db, eng, brain, lambda: security_report({"role": "owner"}))

    @app.get("/api/agent-keys")
    def agent_keys(sess=Depends(need("admin"))):
        return {"keys": agent_api.list(), "scopes": agents.SCOPES, "tools": [{"name": t[0], "scope": t[1], "description": t[2]} for t in agents.TOOLS]}

    @app.post("/api/agent-keys")
    async def new_agent_key(req: Request, sess=Depends(need("admin"))):
        b = await req.json()
        return agent_api.create(b.get("name"), b.get("scope", "read"), int(b.get("days") or 0), sess["user_id"])

    @app.delete("/api/agent-keys/{kid}")
    def revoke_agent_key(kid: int, sess=Depends(need("admin"))):
        agent_api.revoke(kid, sess["user_id"])
        return {"ok": True}

    @app.post("/mcp")
    async def mcp(req: Request):
        key = agent_api.auth(req.headers.get("authorization"))
        if not key:
            return JSONResponse({"error": "A valid Ship agent key is required (Authorization: Bearer rdk_...)."}, 401,
                                headers={"WWW-Authenticate": "Bearer"})
        try:
            msg = await req.json()
        except ValueError:
            return JSONResponse(agents.AgentAPI._err(None, -32700, "Bad JSON"), 400)
        if isinstance(msg, list):
            out = [r for r in (agent_api.handle(key, m, ip_of(req)) for m in msg[:20]) if r]
            return JSONResponse(out) if out else Response(status_code=202)
        r = agent_api.handle(key, msg, ip_of(req))
        return JSONResponse(r) if r else Response(status_code=202)

    @app.get("/mcp")
    def mcp_get():
        return Response(status_code=405, headers={"Allow": "POST"})

    # ---- off-server backups -------------------------------------------------------------------------------------
    @app.get("/api/settings/offsite")
    def get_offsite(sess=Depends(need("admin"))):
        return offsite.public(db.setting("offsite") or {})

    @app.put("/api/settings/offsite")
    async def put_offsite(req: Request, sess=Depends(need("owner"))):
        b = await req.json()
        cfg = offsite.clean(b, db.setting("offsite") or {}, box, allow_http=s.allow_local_repos)
        if cfg.get("enabled"):
            offsite.test(cfg, box)
        db.set_setting("offsite", cfg)
        db.audit(sess["user_id"], "offsite.update", cfg.get("bucket", ""), "on" if cfg.get("enabled") else "off", ip_of(req))
        return {**offsite.public(cfg), "note": "Saved. A test file was written to the bucket." if cfg.get("enabled") else "Turned off."}

    # ---- alerts --------------------------------------------------------------------------------------------------
    @app.get("/api/settings/notify")
    def get_notify(sess=Depends(need("admin"))):
        return {"config": notify.public_config(db.setting("notify", {})), "events": notify.EVENTS}

    @app.put("/api/settings/notify")
    async def put_notify(req: Request, sess=Depends(need("admin"))):
        b = await req.json()
        cfg = notify.clean_config(b, db.setting("notify", {}) or {}, box)
        db.set_setting("notify", cfg)
        db.audit(sess["user_id"], "alerts.update", ",".join(k for k in ("telegram", "whatsapp", "webhook") if k in cfg), ip=ip_of(req))
        return {"config": notify.public_config(cfg)}

    @app.post("/api/settings/notify/test")
    def test_notify(sess=Depends(need("admin"))):
        cfg = db.setting("notify", {}) or {}
        chans = [k for k in ("telegram", "whatsapp", "webhook") if (cfg.get(k) or {}).get("enabled")]
        if not chans:
            raise security.Invalid("Turn on at least one channel and save first.")
        app_state_notifier.emit("test", "Ship test alert", "If you can read this, alerts work.", force=True)
        return {"sent_to": chans}

    # ---- dashboard -------------------------------------------------------------------------------------------------
    if WEB.is_dir():
        app.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @app.api_route("/{path:path}", methods=["GET", "HEAD"])
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    return app


def run():
    import uvicorn
    s = config.load()
    uvicorn.run(create_app(s), host=s.bind, port=s.port, proxy_headers=True, forwarded_allow_ips="127.0.0.1,172.16.0.0/12",
                log_level="info", server_header=False)


if __name__ == "__main__":
    run()
