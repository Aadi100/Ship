"""SQLite storage. One connection per thread; WAL so the deploy workers and the web server don't block each other."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL, pw_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'developer', totp_secret TEXT, totp_on INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL, last_login REAL);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, csrf TEXT NOT NULL, created_at REAL NOT NULL,
  expires_at REAL NOT NULL, ip TEXT, ua TEXT, mfa_ok INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS servers (
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, host TEXT, port INTEGER, user TEXT,
  key_enc TEXT, host_key TEXT, public_ip TEXT, status TEXT NOT NULL DEFAULT 'unknown', info TEXT,
  created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS projects (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS apps (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, server_id INTEGER NOT NULL, name TEXT UNIQUE NOT NULL,
  kind TEXT NOT NULL, source TEXT NOT NULL, build TEXT NOT NULL DEFAULT '{}', port INTEGER, health_path TEXT,
  resources TEXT NOT NULL DEFAULT '{}', volumes TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'new',
  current_deploy INTEGER, webhook_secret TEXT, auto_deploy INTEGER NOT NULL DEFAULT 1, git_token TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS env (
  app_id INTEGER NOT NULL, key TEXT NOT NULL, value_enc TEXT NOT NULL, secret INTEGER NOT NULL DEFAULT 1,
  build INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (app_id, key));
CREATE TABLE IF NOT EXISTS domains (
  id INTEGER PRIMARY KEY, app_id INTEGER NOT NULL, host TEXT UNIQUE NOT NULL, https INTEGER NOT NULL DEFAULT 1,
  created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS deployments (
  id INTEGER PRIMARY KEY, app_id INTEGER NOT NULL, status TEXT NOT NULL, trigger TEXT NOT NULL, commit_sha TEXT,
  commit_msg TEXT, image TEXT, container TEXT, stack TEXT, error TEXT, diagnosis TEXT, rollback_of INTEGER,
  created_at REAL NOT NULL, started_at REAL, finished_at REAL, user_id INTEGER);
CREATE TABLE IF NOT EXISTS logs (
  deploy_id INTEGER NOT NULL, seq INTEGER NOT NULL, ts REAL NOT NULL, stream TEXT NOT NULL, line TEXT NOT NULL,
  PRIMARY KEY (deploy_id, seq));
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, user_id INTEGER, action TEXT NOT NULL, target TEXT, detail TEXT, ip TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS login_attempts (key TEXT NOT NULL, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS ai_usage (id INTEGER PRIMARY KEY, ts REAL NOT NULL, feature TEXT, tokens_in INTEGER,
  tokens_out INTEGER, cost REAL);
CREATE TABLE IF NOT EXISTS metrics (app_id INTEGER NOT NULL, ts REAL NOT NULL, cpu REAL, mem_mb REAL, mem_limit_mb REAL);
CREATE INDEX IF NOT EXISTS metrics_app ON metrics(app_id, ts);
CREATE INDEX IF NOT EXISTS deploy_app ON deployments(app_id, id);
CREATE INDEX IF NOT EXISTS audit_ts ON audit(ts);
"""


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._local = threading.local()
        self.lock = threading.RLock()
        with self.conn() as c:
            c.executescript(SCHEMA)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA busy_timeout=30000")
            self._local.c = c
        return c

    def q(self, sql: str, *args) -> list[dict]:
        return [dict(r) for r in self.conn().execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        r = self.conn().execute(sql, args).fetchone()
        return dict(r) if r else None

    def x(self, sql: str, *args) -> int:
        with self.lock:
            cur = self.conn().execute(sql, args)
            return cur.lastrowid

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
