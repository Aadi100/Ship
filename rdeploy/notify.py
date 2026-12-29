"""Alerts: tell the owner by email, on WhatsApp (their own Evolution API), Telegram or a webhook when something needs them.

Events: deploy.failed, deploy.live, app.down, app.recovered, backup.failed, disk.full. Sending happens on a background
thread with a short timeout, so an unreachable alert channel never slows a deploy down.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import smtplib
import ssl
import threading
from email.message import EmailMessage
import time
import urllib.parse
import urllib.request

from . import security
from .db import jload

EVENTS = {"deploy.failed": "A deploy failed", "deploy.live": "A deploy went live", "app.down": "An app stopped running",
          "app.recovered": "An app is running again", "app.errors": "An app answers with errors",
          "backup.failed": "A backup failed", "disk.full": "A server disk is almost full"}
DEFAULT_EVENTS = ["deploy.failed", "app.down", "app.recovered", "app.errors", "backup.failed", "disk.full"]
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}")


def _public_host(host: str) -> str:
    host = (host or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,250}", host):
        raise security.Invalid("Use the mail server's host name, like smtp.gmail.com.")
    _https_url("https://" + host)  # same private-address rules as every other alert channel
    return host


def _https_url(v: str, allow_internal_rd: bool = False) -> str:
    v = (v or "").strip().rstrip("/")
    p = urllib.parse.urlparse(v)
    host = p.hostname or ""
    if allow_internal_rd and p.scheme == "http" and re.fullmatch(r"rd-[a-z0-9-]+", host):
        return v                         # an Evolution API installed here, reached over the private network
    if p.scheme != "https" or not host:
        raise security.Invalid("Use an https:// address.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved):
        raise security.Invalid("Private addresses aren't allowed here.")
    if ip is None and (host == "localhost" or host.endswith(".internal") or host.endswith(".local")):
        raise security.Invalid("Private addresses aren't allowed here.")
    return v


def clean_config(b: dict, old: dict, box) -> dict:
    """Validates what the dashboard sends. Secrets left blank keep their stored value."""
    out = {"events": [e for e in (b.get("events") or DEFAULT_EVENTS) if e in EVENTS]}
    tg = b.get("telegram") or {}
    if tg.get("enabled"):
        tok = (tg.get("bot_token") or "").strip()
        if tok and not re.fullmatch(r"\d{5,12}:[A-Za-z0-9_-]{30,50}", tok):
            raise security.Invalid("That doesn't look like a Telegram bot token (from @BotFather).")
        chat = str(tg.get("chat_id") or "").strip()
        if not re.fullmatch(r"-?\d{3,20}|@[A-Za-z0-9_]{4,40}", chat):
            raise security.Invalid("Telegram chat id is a number (or @channel name).")
        enc = box.enc(tok) if tok else (old.get("telegram") or {}).get("bot_token_enc")
        if not enc:
            raise security.Invalid("Add the Telegram bot token.")
        out["telegram"] = {"enabled": True, "chat_id": chat, "bot_token_enc": enc}
    wa = b.get("whatsapp") or {}
    if wa.get("enabled"):
        base = _https_url(wa.get("base_url", ""), allow_internal_rd=True)
        inst = str(wa.get("instance") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", inst):
            raise security.Invalid("Evolution API instance name can use letters, digits, - and _.")
        num = re.sub(r"[\s+()-]", "", str(wa.get("number") or ""))
        if not re.fullmatch(r"\d{8,15}", num):
            raise security.Invalid("WhatsApp number: country code and number, digits only, like 923001234567.")
        key = (wa.get("api_key") or "").strip()
        enc = box.enc(key) if key else (old.get("whatsapp") or {}).get("api_key_enc")
        if not enc:
            raise security.Invalid("Add the Evolution API key.")
        out["whatsapp"] = {"enabled": True, "base_url": base, "instance": inst, "number": num, "api_key_enc": enc}
    em = b.get("email") or {}
    if em.get("enabled"):
        host = _public_host(em.get("host", ""))
        try:
            port = int(em.get("port") or 587)
        except ValueError:
            port = 0
        if port not in (25, 465, 587, 2525):
            raise security.Invalid("Mail server port is usually 587 (or 465).")
        user = str(em.get("user") or "").strip()[:200]
        frm = str(em.get("from_addr") or user).strip()
        to = [t.strip() for t in str(em.get("to") or "").replace(";", ",").split(",") if t.strip()][:5]
        if not EMAIL_RE.fullmatch(frm):
            raise security.Invalid("The From address isn't a valid email address.")
        if not to or not all(EMAIL_RE.fullmatch(t) for t in to):
            raise security.Invalid("Send to: one or more email addresses, separated by commas.")
        pw = (em.get("password") or "").strip()
        enc = box.enc(pw) if pw else (old.get("email") or {}).get("password_enc")
        if user and not enc:
            raise security.Invalid("Add the mail password (for Gmail, an app password).")
        out["email"] = {"enabled": True, "host": host, "port": port, "user": user, "from_addr": frm, "to": to, "password_enc": enc}
    wh = b.get("webhook") or {}
    if wh.get("enabled"):
        sec = (wh.get("secret") or "").strip()
        enc = box.enc(sec) if sec else (old.get("webhook") or {}).get("secret_enc")
        out["webhook"] = {"enabled": True, "url": _https_url(wh.get("url", "")), "secret_enc": enc}
    return out


def public_config(cfg: dict) -> dict:
    c = json.loads(json.dumps(cfg or {}))
    for ch, k in (("telegram", "bot_token_enc"), ("whatsapp", "api_key_enc"), ("webhook", "secret_enc"), ("email", "password_enc")):
        if ch in c:
            c[ch]["has_secret"] = bool(c[ch].pop(k, None))
    c.setdefault("events", DEFAULT_EVENTS)
    return c


class Notifier:
    def __init__(self, db, box, sender=None, mailer=None):
        self.db, self.box = db, box
        self.sender = sender or self._post
        self.mailer = mailer or self._mail
        self.sent: list[dict] = []

    def cfg(self) -> dict:
        return self.db.setting("notify", {}) or {}

    def emit(self, event: str, title: str, text: str, force: bool = False) -> None:
        cfg = self.cfg()
        if not force and event not in cfg.get("events", DEFAULT_EVENTS):
            return
        msg = f"{title}\n{text}".strip()[:3500]
        jobs = []
        tg = cfg.get("telegram")
        if tg and tg.get("enabled"):
            tok = self.box.dec(tg["bot_token_enc"])
            jobs.append(("telegram", f"https://api.telegram.org/bot{tok}/sendMessage", {"chat_id": tg["chat_id"], "text": msg,
                                                                                       "disable_web_page_preview": True}, {}))
        wa = cfg.get("whatsapp")
        if wa and wa.get("enabled"):
            jobs.append(("whatsapp", f"{wa['base_url']}/message/sendText/{wa['instance']}", {"number": wa["number"], "text": msg},
                         {"apikey": self.box.dec(wa["api_key_enc"])}))
        wh = cfg.get("webhook")
        if wh and wh.get("enabled"):
            body = {"event": event, "title": title, "text": text, "ts": int(time.time())}
            hdr = {}
            if wh.get("secret_enc"):
                raw = json.dumps(body, separators=(",", ":")).encode()
                hdr["X-Radixyn-Signature"] = "sha256=" + hmac.new(self.box.dec(wh["secret_enc"]).encode(), raw, hashlib.sha256).hexdigest()
            jobs.append(("webhook", wh["url"], body, hdr))
        for name, url, body, hdr in jobs:
            threading.Thread(target=self._safe, args=(event, name, url, body, hdr), daemon=True).start()
        em = cfg.get("email")
        if em and em.get("enabled"):
            threading.Thread(target=self._safe_mail, args=(event, em, title, text), daemon=True).start()

    def _safe_mail(self, event, em, title, text):
        try:
            self.mailer(em, f"[Ship] {title}", f"{text}\n\nSent by Ship. Change alerts in Settings > Alerts.")
            self.sent.append({"event": event, "channel": "email"})
        except Exception as e:  # noqa: BLE001
            self.db.audit(None, "alert.failed", "email", security.redact(str(e))[:300])

    def _mail(self, em: dict, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, em["from_addr"], ", ".join(em["to"])
        msg.set_content(body)
        ctx = ssl.create_default_context()
        pw = self.box.dec(em["password_enc"]) if em.get("password_enc") else ""
        if int(em["port"]) == 465:
            with smtplib.SMTP_SSL(em["host"], 465, timeout=15, context=ctx) as s:
                if em.get("user"):
                    s.login(em["user"], pw)
                s.send_message(msg)
        else:
            with smtplib.SMTP(em["host"], int(em["port"]), timeout=15) as s:
                s.starttls(context=ctx)  # never send the password in the clear
                if em.get("user"):
                    s.login(em["user"], pw)
                s.send_message(msg)

    def _safe(self, event, name, url, body, hdr):
        try:
            self.sender(url, body, hdr)
            self.sent.append({"event": event, "channel": name})
        except Exception as e:  # noqa: BLE001
            self.db.audit(None, "alert.failed", name, security.redact(str(e))[:300])

    @staticmethod
    def _post(url: str, body: dict, headers: dict) -> None:
        data = json.dumps(body, separators=(",", ":")).encode()
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "User-Agent": "radixyn-deploy", **headers})
        with urllib.request.urlopen(req, timeout=10) as r:
            r.read(2000)


class Monitor:
    """Every minute: is each live app's container still running? Every 10 minutes: is any disk almost full?"""

    def __init__(self, engine, notifier):
        self.e, self.n = engine, notifier
        self.down: set[str] = set()
        self.disk_warned: dict[int, float] = {}
        self.fails: dict[str, int] = {}
        self.erroring: set[str] = set()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="monitor").start()

    def _loop(self):
        tick = 0
        while True:
            time.sleep(60)
            tick += 1
            try:
                self.e.sample_metrics()
            except Exception:  # noqa: BLE001
                pass
            try:
                self.check_apps()
                if tick % 10 == 0:
                    self.check_disks()
            except Exception as e:  # noqa: BLE001
                self.e.db.audit(None, "monitor.error", "", str(e)[:300])

    def check_apps(self):
        by_server: dict[int, list] = {}
        for a in self.e.db.q("SELECT * FROM apps WHERE status='live'"):
            by_server.setdefault(a["server_id"], []).append(a)
        for sid, apps in by_server.items():
            ex = self.e.executor(sid)
            r = ex.run([self.e.docker, "ps", "--filter", "label=rdeploy.app", "--format", "{{.Names}} {{.Status}}"], timeout=30)
            if not r.ok:
                continue
            running = {ln.split()[0]: ln for ln in r.out.splitlines() if ln.strip()}
            for a in apps:
                cont = self.e.container_of(a)
                ok = bool(cont) and cont in running and "Restarting" not in running.get(cont, "")
                if not ok and a["name"] not in self.down:
                    self.down.add(a["name"])
                    self.e.db.audit(None, "app.down", a["name"])
                    self.n.emit("app.down", f"{a['name']} is down", "Its container isn't running. Open Ship > Logs to see why.")
                elif ok and a["name"] in self.down:
                    self.down.discard(a["name"])
                    self.n.emit("app.recovered", f"{a['name']} is back up", "Its container is running again.")
                if ok and a.get("port") and a["kind"] not in ("service", "database"):
                    self.check_http(ex, a, cont)

    def check_http(self, ex, a, cont):
        """Three failed answers in a row (5xx or no answer) count as an app that is failing its visitors."""
        from . import proxy
        code = proxy.probe(ex, f"{cont}:{a['port']}", security.health_path(a.get("health_path") or "") or "/", self.e.docker)
        bad = code is None or code >= 500
        name = a["name"]
        self.fails[name] = self.fails.get(name, 0) + 1 if bad else 0
        if self.fails[name] >= 3 and name not in self.erroring:
            self.erroring.add(name)
            what = "doesn't answer" if code is None else f"answers with HTTP {code}"
            self.e.db.audit(None, "app.errors", name, what)
            self.n.emit("app.errors", f"{name} is failing its visitors",
                        f"It {what} for the last 3 minutes, though its container is running. Open Ship > Logs, or ask the AI Doctor.")
        elif not bad and name in self.erroring:
            self.erroring.discard(name)
            self.n.emit("app.recovered", f"{name} answers normally again", f"HTTP {code}.")

    def check_disks(self):
        for srv in self.e.db.q("SELECT id, name FROM servers WHERE status='online'"):
            info = self.e.server_health(srv["id"])
            if info.get("disk_total") and info["disk_used"] / info["disk_total"] > 0.9:
                if time.time() - self.disk_warned.get(srv["id"], 0) > 86400:
                    self.disk_warned[srv["id"]] = time.time()
                    pct = round(100 * info["disk_used"] / info["disk_total"])
                    self.n.emit("disk.full", f"{srv['name']} disk is {pct}% full",
                                "Remove old images (docker image prune -a) or grow the disk before deploys start failing.")
