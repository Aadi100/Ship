"""Backups: logical dumps for databases, compressed archives for app volumes, on a schedule, with restore.

Backups are written on the server the app runs on, under <work root>/backups/<app>/. Every command is a fixed script
from the table below plus validated names passed as separate arguments; passwords are read from the database
container's own environment, so they never appear on the host's command line.
"""
from __future__ import annotations

import json
import re
import threading
import time

from . import security
from .db import jload

DUMP = {
    "postgres": ('pg_dumpall -U "$POSTGRES_USER"', 'psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=0', "sql"),
    "mysql": ('mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --all-databases --single-transaction --routines --events 2>/dev/null',
              'mysql -uroot -p"$MYSQL_ROOT_PASSWORD"', "sql"),
    "mariadb": ('mariadb-dump -uroot -p"$MARIADB_ROOT_PASSWORD" --all-databases --single-transaction --routines --events',
                'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD"', "sql"),
    "mongodb": ('mongodump --archive --quiet --username "$MONGO_INITDB_ROOT_USERNAME" --password "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin',
                'mongorestore --archive --drop --quiet --username "$MONGO_INITDB_ROOT_USERNAME" --password "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin', "archive"),
    "redis": ('redis-cli -a "$REDIS_PASSWORD" --no-auth-warning --rdb /tmp/rd-backup.rdb >/dev/null && cat /tmp/rd-backup.rdb && rm -f /tmp/rd-backup.rdb', None, "rdb"),
    "valkey": ('valkey-cli -a "$VALKEY_PASSWORD" --no-auth-warning --rdb /tmp/rd-backup.rdb >/dev/null && cat /tmp/rd-backup.rdb && rm -f /tmp/rd-backup.rdb', None, "rdb"),
}
FILE_RE = re.compile(r"^[a-z0-9-]+-\d{8}-\d{6}-(db|vol-[a-z0-9-]+)\.[a-z]+\.gz$")
HELPER = "alpine:3.20"


def kind_of(app: dict) -> str:
    src = jload(app["source"], {})
    if src.get("template") in DUMP:
        return "db"
    return "volumes" if jload(app["volumes"], []) else "none"


