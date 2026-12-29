"""PostgreSQL storage. One connection per thread (autocommit), so the deploy workers and the web server never share a transaction."""
from __future__ import annotations

import json
import re
import threading
import time

import psycopg
from psycopg.rows import dict_row

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id BIGSERIAL PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL, pw_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'developer', totp_secret TEXT, totp_on INTEGER NOT NULL DEFAULT 0,
  created_at DOUBLE PRECISION NOT NULL, last_login DOUBLE PRECISION);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, csrf TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
  expires_at DOUBLE PRECISION NOT NULL, ip TEXT, ua TEXT, mfa_ok INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS servers (
  id BIGSERIAL PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, host TEXT, port INTEGER, "user" TEXT,
  key_enc TEXT, host_key TEXT, public_ip TEXT, status TEXT NOT NULL DEFAULT 'unknown', info TEXT,
  created_at DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS projects (id BIGSERIAL PRIMARY KEY, name TEXT UNIQUE NOT NULL, created_at DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS apps (
  id BIGSERIAL PRIMARY KEY, project_id INTEGER NOT NULL, server_id INTEGER NOT NULL, name TEXT UNIQUE NOT NULL,
  kind TEXT NOT NULL, source TEXT NOT NULL, build TEXT NOT NULL DEFAULT '{}', port INTEGER, health_path TEXT,
  resources TEXT NOT NULL DEFAULT '{}', volumes TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'new',
  current_deploy INTEGER, webhook_secret TEXT, auto_deploy INTEGER NOT NULL DEFAULT 1, git_token TEXT,
  created_at DOUBLE PRECISION NOT NULL, updated_at DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS env (
  app_id INTEGER NOT NULL, key TEXT NOT NULL, value_enc TEXT NOT NULL, secret INTEGER NOT NULL DEFAULT 1,
  build INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (app_id, key));
CREATE TABLE IF NOT EXISTS domains (
  id BIGSERIAL PRIMARY KEY, app_id INTEGER NOT NULL, host TEXT UNIQUE NOT NULL, https INTEGER NOT NULL DEFAULT 1,
  created_at DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS deployments (
  id BIGSERIAL PRIMARY KEY, app_id INTEGER NOT NULL, status TEXT NOT NULL, trigger TEXT NOT NULL, commit_sha TEXT,
  commit_msg TEXT, image TEXT, container TEXT, stack TEXT, error TEXT, diagnosis TEXT, rollback_of INTEGER,
  created_at DOUBLE PRECISION NOT NULL, started_at DOUBLE PRECISION, finished_at DOUBLE PRECISION, user_id INTEGER);
CREATE TABLE IF NOT EXISTS logs (
  deploy_id INTEGER NOT NULL, seq INTEGER NOT NULL, ts DOUBLE PRECISION NOT NULL, stream TEXT NOT NULL, line TEXT NOT NULL,
  PRIMARY KEY (deploy_id, seq));
CREATE TABLE IF NOT EXISTS audit (
  id BIGSERIAL PRIMARY KEY, ts DOUBLE PRECISION NOT NULL, user_id INTEGER, action TEXT NOT NULL, target TEXT, detail TEXT, ip TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS login_attempts (key TEXT NOT NULL, ts DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS ai_usage (id BIGSERIAL PRIMARY KEY, ts DOUBLE PRECISION NOT NULL, feature TEXT, tokens_in INTEGER,
  tokens_out INTEGER, cost DOUBLE PRECISION);
CREATE TABLE IF NOT EXISTS metrics (app_id INTEGER NOT NULL, ts DOUBLE PRECISION NOT NULL, cpu DOUBLE PRECISION, mem_mb DOUBLE PRECISION, mem_limit_mb DOUBLE PRECISION);
CREATE INDEX IF NOT EXISTS metrics_app ON metrics(app_id, ts);
CREATE INDEX IF NOT EXISTS deploy_app ON deployments(app_id, id);
CREATE INDEX IF NOT EXISTS audit_ts ON audit(ts);
"""


# Tables whose primary key is not a single "id" column: x() has nothing to return for them.
NO_ID = {"env", "logs", "settings", "sessions", "login_attempts", "metrics"}
_INSERT = re.compile(r"^\s*INSERT\s+INTO\s+(\w+)", re.I)


def _sql(sql: str) -> str:
    """Callers write `?` placeholders; psycopg wants %s (and a literal % must be doubled)."""
    return sql.replace("%", "%%").replace("?", "%s")


class DB:
    def __init__(self, url: str):
        if not url:
            raise RuntimeError("No database configured. Set RDEPLOY_DATABASE_URL, e.g. postgresql://user:pass@host:5432/ship")
        self.url = url
        self._local = threading.local()
        self.lock = threading.RLock()
        self.script(SCHEMA)

    def conn(self) -> psycopg.Connection:
        c = getattr(self._local, "c", None)
        if c is None or c.closed or c.broken:
            c = psycopg.connect(self.url, autocommit=True, row_factory=dict_row, connect_timeout=15)
            self._local.c = c
        return c

    def script(self, sql: str) -> None:
        """Run several statements that take no parameters. Serialised so two starting workers can't race on CREATE."""
        with self.lock:
            c = self.conn()
            c.execute("SELECT pg_advisory_lock(7461001)")
            try:
                c.execute(sql)
            finally:
                c.execute("SELECT pg_advisory_unlock(7461001)")

    def q(self, sql: str, *args) -> list[dict]:
        return [dict(r) for r in self.conn().execute(_sql(sql), args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        r = self.conn().execute(_sql(sql), args).fetchone()
        return dict(r) if r else None

    def x(self, sql: str, *args) -> int:
        """Run a write. For an INSERT into a table with an id column, returns the new id (else 0)."""
        m = _INSERT.match(sql)
        ret = bool(m) and m.group(1).lower() not in NO_ID and "RETURNING" not in sql.upper()
        with self.lock:
            cur = self.conn().execute(_sql(sql) + (" RETURNING id" if ret else ""), args)
            if ret:
                return cur.fetchone()["id"]
            return 0

    def setting(self, key: str, default=None):
        r = self.one("SELECT value FROM settings WHERE key=?", key)
        return json.loads(r["value"]) if r else default

    def set_setting(self, key: str, value) -> None:
        self.x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               key, json.dumps(value))

    def audit(self, user_id, action: str, target: str = "", detail: str = "", ip: str = "") -> None:
        self.x("INSERT INTO audit(ts,user_id,action,target,detail,ip) VALUES(?,?,?,?,?,?)",
               time.time(), user_id, action, target, detail[:1000], ip)


def jload(s, default=None):
    if s in (None, ""):
        return default
    try:
        return json.loads(s)
    except ValueError:
        return default
