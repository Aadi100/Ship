"""Off-server backups: copies every backup file to S3-compatible storage (Backblaze B2, Cloudflare R2, Hetzner Object
Storage, Wasabi, MinIO or AWS S3), so a dead server doesn't take its backups with it.

Requests are signed with AWS Signature V4 using only the standard library. Keys are stored encrypted.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import ipaddress
import os
import re
import tempfile
import urllib.parse
import urllib.request

from . import security


def clean(b: dict, old: dict, box, allow_http: bool = False) -> dict:
    if not b.get("enabled"):
        return {**(old or {}), "enabled": False}
    ep = str(b.get("endpoint") or "").strip().rstrip("/")
    p = urllib.parse.urlparse(ep)
    if p.scheme != "https" and not (allow_http and p.scheme == "http"):
        raise security.Invalid("The storage address must start with https://, for example https://s3.eu-central-003.backblazeb2.com.")
    host = p.hostname or ""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and (ip.is_private or ip.is_loopback or ip.is_link_local) and not allow_http:
        raise security.Invalid("Private addresses aren't allowed here.")
    if not host or p.path not in ("", "/"):
        raise security.Invalid("Give only the storage address, without the bucket name.")
    bucket = str(b.get("bucket") or "").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
        raise security.Invalid("Bucket names use lowercase letters, numbers, dots and dashes.")
    region = str(b.get("region") or "auto").strip()
    if not re.fullmatch(r"[a-z0-9-]{2,30}", region):
        raise security.Invalid("Region looks wrong. Use auto if your provider doesn't name one.")
    prefix = str(b.get("prefix") or "radixyn-deploy").strip().strip("/")
    if prefix and not re.fullmatch(r"[A-Za-z0-9._/-]{1,100}", prefix) or ".." in prefix:
        raise security.Invalid("The folder name can use letters, numbers, dots, dashes and slashes.")
    ak, sk = str(b.get("access_key") or "").strip(), str(b.get("secret_key") or "").strip()
    out = {"enabled": True, "endpoint": ep, "bucket": bucket, "region": region, "prefix": prefix,
           "access_key_enc": box.enc(ak) if ak else (old or {}).get("access_key_enc"),
           "secret_key_enc": box.enc(sk) if sk else (old or {}).get("secret_key_enc")}
    if not out["access_key_enc"] or not out["secret_key_enc"]:
        raise security.Invalid("Add the access key and secret key.")
    return out


def public(cfg: dict) -> dict:
    c = dict(cfg or {})
    c["has_keys"] = bool(c.pop("access_key_enc", None)) and bool(c.pop("secret_key_enc", None))
    c.pop("secret_key_enc", None)
    return c


def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def signed_request(cfg: dict, box, method: str, key: str, data: bytes | None = None, length: int | None = None,
                   now: dt.datetime | None = None) -> urllib.request.Request:
    ak, sk = box.dec(cfg["access_key_enc"]), box.dec(cfg["secret_key_enc"])
    p = urllib.parse.urlparse(cfg["endpoint"])
    host = p.netloc
    path = "/" + cfg["bucket"] + "/" + urllib.parse.quote(key, safe="/-_.~")
    now = now or dt.datetime.now(dt.timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    payload = "UNSIGNED-PAYLOAD"
    headers = {"host": host, "x-amz-content-sha256": payload, "x-amz-date": amz_date}
    signed = ";".join(sorted(headers))
    canon = "\n".join([method, path, "", "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, payload])
    scope = f"{day}/{cfg['region']}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canon.encode()).hexdigest()])
    k = _sign(_sign(_sign(_sign(("AWS4" + sk).encode(), day), cfg["region"]), "s3"), "aws4_request")
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    h = {"x-amz-content-sha256": payload, "x-amz-date": amz_date,
         "Authorization": f"AWS4-HMAC-SHA256 Credential={ak}/{scope}, SignedHeaders={signed}, Signature={sig}"}
    if length is not None:
        h["Content-Length"] = str(length)
    return urllib.request.Request(f"{p.scheme}://{host}{path}", data=data, method=method, headers=h)


def _send(req, timeout=600):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        body = e.read()[:400].decode(errors="replace")
        code = re.search(r"<Code>([^<]+)</Code>", body)
        raise security.Invalid(f"The storage refused it ({e.code}{': ' + code.group(1) if code else ''}).") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise security.Invalid(f"Couldn't reach the storage: {getattr(e, 'reason', e)}") from None


def test(cfg: dict, box) -> str:
    key = f"{cfg['prefix']}/.radixyn-deploy-test.txt".lstrip("/")
    body = b"Ship can write here.\n"
    _send(signed_request(cfg, box, "PUT", key, body, len(body)), 30)
    return key


def upload(cfg: dict, box, ex, path: str, app_name: str) -> str:
    """Copies one backup file from the app's server to storage. Returns the object key."""
    fname = path.rsplit("/", 1)[1]
    key = f"{cfg['prefix']}/{security.name(app_name)}/{fname}".lstrip("/")
    with tempfile.NamedTemporaryFile(prefix="rdeploy-up-", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        import subprocess
        with open(tmp_path, "wb") as fh:
            p = subprocess.run(ex.argv(["cat", "--", path]), stdout=fh, timeout=3600, cwd=ex.cwd())
        if p.returncode != 0:
            raise security.Invalid("Couldn't read the backup file on the server.")
        size = os.path.getsize(tmp_path)
        with open(tmp_path, "rb") as fh:
            _send(signed_request(cfg, box, "PUT", key, fh, size))
    finally:
        os.unlink(tmp_path)
    return key
