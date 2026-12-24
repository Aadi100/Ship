"""Security building blocks: password hashing, sessions, 2FA codes, encrypted secrets, strict input checks.

Every value a person types that ends up in a command, a container name, a proxy config or a file path goes through
a validator here first. Commands are always built as argument lists, never as shell strings, so a value can't break
out into a command of its own (the class of bug behind Coolify's 2025-26 critical advisories).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import struct
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class Invalid(ValueError):
    """A value failed validation. The message is safe to show to the person."""


# ---- passwords ------------------------------------------------------------------------------------------------
_SCRYPT = dict(n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, **_SCRYPT)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def check_password(pw: str, stored: str) -> bool:
    try:
        _, salt, dk = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt), **_SCRYPT)
        return hmac.compare_digest(got, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


COMMON = {"password", "12345678", "123456789", "qwertyuiop", "password1", "iloveyou", "admin123", "letmein123",
          "11111111", "00000000", "welcome1", "pakistan", "1234567890", "abcd1234", "radixyn123"}


def password_problem(pw: str, email: str = "") -> str | None:
    if len(pw) < 12:
        return "Use at least 12 characters."
    if pw.lower() in COMMON or (email and email.split("@")[0].lower() in pw.lower() and len(email.split("@")[0]) > 3):
        return "That password is too easy to guess."
    if len(set(pw)) < 6:
        return "Use more different characters."
    return None


# ---- tokens ---------------------------------------------------------------------------------------------------
def new_token(n: int = 32) -> str:
    return secrets.token_urlsafe(n)


def token_hash(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()


# ---- TOTP (RFC 6238), for two-step sign-in with any authenticator app -----------------------------------------
def totp_new_secret() -> str:
    return base64.b32encode(os.urandom(20)).decode().rstrip("=")


def totp_code(secret: str, t: float | None = None, step: int = 30) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    counter = int((t if t is not None else time.time()) // step)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def totp_check(secret: str, code: str, window: int = 1) -> bool:
    code = re.sub(r"\s", "", code or "")
    if not re.fullmatch(r"\d{6}", code):
        return False
    now = time.time()
    return any(hmac.compare_digest(totp_code(secret, now + i * 30), code) for i in range(-window, window + 1))


def totp_uri(secret: str, email: str, issuer: str = "Ship") -> str:
    from urllib.parse import quote
    return f"otpauth://totp/{quote(issuer)}:{quote(email)}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"


# ---- encrypted secrets at rest ---------------------------------------------------------------------------------
class Box:
    """Encrypts env values, SSH keys, git tokens and 2FA secrets with a key kept outside the database."""

    def __init__(self, key: str | None, data_dir: Path):
        if not key:
            kf = Path(data_dir) / "secret.key"
            if kf.exists():
                key = kf.read_text().strip()
            else:
                key = Fernet.generate_key().decode()
                kf.write_text(key)
                os.chmod(kf, 0o600)
        self.f = Fernet(key.encode() if isinstance(key, str) else key)

    def enc(self, s: str) -> str:
        return self.f.encrypt(s.encode()).decode()

    def dec(self, s: str | None) -> str:
        if not s:
            return ""
        try:
            return self.f.decrypt(s.encode()).decode()
        except InvalidToken:
            raise Invalid("A stored secret can't be read with this server's key.") from None


# ---- validators -----------------------------------------------------------------------------------------------
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,38}[a-z0-9]$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
BRANCH_RE = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)[A-Za-z0-9._/-]{1,200}(?<![./])$")
HOST_LABEL = r"(?!-)[a-z0-9-]{1,63}(?<!-)"
DOMAIN_RE = re.compile(rf"^(\*\.)?({HOST_LABEL}\.)+[a-z]{{2,63}}$|^({HOST_LABEL}\.)*localhost$")
IMAGE_RE = re.compile(r"^(?:[a-z0-9.-]+(?::\d+)?/)?[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*"
                      r"(?::[A-Za-z0-9_][A-Za-z0-9._-]{0,127})?(?:@sha256:[a-f0-9]{64})?$")
REPO_RE = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d+)?(/[A-Za-z0-9._~-]+){2,6}(\.git)?/?$")
PATH_RE = re.compile(r"^(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+$")
MOUNT_RE = re.compile(r"^/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]*$")
RESERVED = {"rdeploy", "proxy", "admin", "api", "localhost", "docker", "system"}


def name(v: str, what: str = "Name") -> str:
    v = (v or "").strip().lower()
    if not NAME_RE.fullmatch(v):
        raise Invalid(f"{what} can use a-z, 0-9 and dashes, 3 to 40 characters, starting with a letter.")
    if v in RESERVED:
        raise Invalid(f"'{v}' is reserved. Pick another {what.lower()}.")
    return v


def env_key(v: str) -> str:
    if not ENV_KEY_RE.fullmatch(v or ""):
        raise Invalid(f"'{v}' isn't a valid variable name (letters, digits and _, not starting with a digit).")
    return v


def env_value(v: str) -> str:
    v = "" if v is None else str(v)
    if "\n" in v or "\r" in v or "\0" in v:
        raise Invalid("Variable values must be on one line.")
    if len(v) > 32768:
        raise Invalid("That value is too long.")
    return v


def branch(v: str) -> str:
    v = (v or "main").strip()
    if not BRANCH_RE.fullmatch(v):
        raise Invalid("That branch name isn't valid.")
    return v


def domain(v: str) -> str:
    v = (v or "").strip().lower().rstrip(".")
    v = re.sub(r"^https?://", "", v).split("/")[0]
    if len(v) > 253 or not DOMAIN_RE.fullmatch(v):
        raise Invalid(f"'{v}' isn't a valid domain.")
    return v


def image(v: str) -> str:
    v = (v or "").strip()
    if len(v) > 300 or not IMAGE_RE.fullmatch(v):
        raise Invalid("That isn't a valid Docker image name, for example nginx:1.27 or ghcr.io/owner/app:v2.")
    return v


def repo_url(v: str, allow_local: bool = False) -> str:
    v = (v or "").strip()
    if allow_local and v.startswith("file:///") and MOUNT_RE.fullmatch(v[7:].rstrip("/")):
        return v
    if v.startswith("git@"):
        raise Invalid("Use the https:// address of the repository. Private repos work with an access token.")
    if not REPO_RE.fullmatch(v):
        raise Invalid("Use the https:// address of a Git repository, for example https://github.com/owner/repo.")
    host = v[8:].split("/")[0].split(":")[0]
    _no_private_host(host)
    return v.rstrip("/")


def subdir(v: str) -> str:
    v = (v or "").strip().strip("/")
    if not v:
        return ""
    if not PATH_RE.fullmatch(v) or any(p in ("..", ".") for p in v.split("/")):
        raise Invalid("The app folder must be a plain path inside the repository, like apps/web.")
    return v


def port(v) -> int:
    try:
        p = int(v)
    except (TypeError, ValueError):
        raise Invalid("Port must be a number.") from None
    if not 1 <= p <= 65535:
        raise Invalid("Port must be between 1 and 65535.")
    return p


def health_path(v: str) -> str:
    v = (v or "").strip()
    if not v:
        return ""
    if not re.fullmatch(r"/[A-Za-z0-9._~/?=&%-]{0,200}", v):
        raise Invalid("Health check path must start with / and use plain URL characters.")
    return v


def mount_path(v: str) -> str:
    v = (v or "").strip()
    if not MOUNT_RE.fullmatch(v) or v in ("/", "/etc", "/proc", "/sys", "/dev", "/var/run", "/run") or ".." in v:
        raise Invalid("Use an absolute folder path inside the container, like /data.")
    return v


def memory(v) -> int:
    """Memory limit in MB (0 = server default)."""
    try:
        mb = int(v or 0)
    except (TypeError, ValueError):
        raise Invalid("Memory must be a number of MB.") from None
    if mb and not 32 <= mb <= 262144:
        raise Invalid("Memory must be between 32 MB and 256 GB.")
    return mb


def cpus(v) -> float:
    try:
        c = float(v or 0)
    except (TypeError, ValueError):
        raise Invalid("CPU must be a number.") from None
    if c and not 0.05 <= c <= 256:
        raise Invalid("CPU must be between 0.05 and 256.")
    return round(c, 2)


def ssh_host(v: str) -> str:
    v = (v or "").strip()
    try:
        ipaddress.ip_address(v)
        return v
    except ValueError:
        return domain(v)


def ssh_user(v: str) -> str:
    v = (v or "root").strip()
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", v):
        raise Invalid("That SSH user name isn't valid.")
    return v


def _no_private_host(host: str) -> None:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if host in ("localhost",) or host.endswith(".local") or host.endswith(".internal"):
            raise Invalid("Repositories on private or internal addresses aren't allowed.") from None
        return
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
        raise Invalid("Repositories on private or internal addresses aren't allowed.")


# ---- secrets in logs --------------------------------------------------------------------------------------------
_TOKENISH = re.compile(r"(?i)(gh[pousr]_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{20,}|xox[abpr]-[A-Za-z0-9-]{10,}|"
                       r"AKIA[0-9A-Z]{16}|(?<=://)[^/\s:@]+:[^/\s@]+(?=@))")


def redact(text: str, secrets_: list[str] | tuple = ()) -> str:
    for s in sorted({s for s in secrets_ if s and len(s) >= 4}, key=len, reverse=True):
        text = text.replace(s, "••••••")
    return _TOKENISH.sub("••••••", text)


# ---- webhooks ---------------------------------------------------------------------------------------------------
def github_signature_ok(secret: str, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    want = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header)