class Backups:
    def __init__(self, engine):
        self.e = engine
        self.db = engine.db
        self.docker = engine.docker
        self._stop = threading.Event()

    def folder(self, ex, app) -> str:
        return f"{ex.work_root}/backups/{app['name']}"

    def run(self, app: dict, user_id=None, reason="manual") -> dict:
        ex = self.e.executor(app["server_id"])
        kind = kind_of(app)
        if kind == "none":
            raise security.Invalid("This app has no database or stored data to back up. Your code lives in Git.")
        cont = f"rd-{app['name']}" if app["kind"] in ("service", "database") else self.e.container_of(app)
        if not cont:
            raise security.Invalid("Deploy the app first.")
        folder = self.folder(ex, app)
        ex.mkdir(folder)
        ex.run(["chmod", "700", folder])
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        made = []
        if kind == "db":
            tpl = jload(app["source"], {})["template"]
            script, _, ext = DUMP[tpl]
            path = f"{folder}/{app['name']}-{stamp}-db.{ext}.gz"
            r = ex.run(["sh", "-c", 'umask 077; docker exec "$1" sh -c "$2" > "$3.tmp" && gzip -c "$3.tmp" > "$3"; rc=$?; rm -f "$3.tmp"; exit $rc',
                        "_", cont, script, path], timeout=3600)
            if not r.ok:
                ex.remove(path)
                raise security.Invalid("The backup failed: " + security.redact(r.out[-300:]))
            made.append(path)
        else:
            for v in jload(app["volumes"], []):
                vol = f"rd-{app['name']}-{security.name(v['name'], 'Volume')}"
                path = f"{folder}/{app['name']}-{stamp}-vol-{v['name']}.tar.gz"
                r = ex.run(["sh", "-c", 'umask 077; docker run --rm -v "$1:/v:ro" "$2" tar czf - -C /v . > "$3"', "_", vol, HELPER, path], timeout=3600)
                if not r.ok:
                    ex.remove(path)
                    raise security.Invalid("The backup failed: " + security.redact(r.out[-300:]))
                made.append(path)
        self._prune(ex, app)
        self.db.audit(user_id, "backup.made", app["name"], reason)
        copied = []
        cfg = self.db.setting("offsite") or {}
        if cfg.get("enabled"):
            from . import offsite
            for pth in made:
                try:
                    copied.append(offsite.upload(cfg, self.e.box, ex, pth, app["name"]))
                except Exception as e:  # noqa: BLE001
                    self.db.audit(user_id, "backup.offsite_failed", app["name"], str(e)[:300])
                    if self.e.notifier:
                        self.e.notifier.emit("backup.failed", f"Copying the {app['name']} backup off the server failed", str(e)[:400])
            if copied:
                self.db.audit(user_id, "backup.offsite", app["name"], f"{len(copied)} file(s) copied")
        b = jload(app["build"], {})
        b.setdefault("backup", {})["last"] = time.time()
        self.db.x("UPDATE apps SET build=? WHERE id=?", json.dumps(b), app["id"])
        return {"files": [p.rsplit("/", 1)[1] for p in made], "offsite": len(copied)}

    def list(self, app: dict) -> list[dict]:
        ex = self.e.executor(app["server_id"])
        r = ex.run(["find", self.folder(ex, app), "-maxdepth", "1", "-type", "f", "-name", "*.gz", "-printf", "%f %s %T@\\n"])
        out = []
        for line in r.out.splitlines():
            parts = line.split()
            if len(parts) == 3 and FILE_RE.fullmatch(parts[0]):
                out.append({"file": parts[0], "size": int(parts[1]), "ts": float(parts[2])})
        return sorted(out, key=lambda x: -x["ts"])

    def _prune(self, ex, app):
        keep = int(jload(app["build"], {}).get("backup", {}).get("keep", 7))
        files = self.list(app)
        groups: dict[str, list] = {}
        for f in files:
            groups.setdefault(re.sub(r"-\d{8}-\d{6}-", "-", f["file"]), []).append(f)
        for fs in groups.values():
            for f in fs[max(1, keep):]:
                ex.remove(f"{self.folder(ex, app)}/{f['file']}")

    def path(self, app: dict, file: str) -> str:
        if not FILE_RE.fullmatch(file or "") or not file.startswith(app["name"] + "-"):
            raise security.Invalid("No such backup.")
        ex = self.e.executor(app["server_id"])
        return f"{self.folder(ex, app)}/{file}"

    def stream(self, app: dict, file: str):
        import subprocess
        ex = self.e.executor(app["server_id"])
        p = subprocess.Popen(ex.argv(["cat", "--", self.path(app, file)]), stdout=subprocess.PIPE, cwd=ex.cwd())
        assert p.stdout
        while True:
            chunk = p.stdout.read(65536)
            if not chunk:
                break
            yield chunk
        p.wait()

    def restore(self, app: dict, file: str, user_id=None) -> str:
        ex = self.e.executor(app["server_id"])
        path = self.path(app, file)
        cont = f"rd-{app['name']}"
        if "-db." in file:
            tpl = jload(app["source"], {}).get("template")
            _, script, _ = DUMP.get(tpl, (None, None, None))
            if not script:
                raise security.Invalid("Restoring this kind of database isn't automatic yet. Copy the file back by hand.")
            r = ex.run(["sh", "-c", 'gunzip -c "$3" | docker exec -i "$1" sh -c "$2"', "_", cont, script, path], timeout=3600)
            if not r.ok:
                raise security.Invalid("The restore reported errors: " + security.redact(r.out[-300:]))
        else:
            m = re.search(r"-vol-([a-z0-9-]+)\.tar\.gz$", file)
            vol = f"rd-{app['name']}-{m.group(1)}"
            target = self.e.container_of(app)
            if target:
                ex.run([self.docker, "stop", "-t", "20", target], timeout=60)
            r = ex.run(["sh", "-c", 'docker run --rm -i -v "$1:/v" "$2" sh -c "find /v -mindepth 1 -delete && tar xzf - -C /v" < "$3"',
                        "_", vol, HELPER, path], timeout=3600)
            if target:
                ex.run([self.docker, "start", target], timeout=60)
            if not r.ok:
                raise security.Invalid("The restore failed: " + r.out[-300:])
        self.db.audit(user_id, "backup.restored", app["name"], file)
        return "Restored."

    # ---- schedule ------------------------------------------------------------------------------------------
    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="backups").start()

    def _loop(self):
        while not self._stop.wait(300):
            for app in self.db.q("SELECT * FROM apps WHERE status IN ('live','stopped')"):
                b = jload(app["build"], {}).get("backup") or {}
                if not b.get("enabled"):
                    continue
                if time.time() - float(b.get("last") or 0) >= float(b.get("every_hours", 24)) * 3600:
                    try:
                        self.run(app, None, "scheduled")
                    except Exception as e:  # noqa: BLE001
                        self.db.audit(None, "backup.failed", app["name"], str(e)[:300])
                        if self.e.notifier:
                            self.e.notifier.emit("backup.failed", f"Backup of {app['name']} failed", str(e)[:500])
