"""The deploy engine: turns an app definition into a running, routed container, with zero-downtime switches,
health checks, rollbacks and secrets kept out of logs."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import compose, detect, proxy, security
from .config import Settings
from .db import DB, jload
from .executor import Executor, ExecError, LocalExecutor, SSHExecutor

ACTIVE = ("queued", "building", "starting")
STATEFUL = ("service", "database")
DB_TEMPLATES = {"postgres", "mysql", "mariadb", "redis", "valkey", "mongodb"}


class DeployFailed(Exception):
    pass


class RemoteFiles:
    """detect.Files for a checkout on another server."""

    def __init__(self, ex: Executor, root: str):
        self.ex, self.root = ex, root
        r = ex.run(["sh", "-c", 'cd "$1" && find . -maxdepth 4 -type f -not -path "*/node_modules/*" -not -path "*/.git/*" | head -3000', "_", root])
        self._files = sorted(p[2:] for p in r.out.splitlines() if p.startswith("./"))

    def exists(self, rel):
        return rel in self._files or any(p.startswith(rel.rstrip("/") + "/") for p in self._files)

    def read(self, rel):
        if rel not in self._files:
            return ""
        return self.ex.run(["head", "-c", "200000", "--", f"{self.root}/{rel}"]).out

    def listing(self):
        return [p for p in self._files if p.count("/") <= 3]


class Engine:
    def __init__(self, db: DB, box: security.Box, s: Settings):
        self.db, self.box, self.s = db, box, s
        self.pool = ThreadPoolExecutor(max_workers=max(1, s.deploy_workers), thread_name_prefix="deploy")
        self.cancels: dict[int, threading.Event] = {}
        self.app_locks: dict[int, threading.Lock] = {}
        self._ex: dict[int, Executor] = {}
        self._seq: dict[int, int] = {}
        self.listeners: dict[int, list] = {}
        self.docker = s.docker_bin
        self.notifier = None

    # ---- servers ---------------------------------------------------------------------------------------------
    def ensure_local_server(self) -> int:
        r = self.db.one("SELECT id FROM servers WHERE kind='local'")
        if r:
            return r["id"]
        return self.db.x("INSERT INTO servers(name,kind,host,status,created_at) VALUES('this-server','local','localhost','unknown',?)",
                         time.time())

    def executor(self, server_id: int) -> Executor:
        if server_id in self._ex:
            return self._ex[server_id]
        srv = self.db.one("SELECT * FROM servers WHERE id=?", server_id)
        if not srv:
            raise DeployFailed("That server no longer exists.")
        if srv["kind"] == "local":
            ex = LocalExecutor(str(self.s.data_dir / "work"))
        else:
            ex = SSHExecutor(srv["host"], srv["port"] or 22, srv["user"] or "root", self.box.dec(srv["key_enc"]),
                             srv["host_key"] or "")
        self._ex[server_id] = ex
        return ex

    def server_health(self, server_id: int) -> dict:
        ex = self.executor(server_id)
        script = ('echo "cpus=$(nproc 2>/dev/null)"; free -m 2>/dev/null | awk \'/Mem:/{print "mem_total="$2; print "mem_used="$3}\'; '
                  'df -Pm / | awk \'NR==2{print "disk_total="$2; print "disk_used="$3}\'; '
                  'echo "load=$(cut -d" " -f1 /proc/loadavg 2>/dev/null)"; echo "uptime=$(cut -d. -f1 /proc/uptime 2>/dev/null)"; '
                  'echo "docker=$(docker version -f \'{{.Server.Version}}\' 2>/dev/null)"; '
                  'echo "containers=$(docker ps -q 2>/dev/null | wc -l)"; . /etc/os-release 2>/dev/null; echo "os=$PRETTY_NAME"')
        r = ex.run(["sh", "-c", script], timeout=30)
        info = {}
        for line in r.out.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                info[k.strip()] = v.strip()
        for k in ("cpus", "mem_total", "mem_used", "disk_total", "disk_used", "uptime", "containers"):
            try:
                info[k] = int(info.get(k) or 0)
            except ValueError:
                info[k] = 0
        try:
            info["load"] = float(info.get("load") or 0)
        except ValueError:
            info["load"] = 0.0
        info["ok"] = bool(info.get("docker"))
        self.db.x("UPDATE servers SET status=?, info=? WHERE id=?", "online" if info["ok"] else "docker-missing",
                  json.dumps(info), server_id)
        return info

    # ---- logs -----------------------------------------------------------------------------------------------
    def _secrets_for(self, app_id: int) -> list[str]:
        vals = []
        for r in self.db.q("SELECT value_enc, secret FROM env WHERE app_id=?", app_id):
            if r["secret"]:
                vals.append(self.box.dec(r["value_enc"]))
        tok = self.db.one("SELECT git_token FROM apps WHERE id=?", app_id)
        if tok and tok["git_token"]:
            vals.append(self.box.dec(tok["git_token"]))
        return vals

    def log(self, dep_id: int, line: str, stream: str = "out", secrets_: list[str] | None = None) -> None:
        line = security.redact(line, secrets_ or [])[:4000]
        with self.db.lock:
            seq = self._seq.get(dep_id)
            if seq is None:
                r = self.db.one("SELECT MAX(seq) m FROM logs WHERE deploy_id=?", dep_id)
                seq = (r["m"] or 0) if r else 0
            seq += 1
            self._seq[dep_id] = seq
            self.db.x("INSERT INTO logs(deploy_id,seq,ts,stream,line) VALUES(?,?,?,?,?)", dep_id, seq, time.time(), stream, line)

    def logs(self, dep_id: int, after: int = 0, limit: int = 2000) -> list[dict]:
        return self.db.q("SELECT seq, ts, stream, line FROM logs WHERE deploy_id=? AND seq>? ORDER BY seq LIMIT ?",
                         dep_id, after, limit)

    # ---- env ------------------------------------------------------------------------------------------------
    def env(self, app_id: int, reveal: bool = False) -> list[dict]:
        out = []
        for r in self.db.q("SELECT key, value_enc, secret, build FROM env WHERE app_id=? ORDER BY key", app_id):
            v = self.box.dec(r["value_enc"])
            out.append({"key": r["key"], "value": v if (reveal or not r["secret"]) else "", "secret": bool(r["secret"]),
                        "build": bool(r["build"]), "set": bool(v)})
        return out

    def set_env(self, app_id: int, items: list[dict], replace: bool = True) -> None:
        clean = {}
        for it in items:
            k = security.env_key(it.get("key", "").strip())
            clean[k] = it
        existing = {r["key"]: r for r in self.db.q("SELECT * FROM env WHERE app_id=?", app_id)}
        with self.db.lock:
            if replace:
                for k in existing:
                    if k not in clean:
                        self.db.x("DELETE FROM env WHERE app_id=? AND key=?", app_id, k)
            for k, it in clean.items():
                val = it.get("value")
                if val in (None, "") and it.get("keep") and k in existing:
                    enc = existing[k]["value_enc"]          # secret not re-sent by the browser: keep the stored one
                else:
                    enc = self.box.enc(security.env_value(val or ""))
                self.db.x("INSERT INTO env(app_id,key,value_enc,secret,build) VALUES(?,?,?,?,?) "
                          "ON CONFLICT(app_id,key) DO UPDATE SET value_enc=excluded.value_enc, secret=excluded.secret, build=excluded.build",
                          app_id, k, enc, 1 if it.get("secret", True) else 0, 1 if it.get("build") else 0)

    def _env_pairs(self, app_id: int, build: bool | None = None) -> dict[str, str]:
        q = "SELECT key, value_enc FROM env WHERE app_id=?" + ("" if build is None else " AND build=?")
        args = (app_id,) if build is None else (app_id, 1 if build else 0)
        return {r["key"]: self.box.dec(r["value_enc"]) for r in self.db.q(q, *args)}

    # ---- proxy ----------------------------------------------------------------------------------------------
    def routes(self, server_id: int) -> list[dict]:
        sites = []
        for d in self.db.q("SELECT d.host, d.https, a.id app_id, a.name, a.port, a.kind, a.build, a.current_deploy FROM domains d "
                           "JOIN apps a ON a.id=d.app_id WHERE a.server_id=? AND a.status IN ('live','deploying') ORDER BY d.host",
                           server_id):
            cont = self.container_of(d)
            if cont and d["port"]:
                sites.append({"host": d["host"], "https": bool(d["https"]), "upstream": f"{cont}:{d['port']}"})
        return sites

    def is_compose(self, app: dict) -> bool:
        return app.get("kind") == "git" and jload(app.get("build"), {}).get("mode") == "compose"

    def stacks_root(self, ex: Executor) -> str:
        if isinstance(ex, LocalExecutor) and self.s.stacks_dir:
            return self.s.stacks_dir
        return f"{ex.work_root}/stacks"

    def compose_cmd(self, app: dict, *args: str, file: str | None = None) -> list[str]:
        cmd = [self.docker, "compose", "-p", compose.project(app["name"])]
        if file:
            cmd += ["-f", file, "--env-file", os.path.join(os.path.dirname(file), "rdeploy.env")]
        return cmd + list(args)

    def container_of(self, app: dict) -> str | None:
        if app.get("kind") in STATEFUL:
            return f"rd-{app['name']}"
        if not app.get("current_deploy"):
            return None
        dep = self.db.one("SELECT container FROM deployments WHERE id=?", app["current_deploy"])
        return dep["container"] if dep else None

    def sync_proxy(self, server_id: int) -> tuple[bool, str]:
        ex = self.executor(server_id)
        proxy.ensure(ex, self.s.proxy_image, self.s.proxy_http_port, self.s.proxy_https_port, self.docker)
        dash = self.db.setting("dashboard_route")
        srv = self.db.one("SELECT kind FROM servers WHERE id=?", server_id)
        text = proxy.render(self.routes(server_id), self.s.acme_email,
                            dash if (dash and srv and srv["kind"] == "local") else None)
        ok, out = proxy.apply(ex, text, self.docker)
        if not ok:
            self.db.audit(None, "proxy.error", f"server:{server_id}", out[-500:])
        return ok, out

    # ---- deploys --------------------------------------------------------------------------------------------
    def queue(self, app_id: int, trigger: str, user_id: int | None = None, rollback_of: int | None = None,
              commit_sha: str = "") -> int:
        busy = self.db.one(f"SELECT id FROM deployments WHERE app_id=? AND status IN {ACTIVE} ORDER BY id DESC LIMIT 1", app_id)
        if busy and trigger == "webhook":
            # A newer push supersedes a queued one; a running one finishes first.
            self.db.x("UPDATE deployments SET status='cancelled', finished_at=? WHERE app_id=? AND status='queued'",
                      time.time(), app_id)
        dep = self.db.x("INSERT INTO deployments(app_id,status,trigger,created_at,user_id,rollback_of,commit_sha) "
                        "VALUES(?,?,?,?,?,?,?)", app_id, "queued", trigger, time.time(), user_id, rollback_of, commit_sha or None)
        self.cancels[dep] = threading.Event()
        self.pool.submit(self._run_safe, dep)
        return dep

    def cancel(self, dep_id: int) -> bool:
        ev = self.cancels.get(dep_id)
        d = self.db.one("SELECT status FROM deployments WHERE id=?", dep_id)
        if not d or d["status"] not in ACTIVE:
            return False
        if ev:
            ev.set()
        if d["status"] == "queued":
            self.db.x("UPDATE deployments SET status='cancelled', finished_at=? WHERE id=?", time.time(), dep_id)
        return True

    def recover(self) -> None:
        """After a restart, deploys that were mid-way can't be resumed: mark them failed so nobody waits forever."""
        self.db.x(f"UPDATE deployments SET status='failed', error='The platform restarted during this deploy. Deploy again.', "
                  f"finished_at=? WHERE status IN {ACTIVE}", time.time())

    def _run_safe(self, dep_id: int) -> None:
        dep = self.db.one("SELECT * FROM deployments WHERE id=?", dep_id)
        if not dep or dep["status"] != "queued":
            return
        lock = self.app_locks.setdefault(dep["app_id"], threading.Lock())
        with lock:
            dep = self.db.one("SELECT * FROM deployments WHERE id=?", dep_id)
            if dep["status"] != "queued":
                return
            secrets_ = self._secrets_for(dep["app_id"])
            try:
                self._run(dep_id, secrets_)
            except DeployFailed as e:
                self._fail(dep_id, str(e), secrets_)
            except ExecError as e:
                for ln in (e.output or "").splitlines()[-40:]:
                    self.log(dep_id, ln, "err", secrets_)
                self._fail(dep_id, str(e), secrets_)
            except Exception as e:  # noqa: BLE001
                self.log(dep_id, traceback.format_exc()[-3000:], "err", secrets_)
                self._fail(dep_id, f"Unexpected error: {e}", secrets_)
            finally:
                self.cancels.pop(dep_id, None)

    def _fail(self, dep_id: int, msg: str, secrets_) -> None:
        cur = self.db.one("SELECT status, app_id FROM deployments WHERE id=?", dep_id)
        status = "cancelled" if (self.cancels.get(dep_id) and self.cancels[dep_id].is_set()) else "failed"
        msg = security.redact(msg, secrets_)
        self.log(dep_id, ("Cancelled. " if status == "cancelled" else "Deploy failed: ") + msg, "err", secrets_)
        self.db.x("UPDATE deployments SET status=?, error=?, finished_at=? WHERE id=?", status, msg[:2000], time.time(), dep_id)
        app = self.db.one("SELECT * FROM apps WHERE id=?", cur["app_id"])
        if app and jload(app["build"], {}).get("moved_from"):
            failed_sid = app["server_id"]
            self._finish_move(app, lambda line, stream="sys": self.log(dep_id, line, stream, secrets_), False)
            d0 = self.db.one("SELECT container FROM deployments WHERE id=?", dep_id)
            if d0 and d0["container"]:
                try:
                    self.executor(failed_sid).run([self.docker, "rm", "-f", d0["container"]], timeout=60)
                except Exception:  # noqa: BLE001
                    pass
            app = self.db.one("SELECT * FROM apps WHERE id=?", cur["app_id"])
        if self.notifier and app and status == "failed":
            note = " The previous version is still live." if app["current_deploy"] else ""
            self.notifier.emit("deploy.failed", f"Deploy of {app['name']} failed", f"{msg[:600]}{note}\nOpen it in Ship and press the build doctor for a fix.")
        if app and not app["current_deploy"]:
            self.db.x("UPDATE apps SET status='failed', updated_at=? WHERE id=?", time.time(), app["id"])
        elif app and app["status"] == "deploying":
            self.db.x("UPDATE apps SET status='live', updated_at=? WHERE id=?", time.time(), app["id"])
        # a failed container from this deploy is removed so it can't hold the name or the port
        d = self.db.one("SELECT container FROM deployments WHERE id=?", dep_id)
        if d and d["container"] and app and app["kind"] not in STATEFUL:
            try:
                self.executor(app["server_id"]).run([self.docker, "rm", "-f", d["container"]], timeout=60)
            except Exception:  # noqa: BLE001
                pass

    def _check_cancel(self, dep_id: int) -> None:
        ev = self.cancels.get(dep_id)
        if ev and ev.is_set():
            raise DeployFailed("Stopped by you.")

    def _run(self, dep_id: int, secrets_: list[str]) -> None:
        dep = self.db.one("SELECT * FROM deployments WHERE id=?", dep_id)
        app = self.db.one("SELECT * FROM apps WHERE id=?", dep["app_id"])
        src, build = jload(app["source"], {}), jload(app["build"], {})
        ex = self.executor(app["server_id"])
        L = lambda line, stream="out": self.log(dep_id, line, stream, secrets_)  # noqa: E731
        now = time.time()
        self.db.x("UPDATE deployments SET status='building', started_at=? WHERE id=?", now, dep_id)
        self.db.x("UPDATE apps SET status=?, updated_at=? WHERE id=?",
                  "deploying" if app["current_deploy"] else "building", now, app["id"])
        L(f"Deploy #{dep_id} of {app['name']} on {ex.label} ({dep['trigger']})", "sys")
        proxy.ensure(ex, self.s.proxy_image, self.s.proxy_http_port, self.s.proxy_https_port, self.docker)

        image = ""
        stack = None
        compose_mode = self.is_compose(app)
        web = None
        want_sha = ""
        prev = None
        if dep["rollback_of"]:
            prev = self.db.one("SELECT image, commit_sha, commit_msg, stack FROM deployments WHERE id=?", dep["rollback_of"])
            if not prev:
                raise DeployFailed("That deploy no longer exists.")
            image_ok = (not compose_mode and prev["image"] and str(prev["image"]).startswith("rdeploy/")
                        and ex.run([self.docker, "image", "inspect", prev["image"]]).ok) or \
                       (not compose_mode and app["kind"] != "git" and prev["image"])
            if not image_ok:
                if app["kind"] != "git" or not re.fullmatch(r"[0-9a-f]{7,40}", prev["commit_sha"] or ""):
                    raise DeployFailed("That deploy has no saved image or commit to go back to.")
                want_sha = prev["commit_sha"]
                L(f"Going back to deploy #{dep['rollback_of']} by rebuilding its commit {want_sha[:8]}"
                  + (" (Compose projects rebuild the saved commit)." if compose_mode else " (its image was cleaned up)."), "sys")
        if dep["rollback_of"] and not want_sha:
            image = prev["image"]
            self.db.x("UPDATE deployments SET commit_sha=?, commit_msg=?, stack=? WHERE id=?", prev["commit_sha"],
                      prev["commit_msg"], prev["stack"], dep_id)
            L(f"Rolling back to the image of deploy #{dep['rollback_of']} ({image}).", "sys")
        elif app["kind"] == "git":
            sub_ = security.subdir(src.get("subdir", ""))
            work = f"{ex.work_root}/builds/{app['name']}/{dep_id}"
            self._clone(dep_id, app, src, ex, L, work, want_sha)
            ctx = f"{work}/{sub_}" if sub_ else work
            files = self._files(ex, ctx)
            if (not compose_mode and not build.get("mode") and not build.get("dockerfile_override")
                    and not files.exists("Dockerfile") and compose.find_file(files)
                    and not detect.detect(files).found):
                L("Found a Docker Compose file and no other way to build, so this deploys as a Compose project.", "sys")
                build["mode"] = "compose"
                app["build"] = json.dumps(build)
                self.db.x("UPDATE apps SET build=? WHERE id=?", app["build"], app["id"])
                compose_mode = True
            if compose_mode:
                web = self._compose_up(dep_id, app, src, build, ex, L, work, ctx, files)
            else:
                image, stack = self._build_git(dep_id, app, src, build, ex, L, work, ctx, files)
        else:
            image = security.image(src.get("image", ""))
            L(f"Pulling {image}", "sys")
            rc = ex.stream([self.docker, "pull", image], L, self.cancels.get(dep_id), timeout=1800)
            if rc != 0:
                raise DeployFailed(f"Couldn't pull {image}. Check the name and tag, and whether the registry needs a login.")
        self._check_cancel(dep_id)
        if compose_mode:
            container, port = web
            self.db.x("UPDATE deployments SET status='starting', container=? WHERE id=?", container, dep_id)
            if container:
                self._wait_healthy(dep_id, app, container, port, ex, L, build)
            else:
                time.sleep(5)
            self._compose_check(app, ex, L)
            self._go_live(dep_id, dep, app, container, None, ex, L, now)
            return
        self.db.x("UPDATE deployments SET status='starting', image=? WHERE id=?", image, dep_id)

        port = app["port"] or (stack.port if stack else None)
        if stack and stack.port and not app["port"]:
            self.db.x("UPDATE apps SET port=? WHERE id=?", stack.port, app["id"])
            app["port"] = stack.port
        container = f"rd-{app['name']}" if app["kind"] in STATEFUL else f"rd-{app['name']}-{dep_id}"
        self.db.x("UPDATE deployments SET container=? WHERE id=?", container, dep_id)
        old = self.container_of(app) if (app["current_deploy"] or app["kind"] in STATEFUL) and \
            not jload(app["build"], {}).get("moved_from") else None
        if app["kind"] in STATEFUL:
            L("Replacing the running container (stateful services restart in place; data stays in its volume).", "sys")
            ex.run([self.docker, "stop", "-t", "20", container], timeout=60)
            ex.run([self.docker, "rm", "-f", container], timeout=60)
            old = None
        self._start_container(dep_id, app, src, image, container, port, ex, L)
        self._wait_healthy(dep_id, app, container, port, ex, L, build)
        self._go_live(dep_id, dep, app, container, old, ex, L, now)

    def move(self, app: dict, server_id: int, user_id=None) -> int:
        """Moves a stateless app (Git, image or Compose without data) to another server, without downtime for its users
        once DNS points at the new server. The old copy keeps running until the new one answers."""
        if app["kind"] in STATEFUL:
            raise DeployFailed("Databases and other services with data move by backup: back up here, install it on the new "
                               "server, then restore the backup there.")
        if int(server_id) == int(app["server_id"]):
            raise DeployFailed("The app is already on that server.")
        srv = self.db.one("SELECT * FROM servers WHERE id=?", server_id)
        if not srv or srv["status"] != "online":
            raise DeployFailed("That server isn't online. Check it on the Servers page first.")
        if self.db.one(f"SELECT 1 FROM deployments WHERE app_id=? AND status IN {ACTIVE}", app["id"]):
            raise DeployFailed("Wait for the running deploy to finish first.")
        build = jload(app["build"], {})
        if jload(app["volumes"], []):
            raise DeployFailed("This app keeps data in volumes. Back them up, then move it, or remove the volumes first.")
        build["moved_from"] = {"server_id": app["server_id"], "deploy": app["current_deploy"]}
        self.db.x("UPDATE apps SET server_id=?, build=?, updated_at=? WHERE id=?", int(server_id), json.dumps(build), time.time(), app["id"])
        return self.queue(app["id"], f"move to {srv['name']}", user_id)

    def _finish_move(self, app: dict, L, ok: bool) -> None:
        build = jload(self.db.one("SELECT build FROM apps WHERE id=?", app["id"])["build"], {})
        mv = build.pop("moved_from", None)
        if not mv:
            return
        old_sid = int(mv["server_id"])
        if not ok:  # the new server couldn't run it: the app stays where it was, still running
            self.db.x("UPDATE apps SET server_id=?, build=? WHERE id=?", old_sid, json.dumps(build), app["id"])
            L("The move was cancelled, so the app stays on its old server, where it is still running.", "sys")
            return
        self.db.x("UPDATE apps SET build=? WHERE id=?", json.dumps(build), app["id"])
        try:
            oex = self.executor(old_sid)
            if self.is_compose(app):
                oex.run(self.compose_cmd(app, "down", "--remove-orphans"), timeout=300)
            else:
                prev = self.db.one("SELECT container FROM deployments WHERE id=?", mv.get("deploy")) if mv.get("deploy") else None
                if prev and prev["container"]:
                    oex.run([self.docker, "stop", "-t", "15", prev["container"]], timeout=60)
                    oex.run([self.docker, "rm", "-f", prev["container"]], timeout=60)
            self.sync_proxy(old_sid)
            L("The copy on the old server was stopped. Point the domain's DNS at the new server's address.", "sys")
        except Exception as e:  # noqa: BLE001
            L(f"Couldn't stop the copy on the old server: {str(e)[:200]}. Stop it there by hand.", "sys")
        self.db.audit(None, "app.moved", app["name"], f"from server {old_sid} to {app['server_id']}")

    def _go_live(self, dep_id, dep, app, container, old, ex, L, now):
        """Switches traffic to the new version, then retires the old one."""
        finished = time.time()
        self.db.x("UPDATE deployments SET status='live', finished_at=? WHERE id=?", finished, dep_id)
        self.db.x("UPDATE deployments SET status='replaced' WHERE app_id=? AND status='live' AND id<>?", app["id"], dep_id)
        self.db.x("UPDATE apps SET current_deploy=?, status='live', updated_at=? WHERE id=?", dep_id, finished, app["id"])
        if self.db.one("SELECT 1 FROM domains WHERE app_id=?", app["id"]) or old:
            ok, out = self.sync_proxy(app["server_id"])
            L("Traffic switched to the new version." if ok else f"Proxy update failed: {out[-300:]}", "sys")
        if old and old != container:
            time.sleep(2)
            ex.run([self.docker, "stop", "-t", "15", old], timeout=60)
            ex.run([self.docker, "rm", "-f", old], timeout=60)
            L(f"Old version {old} stopped.", "sys")
        self._prune_images(app, ex)
        self._finish_move(app, L, True)
        L(f"Live in {int(finished - now)}s.", "sys")
        self.db.audit(dep["user_id"], "deploy.live", f"app:{app['name']}", f"deploy #{dep_id}")
        if self.notifier:
            what = (dep.get("commit_msg") or "") if dep.get("commit_msg") else ""
            self.notifier.emit("deploy.live", f"{app['name']} is live", f"Deploy #{dep_id} ({dep['trigger']}) went live in {int(finished - now)}s. {what}".strip())

    def _clone(self, dep_id, app, src, ex, L, work, want_sha: str = ""):
        repo = security.repo_url(src.get("repo", ""), self.s.allow_local_repos)
        br = security.branch(src.get("branch") or "main")
        ex.remove(work)
        ex.mkdir(os.path.dirname(work))
        args = ["git"]
        cred_file = None
        token = self.box.dec(app["git_token"]) if app["git_token"] else ""
        if token:
            import base64
            cred_file = f"{ex.work_root}/builds/{app['name']}/.cred-{dep_id}"
            basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            ex.write_file(cred_file, f"[http]\n\textraHeader = Authorization: Basic {basic}\n", 0o600)
            args += ["-c", f"include.path={cred_file}"]
        L(f"Cloning {repo} ({br})", "sys")
        try:
            for attempt in (1, 2):
                rc = ex.stream(args + ["clone", "--depth", "1", "--single-branch", "--branch", br, "--", repo, work], L,
                               self.cancels.get(dep_id), timeout=600)
                if rc == 0 or attempt == 2:
                    break
                self._check_cancel(dep_id)
                L("Clone failed, trying once more.", "sys")
                ex.remove(work)
                time.sleep(3)
            if rc == 0 and want_sha:
                head = ex.run(["git", "-C", work, "rev-parse", "HEAD"]).out.strip()
                if not head.startswith(want_sha):
                    L(f"Fetching the saved commit {want_sha[:8]}", "sys")
                    git = ["git", "-C", work] + args[1:]
                    got = ex.run(git + ["fetch", "--depth", "1", "origin", want_sha], timeout=600).ok
                    if not got:  # some hosts only serve commits reachable from a branch: fetch the branch history
                        got = ex.run(git + ["fetch", "--unshallow", "origin", br], timeout=900).ok
                    if not got or not ex.run(["git", "-C", work, "checkout", "-q", "--detach", want_sha]).ok:
                        raise DeployFailed(f"Commit {want_sha[:8]} is no longer in the repository, so that version can't be rebuilt.")
        finally:
            if cred_file:
                ex.remove(cred_file)
        if rc != 0:
            raise DeployFailed("Couldn't clone the repository. Check the address and branch; private repos need an access token.")
        info = ex.run(["git", "-C", work, "log", "-1", "--format=%H%x1f%s"]).out.strip().split("\x1f")
        sha, msg = (info + ["", ""])[:2]
        self.db.x("UPDATE deployments SET commit_sha=?, commit_msg=? WHERE id=?", sha[:40], msg[:300], dep_id)
        L(f"Commit {sha[:8]}: {msg[:120]}", "sys")

    def _files(self, ex, ctx):
        return detect.DirFiles(ctx) if isinstance(ex, LocalExecutor) else RemoteFiles(ex, ctx)

    def _scan_env(self, dep_id, app, files, L) -> dict:
        try:
            env_used = detect.scan_env(files)["names"]
        except Exception:  # noqa: BLE001
            env_used = []
        have = set(self._env_pairs(app["id"]).keys())
        missing = [n for n in env_used if n not in have]
        if missing:
            L("Your code reads these variables, which aren't set here: " + ", ".join(missing[:20]) +
              (". Add them under Environment if the app needs them." if len(missing) <= 20 else ", and more."), "sys")
        return {"env_used": env_used, "missing_env": missing}

    def _build_git(self, dep_id, app, src, build, ex, L, work=None, ctx=None, files=None):
        if work is None:
            sub_ = security.subdir(src.get("subdir", ""))
            work = f"{ex.work_root}/builds/{app['name']}/{dep_id}"
            self._clone(dep_id, app, src, ex, L, work)
            ctx = f"{work}/{sub_}" if sub_ else work
            files = self._files(ex, ctx)
        override = build.get("dockerfile_override")
        if override:
            stack = detect.Stack("custom", "Custom Dockerfile (saved in Ship)", "docker",
                                 detect._expose(override), override, "Dockerfile.rdeploy")
        else:
            stack = detect.detect(files)
        sd = stack.dict()
        sd.update(self._scan_env(dep_id, app, files, L))
        self.db.x("UPDATE deployments SET stack=? WHERE id=?", json.dumps(sd), dep_id)
        L(f"Detected: {stack.label}" + (f", port {stack.port}" if stack.port else ""), "sys")
        for n in stack.notes:
            L(n, "sys")
        if not stack.found:
            raise DeployFailed(stack.notes[0] if stack.notes else "Couldn't work out how to build this app.")
        dockerfile = f"{ctx}/Dockerfile"
        if stack.dockerfile:
            dockerfile = f"{ctx}/Dockerfile.rdeploy"
            ex.write_file(dockerfile, stack.dockerfile, 0o644)
            if not files.exists(".dockerignore"):
                ex.write_file(f"{ctx}/.dockerignore", detect.DOCKERIGNORE, 0o644)
        image = f"rdeploy/{app['name']}:{dep_id}"
        cmd = [self.docker, "build", "--pull", "-t", image, "-f", dockerfile,
               "--label", f"rdeploy.app={app['name']}", "--label", f"rdeploy.deploy={dep_id}"]
        for k, v in self._env_pairs(app["id"], build=True).items():
            cmd += ["--build-arg", f"{k}={v}"]
        if build.get("target"):
            cmd += ["--target", re.sub(r"[^A-Za-z0-9_.-]", "", build["target"])[:60]]
        cmd.append(ctx)
        L("Building the image", "sys")
        self._check_cancel(dep_id)
        rc = ex.stream(cmd, L, self.cancels.get(dep_id), timeout=int(build.get("build_timeout") or 1800))
        ex.remove(work)
        self._check_cancel(dep_id)
        if rc != 0:
            raise DeployFailed("The image build failed. The AI Doctor can read the log and suggest a fix.")
        return image, stack

    def _compose_up(self, dep_id, app, src, build, ex, L, work, ctx, files):
        """Runs the repo's Docker Compose project. Returns the web container (or None) and its port."""
        cfile = compose.find_file(files, build.get("compose_file", ""))
        if not cfile:
            raise DeployFailed("No compose file found (compose.yaml or docker-compose.yml)."
                               if not build.get("compose_file") else f"{build['compose_file']} isn't in the repository.")
        text = files.read(cfile)
        try:
            plan = compose.plan(text, app["name"], web=build.get("web_service", ""), port=app["port"],
                                allow_host_mounts=self.s.allow_host_mounts, network=proxy.NETWORK)
        except compose.ComposeError as e:
            raise DeployFailed(str(e)) from None
        sd = {"key": "compose", "label": f"Docker Compose ({len(plan.services)} services)", "language": "docker",
              "port": plan.port, "notes": plan.notes, "found": True, "compose": plan.dict(), "compose_file": cfile}
        sd.update(self._scan_env(dep_id, app, files, L))
        self.db.x("UPDATE deployments SET stack=? WHERE id=?", json.dumps(sd), dep_id)
        L(f"Docker Compose project from {cfile}: " + ", ".join(plan.services) +
          (f". Web service: {plan.web}" + (f" on port {plan.port}" if plan.port else "") if plan.web else ""), "sys")
        for n in plan.notes:
            L(n, "sys")
        # the project folder stays (compose needs it for relative mounts and later restarts); older ones go
        base = f"{self.stacks_root(ex)}/{app['name']}"
        live = f"{base}/{dep_id}"
        ex.mkdir(base)
        ex.remove(live)
        r = ex.run(["cp", "-a", "--", ctx, live], timeout=300)
        ex.remove(work)
        if not r.ok:
            raise DeployFailed("Couldn't prepare the project folder: " + r.out[-200:])
        ex.remove(f"{live}/.git")
        cpath = f"{live}/{os.path.dirname(cfile)}".rstrip("/") + "/compose.rdeploy.yml"
        ex.write_file(cpath, plan.text, 0o644)
        envf = os.path.join(os.path.dirname(cpath), "rdeploy.env")
        env = self._env_pairs(app["id"])
        ex.write_file(envf, "".join(f"{k}={_env_q(v)}\n" for k, v in env.items()), 0o600)
        cfg = ex.run(self.compose_cmd(app, "config", "--quiet", file=cpath), timeout=60)
        if not cfg.ok:
            for ln in cfg.out.splitlines()[-15:]:
                L(ln, "err")
            raise DeployFailed("Docker Compose couldn't read the project. The lines above say why.")
        L("Building and starting the services (Compose updates them in place).", "sys")
        self._check_cancel(dep_id)
        rc = ex.stream(self.compose_cmd(app, "up", "-d", "--build", "--pull", "missing", "--remove-orphans", file=cpath), L,
                       self.cancels.get(dep_id), timeout=int(build.get("build_timeout") or 1800))
        self._check_cancel(dep_id)
        if rc != 0:
            raise DeployFailed("Docker Compose couldn't build or start the project. The AI Doctor can read the log.")
        self.db.x("UPDATE deployments SET image=? WHERE id=?", f"compose:{cfile}", dep_id)
        for old in ex.run(["ls", "-1", "--", base]).out.split():
            if old.isdigit() and int(old) != dep_id:
                ex.remove(f"{base}/{old}")
        ex.run([self.docker, "image", "prune", "-f", "--filter", f"label=rdeploy.app={app['name']}"], timeout=120)
        if plan.web and plan.port and not app["port"]:
            self.db.x("UPDATE apps SET port=? WHERE id=?", plan.port, app["id"])
            app["port"] = plan.port
        return (compose.container(app["name"], plan.web) if plan.web else None), plan.port

    def _compose_check(self, app, ex, L) -> None:
        """After the web service answers, say if any other service stopped."""
        r = ex.run(self.compose_cmd(app, "ps", "-a", "--format", "{{.Service}} {{.State}} {{.ExitCode}}"), timeout=60)
        for line in r.out.splitlines():
            p = line.split()
            if len(p) >= 3 and p[1] in ("exited", "dead") and p[2] != "0":
                L(f"Warning: service {p[0]} stopped with exit code {p[2]}. Check its logs.", "sys")

    def _start_container(self, dep_id, app, src, image, container, port, ex, L):
        res = jload(app["resources"], {})
        mem = security.memory(res.get("memory", 1024))
        cpu = security.cpus(res.get("cpus", 0))
        env = self._env_pairs(app["id"])
        if port and "PORT" not in env and app["kind"] == "git":
            env["PORT"] = str(port)
        env_file = f"{ex.work_root}/env/{container}.env"
        ex.write_file(env_file, "".join(f"{k}={v}\n" for k, v in env.items()), 0o600)
        cmd = [self.docker, "run", "-d", "--name", container, "--network", proxy.NETWORK,
               "--network-alias", f"rd-{app['name']}", "--restart", "unless-stopped", "--env-file", env_file,
               "--security-opt", "no-new-privileges", "--pids-limit", str(int(res.get("pids", 1024))),
               "--log-driver", "json-file", "--log-opt", "max-size=20m", "--log-opt", "max-file=3",
               "--label", "rdeploy.managed=app", "--label", f"rdeploy.app={app['name']}", "--label", f"rdeploy.deploy={dep_id}"]
        if mem:
            cmd += ["--memory", f"{mem}m"]
        if cpu:
            cmd += ["--cpus", str(cpu)]
        for v in jload(app["volumes"], []):
            vol = security.name(v["name"], "Volume name")
            cmd += ["-v", f"rd-{app['name']}-{vol}:{security.mount_path(v['path'])}"]
        if src.get("public_port"):
            pp = security.port(src["public_port"])
            cmd += ["-p", f"{pp}:{security.port(src.get('container_port') or port)}"]
            L(f"Warning: this service is reachable from the internet on port {pp}.", "sys")
        if src.get("user"):
            cmd += ["--user", re.sub(r"[^0-9a-z:_-]", "", str(src["user"]))[:32]]
        cmd.append(image)
        cmd += [str(a) for a in (src.get("command") or [])]
        L(f"Starting {container}", "sys")
        try:
            r = ex.run(cmd, timeout=180)
        finally:
            ex.remove(env_file)
        if not r.ok:
            for ln in r.out.splitlines()[-20:]:
                L(ln, "err")
            raise DeployFailed("Docker couldn't start the container.")

    def _wait_healthy(self, dep_id, app, container, port, ex, L, build):
        timeout = int(build.get("health_timeout") or (180 if app["kind"] in STATEFUL else 90))
        hp = security.health_path(app["health_path"] or "")
        L(f"Waiting for the app to answer" + (f" on port {port}" if port else "") + (f" at {hp}" if hp else "") + "...", "sys")
        start = time.time()
        stable_since = None
        while time.time() - start < timeout:
            self._check_cancel(dep_id)
            st = ex.run([self.docker, "inspect", "-f", "{{.State.Status}} {{.RestartCount}} {{.State.ExitCode}}", container])
            parts = (st.out.strip().split() + ["", "0", "0"])[:3]
            status, restarts, code = parts[0], int(parts[1] or 0), parts[2]
            if status in ("exited", "dead") or restarts > 1:
                self._dump_logs(ex, container, L)
                if code == "137":
                    raise DeployFailed("The app was killed, most likely for using more memory than its limit. Raise the memory limit.")
                raise DeployFailed(f"The app stopped right after starting (exit code {code}). Its last output is at the end of the log.")
            if status == "running":
                if not port:
                    stable_since = stable_since or time.time()
                    if time.time() - stable_since > 8:
                        L("Running (no web port, so no HTTP check).", "sys")
                        return
                elif app["kind"] in STATEFUL and jload(app["source"], {}).get("template") in DB_TEMPLATES:
                    if proxy.tcp_open(ex, container, port, self.docker):
                        stable_since = stable_since or time.time()
                        if time.time() - stable_since > 3:
                            L(f"Accepting connections on port {port}.", "sys")
                            return
                else:
                    code_ = proxy.probe(ex, f"{container}:{port}", hp or "/", self.docker)
                    if code_ is not None and (not hp or code_ < 400):
                        L(f"Answered with HTTP {code_}.", "sys")
                        return
            time.sleep(2)
        self._dump_logs(ex, container, L)
        raise DeployFailed(f"The app didn't answer on port {port} within {timeout}s. Check that it listens on 0.0.0.0:{port}"
                           " (the PORT variable), not only on localhost.")

    def _dump_logs(self, ex, container, L):
        r = ex.run([self.docker, "logs", "--tail", "60", container], timeout=30)
        L("--- last lines from the app ---", "sys")
        for ln in r.out.splitlines()[-60:]:
            L(ln, "app")

    def _prune_images(self, app, ex):
        keep = max(2, self.s.keep_images)
        deps = self.db.q("SELECT id, image FROM deployments WHERE app_id=? AND image LIKE 'rdeploy/%' ORDER BY id DESC", app["id"])
        for d in deps[keep:]:
            ex.run([self.docker, "rmi", d["image"]], timeout=60)

    # ---- app actions ----------------------------------------------------------------------------------------
    def action(self, app: dict, what: str) -> str:
        ex = self.executor(app["server_id"])
        if self.is_compose(app) and what in ("restart", "stop", "start"):
            if not app.get("current_deploy"):
                raise DeployFailed("This project isn't running yet. Deploy it first.")
            r = ex.run(self.compose_cmd(app, what), timeout=180)
            if not r.ok:
                raise DeployFailed(r.out[-300:] or f"Couldn't {what} the project.")
            status = "stopped" if what == "stop" else "live"
            self.db.x("UPDATE apps SET status=?, updated_at=? WHERE id=?", status, time.time(), app["id"])
            if self.db.one("SELECT 1 FROM domains WHERE app_id=?", app["id"]):
                self.sync_proxy(app["server_id"])
            return status
        cont = self.container_of(app)
        if not cont:
            raise DeployFailed("This app isn't running yet. Deploy it first.")
        if what == "restart":
            r = ex.run([self.docker, "restart", "-t", "15", cont], timeout=90)
            status = "live"
        elif what == "stop":
            r = ex.run([self.docker, "stop", "-t", "15", cont], timeout=90)
            status = "stopped"
        elif what == "start":
            r = ex.run([self.docker, "start", cont], timeout=90)
            status = "live"
        else:
            raise DeployFailed("Unknown action.")
        if not r.ok:
            raise DeployFailed(r.out[-300:] or f"Couldn't {what} the app.")
        self.db.x("UPDATE apps SET status=?, updated_at=? WHERE id=?", status, time.time(), app["id"])
        if self.db.one("SELECT 1 FROM domains WHERE app_id=?", app["id"]):
            self.sync_proxy(app["server_id"])
        return status

    def compose_services(self, app: dict) -> list[dict]:
        """Each service of a Compose project with its state, from docker compose ps."""
        r = self.executor(app["server_id"]).run(self.compose_cmd(app, "ps", "-a", "--format", "json"), timeout=60)
        out = []
        for line in r.out.splitlines():
            line = line.strip()
            if not line.startswith(("{", "[")):
                continue
            try:
                rows = json.loads(line)
            except ValueError:
                continue
            for d in rows if isinstance(rows, list) else [rows]:
                out.append({"service": d.get("Service", ""), "state": d.get("State", ""), "status": d.get("Status", ""),
                            "health": d.get("Health", ""), "exit_code": d.get("ExitCode", 0), "container": d.get("Name", "")})
        return sorted(out, key=lambda x: x["service"])

    def compose_service_action(self, app: dict, service: str, what: str) -> None:
        if what not in ("restart", "stop", "start"):
            raise DeployFailed("Unknown action.")
        if not compose.SERVICE_RE.fullmatch(service or "") or service not in {s["service"] for s in self.compose_services(app)}:
            raise DeployFailed("That service isn't part of this project.")
        r = self.executor(app["server_id"]).run(self.compose_cmd(app, what, service), timeout=180)
        if not r.ok:
            raise DeployFailed(r.out[-300:] or f"Couldn't {what} {service}.")

    def runtime_logs(self, app: dict, tail: int = 300, service: str = "") -> str:
        if self.is_compose(app):
            args = ["logs", "--no-color", "--tail", str(int(tail)), "--timestamps"]
            if service:
                if not compose.SERVICE_RE.fullmatch(service):
                    raise DeployFailed("That isn't a valid service name.")
                args.append(service)
            r = self.executor(app["server_id"]).run(self.compose_cmd(app, *args), timeout=30)
            return security.redact(r.out, self._secrets_for(app["id"]))
        cont = self.container_of(app)
        if not cont:
            return ""
        r = self.executor(app["server_id"]).run([self.docker, "logs", "--tail", str(int(tail)), "--timestamps", cont], timeout=30)
        return security.redact(r.out, self._secrets_for(app["id"]))

    def stats(self, server_id: int) -> dict:
        r = self.executor(server_id).run([self.docker, "stats", "--no-stream", "--format", "{{json .}}"], timeout=30)
        out = {}
        for line in r.out.splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            out[d.get("Name", "")] = {"cpu": d.get("CPUPerc", ""), "mem": d.get("MemUsage", ""), "mem_pct": d.get("MemPerc", ""),
                                      "net": d.get("NetIO", "")}
        return out

    def sample_metrics(self) -> int:
        """One reading of CPU and memory for every running app, kept for 7 days."""
        n = 0
        now = time.time()
        for srv in self.db.q("SELECT DISTINCT server_id FROM apps WHERE status IN ('live','deploying')"):
            try:
                st = self.stats(srv["server_id"])
            except Exception:  # noqa: BLE001
                continue
            for a in self.db.q("SELECT * FROM apps WHERE server_id=? AND status IN ('live','deploying')", srv["server_id"]):
                c = self.container_of(a)
                if not c or c not in st:
                    continue
                cpu = _pct(st[c]["cpu"])
                mem = _mb(st[c]["mem"].split("/")[0]) if st[c]["mem"] else 0.0
                lim = _mb(st[c]["mem"].split("/")[1]) if "/" in st[c]["mem"] else 0.0
                self.db.x("INSERT INTO metrics(app_id,ts,cpu,mem_mb,mem_limit_mb) VALUES(?,?,?,?,?)", a["id"], now, cpu, mem, lim)
                n += 1
        self.db.x("DELETE FROM metrics WHERE ts<?", now - 7 * 86400)
        return n

    def delete_app(self, app: dict) -> None:
        ex = self.executor(app["server_id"])
        if self.is_compose(app):
            ex.run(self.compose_cmd(app, "down", "--remove-orphans"), timeout=300)
            ex.remove(f"{self.stacks_root(ex)}/{app['name']}")
        r = ex.run([self.docker, "ps", "-aq", "--filter", f"label=rdeploy.app={app['name']}"])
        for cid in r.out.split():
            if re.fullmatch(r"[0-9a-f]{6,64}", cid):
                ex.run([self.docker, "rm", "-f", cid], timeout=60)
        with self.db.lock:
            self.db.x("DELETE FROM domains WHERE app_id=?", app["id"])
            self.db.x("DELETE FROM env WHERE app_id=?", app["id"])
            self.db.x("DELETE FROM apps WHERE id=?", app["id"])
        self.sync_proxy(app["server_id"])
        imgs = ex.run([self.docker, "images", "-q", f"rdeploy/{app['name']}"]).out.split()
        for i in imgs:
            if re.fullmatch(r"[0-9a-f]{6,64}", i):
                ex.run([self.docker, "rmi", "-f", i], timeout=60)


def _pct(v: str) -> float:
    try:
        return round(float(str(v).strip().rstrip("%")), 2)
    except ValueError:
        return 0.0


def _mb(v: str) -> float:
    m = re.match(r"\s*([\d.]+)\s*([KMGT]?i?B)", str(v))
    if not m:
        return 0.0
    mult = {"B": 1 / 1048576, "KiB": 1 / 1024, "KB": 1 / 1000, "MiB": 1, "MB": 0.954, "GiB": 1024, "GB": 953.7, "TiB": 1048576, "TB": 953674}
    return round(float(m.group(1)) * mult.get(m.group(2), 1), 1)


def _env_q(v: str) -> str:
    """A value for a compose env file: quoted when it holds spaces, quotes or a dollar sign."""
    if re.fullmatch(r"[A-Za-z0-9_./:@%+,-]*", v):
        return v
    if "'" not in v and "\n" not in v:
        return "'" + v + "'"  # single quotes: taken literally, no $ expansion
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("$", "$$") + '"'
