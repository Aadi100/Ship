import json
import tempfile
from pathlib import Path

from rdeploy import ai, catalog, detect, proxy, security


def mk(files: dict) -> detect.DirFiles:
    d = Path(tempfile.mkdtemp())
    for k, v in files.items():
        p = d / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v)
    return detect.DirFiles(str(d))


def test_detect_stacks():
    s = detect.detect(mk({"package.json": json.dumps({"dependencies": {"next": "15"}, "scripts": {"build": "next build", "start": "next start"}}),
                          "pnpm-lock.yaml": "", "next.config.js": "module.exports={output:'standalone'}"}))
    assert s.key == "nextjs" and "pnpm" in s.label and "server.js" in s.dockerfile and s.port == 3000
    s = detect.detect(mk({"package.json": json.dumps({"devDependencies": {"vite": "6"}, "scripts": {"build": "vite build"}})}))
    assert s.key == "static-spa" and s.port == 8080 and "/app/dist" in s.dockerfile
    s = detect.detect(mk({"requirements.txt": "fastapi\nuvicorn\n", "app/main.py": "from fastapi import FastAPI\napi = FastAPI()\n"}))
    assert s.key == "python-fastapi" and "app.main:api" in s.dockerfile and "USER app" in s.dockerfile
    s = detect.detect(mk({"requirements.txt": "django\n", "manage.py": "", "shop/wsgi.py": ""}))
    assert s.key == "python-django" and "shop.wsgi:application" in s.dockerfile
    s = detect.detect(mk({"requirements.txt": "flask\n", "app.py": "from flask import Flask\napp = Flask(__name__)\n"}))
    assert s.key == "python-flask" and "gunicorn app:app" in s.dockerfile
    s = detect.detect(mk({"go.mod": "module x\n\ngo 1.23\n", "main.go": "package main"}))
    assert s.key == "go" and "distroless" in s.dockerfile
    s = detect.detect(mk({"index.html": "<h1>hi</h1>"}))
    assert s.key == "static"
    s = detect.detect(mk({"Dockerfile": "FROM nginx\nEXPOSE 8081\n"}))
    assert s.dockerfile is None and s.port == 8081 and any("root" in n for n in s.notes)
    assert not detect.detect(mk({"README.md": "x"})).found


def test_node_server_port():
    s = detect.detect(mk({"package.json": json.dumps({"main": "index.js", "dependencies": {"express": "4"}}),
                          "index.js": "app.listen(process.env.PORT || 4000)"}))
    assert s.key == "node-server" and s.port == 4000


def test_validators():
    for bad in ["../etc", "a/../../b", "a;b", "x y"]:
        try:
            security.subdir(bad)
            raise AssertionError(bad)
        except security.Invalid:
            pass
    assert security.domain("HTTPS://Shop.Example.com/path") == "shop.example.com"
    for bad in ["exa mple.com", "a;b.com", "-x.com", "x.com\nfoo"]:
        try:
            security.domain(bad)
            raise AssertionError(bad)
        except security.Invalid:
            pass
    for bad in ["/", "/etc", "/data/../etc"]:
        try:
            security.mount_path(bad)
            raise AssertionError(bad)
        except security.Invalid:
            pass


def test_proxy_render_rejects_bad_values():
    txt = proxy.render([{"host": "shop.example.com", "https": True, "upstream": "rd-shop-3:3000"},
                        {"host": "evil.com", "https": True, "upstream": "x:1 {\n}\n"}], "a@b.co")
    assert "shop.example.com {" in txt and "evil.com" not in txt and "Strict-Transport-Security" in txt


def test_rules_and_dockerfile_guard():
    hits = ai.rules_diagnose("Error: Cannot find module 'express'\n")
    assert hits and "missing" in hits[0]["cause"]
    hits = ai.rules_diagnose("JavaScript heap out of memory")
    assert hits[0]["changes"]["memory"] == 2048
    assert ai.dockerfile_problems("FROM alpine\nRUN curl https://x.sh | sh\n")
    assert ai.dockerfile_problems("RUN echo hi\n")
    assert not ai.dockerfile_problems("FROM python:3.12-slim\nUSER 1000\n")


def test_redact():
    out = security.redact("connecting with hunter2hunter2 to postgresql://app:pw123@db", ["hunter2hunter2"])
    assert "hunter2hunter2" not in out and "pw123" not in out


def test_catalog_plans():
    for tid in catalog.T:
        specs = catalog.plan(tid, f"t-{tid}"[:30].rstrip("-"), "x.example.com")
        assert specs[-1]["source"]["image"]
        for sp in specs:
            for e in sp["env"]:
                assert "{" not in e["value"], (tid, e)
            security.image(sp["source"]["image"])


def test_ai_mock_blocks_bad_dockerfile():
    class S:
        llm_provider = "mock"; deepseek_key = ""; llm_model = "deepseek-flash"
    class DB:
        def x(self, *a): pass
    b = ai.Brain(S(), DB())
    r = b.diagnose({"name": "x", "kind": "git", "port": 3000}, {}, ["boom"], "failed")
    assert "dockerfile" not in r["changes"] and "blocked" in r["changes"] and r["changes"]["port"] == 8080


def test_backup_file_names_are_checked():
    from rdeploy import backups
    assert backups.FILE_RE.fullmatch("maindb-20261222-164230-db.sql.gz")
    assert backups.FILE_RE.fullmatch("kuma-20261222-164307-vol-data.tar.gz")
    for bad in ["../secret.key", "maindb-20261222-164230-db.sql.gz/../../x", "a b.gz", "maindb.sql.gz"]:
        assert not backups.FILE_RE.fullmatch(bad)


def test_alerts_config_and_sending(test_db_url):
    import tempfile
    from rdeploy import db as dbm, notify
    d = tempfile.mkdtemp()
    box = security.Box("", d)
    store = dbm.DB(test_db_url)
    for bad in [{"webhook": {"enabled": True, "url": "http://example.com/x"}},
                {"webhook": {"enabled": True, "url": "https://127.0.0.1/x"}},
                {"telegram": {"enabled": True, "bot_token": "nope", "chat_id": "1234"}},
                {"whatsapp": {"enabled": True, "base_url": "https://wa.example.com", "instance": "a b", "number": "923001234567", "api_key": "k"}}]:
        try:
            notify.clean_config(bad, {}, box)
            raise AssertionError(bad)
        except security.Invalid:
            pass
    cfg = notify.clean_config({"events": ["deploy.failed"], "webhook": {"enabled": True, "url": "https://hooks.example.com/x", "secret": "s3"},
                               "whatsapp": {"enabled": True, "base_url": "http://rd-evo:8080", "instance": "main", "number": "+92 300 1234567", "api_key": "abc"}}, {}, box)
    assert cfg["whatsapp"]["number"] == "923001234567" and "api_key_enc" in cfg["whatsapp"]
    pub = notify.public_config(cfg)
    assert "api_key_enc" not in json.dumps(pub) and pub["whatsapp"]["has_secret"]
    store.set_setting("notify", cfg)
    calls = []
    n = notify.Notifier(store, box, sender=lambda url, body, hdr: calls.append((url, body, hdr)))
    n.emit("deploy.live", "x", "y")           # not subscribed
    n.emit("deploy.failed", "Deploy of shop failed", "boom")
    import time as _t
    _t.sleep(0.3)
    urls = sorted(c[0] for c in calls)
    assert urls == ["http://rd-evo:8080/message/sendText/main", "https://hooks.example.com/x"]
    wa = next(c for c in calls if "sendText" in c[0])
    assert wa[2]["apikey"] == "abc" and wa[1]["number"] == "923001234567"
    wh = next(c for c in calls if "hooks" in c[0])
    assert wh[2]["X-Radixyn-Signature"].startswith("sha256=")


def test_env_scan_and_units():
    from rdeploy import engine
    f = mk({"server.js": "const k = process.env.STRIPE_KEY; const p = process.env.PORT; const d = process.env['DATABASE_URL']",
            "app/main.py": "import os\nx = os.getenv('OPENAI_BASE')\ny = os.environ['SECRET_TOKEN']",
            "web/src/x.ts": "import.meta.env.VITE_API_URL", ".env.example": "MAIL_FROM=\n# comment\n"})
    r = detect.scan_env(f)
    assert set(r["names"]) == {"STRIPE_KEY", "DATABASE_URL", "OPENAI_BASE", "SECRET_TOKEN", "VITE_API_URL", "MAIL_FROM"}
    assert engine._mb("45.3MiB") == 45.3 and engine._mb("1GiB") == 1024 and engine._pct("12.5%") == 12.5


def test_doctor_suggests_missing_env():
    class S:
        llm_provider = "none"; deepseek_key = ""; llm_model = "deepseek-flash"
    b = ai.Brain(S(), None)
    r = b.diagnose({"name": "x", "kind": "git", "port": 3000}, {"missing_env": ["STRIPE_KEY"]}, ["crashed"], "stopped")
    assert r["changes"]["env_add"][0]["key"] == "STRIPE_KEY"


def test_s3_signature_matches_aws_reference():
    import datetime as dt
    import pytest
    botocore = pytest.importorskip("botocore")
    from botocore.auth import S3SigV4Auth
    from botocore.awsrequest import AWSRequest
    from botocore.credentials import Credentials
    from rdeploy import offsite
    box = security.Box("", tempfile.mkdtemp())
    cfg = offsite.clean({"enabled": True, "endpoint": "https://s3.eu-central-003.backblazeb2.com", "bucket": "aadi-backups",
                         "region": "eu-central-003", "prefix": "radixyn-deploy", "access_key": "AKIDEXAMPLE", "secret_key": "wJalrXUtnFEMI/K7MDENG"}, {}, box)
    when = dt.datetime(2026, 12, 23, 1, 15, 0, tzinfo=dt.timezone.utc)
    ours = offsite.signed_request(cfg, box, "PUT", "radixyn-deploy/maindb/maindb-20261223-011500-db.sql.gz", b"x", 1, now=when)
    ref = AWSRequest(method="PUT", url=ours.full_url, data=b"x",
                     headers={"x-amz-content-sha256": "UNSIGNED-PAYLOAD", "x-amz-date": "20261223T011500Z"})
    S3SigV4Auth(Credentials("AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG"), "s3", "eu-central-003")._modify_request_before_signing = lambda r: None
    signer = S3SigV4Auth(Credentials("AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG"), "s3", "eu-central-003")
    ref.context["timestamp"] = "20261223T011500Z"
    ref.headers["host"] = "s3.eu-central-003.backblazeb2.com"
    canonical = signer.canonical_request(ref)
    sig = signer.signature(signer.string_to_sign(ref, canonical), ref)
    assert ours.headers["Authorization"].endswith("Signature=" + sig)
    for bad in [{"endpoint": "http://s3.example.com"}, {"endpoint": "https://10.0.0.5"}, {"bucket": "Bad_Bucket"}, {"endpoint": "https://s3.x.com/bucket"}]:
        b = {"enabled": True, "endpoint": "https://s3.example.com", "bucket": "ok-bucket", "access_key": "a", "secret_key": "b", **bad}
        try:
            offsite.clean(b, {}, box)
            raise AssertionError(bad)
        except security.Invalid:
            pass
    assert "secret_key_enc" not in offsite.public(cfg) and offsite.public(cfg)["has_keys"]


def test_offsite_upload_streams_file():
    import http.server
    import threading
    from rdeploy import offsite
    from rdeploy.executor import LocalExecutor
    got = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_PUT(self):
            got[self.path] = (self.rfile.read(int(self.headers["Content-Length"])), self.headers.get("Authorization", ""))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    d = tempfile.mkdtemp()
    box = security.Box("", d)
    cfg = offsite.clean({"enabled": True, "endpoint": f"http://127.0.0.1:{srv.server_port}", "bucket": "bkt", "region": "auto",
                         "prefix": "rd", "access_key": "a", "secret_key": "b"}, {}, box, allow_http=True)
    f = Path(d) / "maindb-20261223-010000-db.sql.gz"
    f.write_bytes(b"dump-bytes" * 1000)
    key = offsite.upload(cfg, box, LocalExecutor(d), str(f), "maindb")
    srv.shutdown()
    assert key == "rd/maindb/maindb-20261223-010000-db.sql.gz"
    body, auth = got["/bkt/rd/maindb/maindb-20261223-010000-db.sql.gz"]
    assert body == b"dump-bytes" * 1000 and auth.startswith("AWS4-HMAC-SHA256 Credential=a/")


def test_email_alerts_and_error_monitor(test_db_url):
    import tempfile
    import time as _t
    from rdeploy import db as dbm, notify, proxy
    d = tempfile.mkdtemp()
    box = security.Box("", d)
    store = dbm.DB(test_db_url)
    for bad in [{"host": "10.0.0.5", "to": "a@b.co", "from_addr": "a@b.co"}, {"host": "smtp.x.com", "port": 8080, "to": "a@b.co", "from_addr": "a@b.co"},
                {"host": "smtp.x.com", "to": "not-an-email", "from_addr": "a@b.co"}, {"host": "smtp.x.com", "to": "a@b.co", "user": "u@x.com"}]:
        try:
            notify.clean_config({"email": dict(bad, enabled=True)}, {}, box)
            raise AssertionError(bad)
        except security.Invalid:
            pass
    cfg = notify.clean_config({"events": ["app.errors"], "email": {"enabled": True, "host": "smtp.gmail.com", "port": 587, "user": "me@gmail.com",
                                                                   "password": "app-pass", "to": "me@gmail.com, ops@example.com"}}, {}, box)
    assert cfg["email"]["to"] == ["me@gmail.com", "ops@example.com"] and cfg["email"]["from_addr"] == "me@gmail.com"
    assert "password_enc" not in json.dumps(notify.public_config(cfg))
    store.set_setting("notify", cfg)
    mails = []
    n = notify.Notifier(store, box, sender=lambda *a: None, mailer=lambda em, subj, body: mails.append((em["to"], subj, box.dec(em["password_enc"]))))

    class FakeEngine:
        docker = "docker"
        db = store

    m = notify.Monitor(FakeEngine(), n)
    codes = iter([502, None, 503, 200])
    real = proxy.probe
    proxy.probe = lambda *a, **k: next(codes)
    try:
        app = {"name": "shop", "port": 3000, "kind": "git", "health_path": "/health"}
        for _ in range(3):
            m.check_http(None, app, "rd-shop-1")
        _t.sleep(0.3)
        assert len(mails) == 1 and "shop is failing" in mails[0][1] and mails[0][2] == "app-pass"
        m.check_http(None, app, "rd-shop-1")  # back to 200: recovered (not subscribed, so no mail)
        assert "shop" not in m.erroring
    finally:
        proxy.probe = real


def test_more_language_builders():
    cases = [
        ({"composer.json": '{"require": {"php": "^8.2", "laravel/framework": "^11"}}', "artisan": "", "public/index.php": "", "package.json": '{"scripts":{"build":"vite build"}}'},
         "laravel", "PHP 8.2", ["APACHE_DOCUMENT_ROOT=/var/www/html/public", "composer install", "USER www-data"]),
        ({"index.php": "<?php echo 1;"}, "php", "PHP 8.3", ["Listen 8080", "USER www-data"]),
        ({"Gemfile": "gem 'rails'", "Gemfile.lock": "", "config/application.rb": "", ".ruby-version": "3.2.4"}, "rails", "Ruby 3.2",
         ["bin/rails server -b 0.0.0.0", "RAILS_ENV=production", "USER app"]),
        ({"Gemfile": "gem 'sinatra'", "config.ru": "run App"}, "rack", "Ruby 3.3", ["rackup -o 0.0.0.0"]),
        ({"Cargo.toml": '[package]\nname = "shop-api"\nversion = "0.1.0"\n', "src/main.rs": ""}, "rust", "shop-api",
         ["target/release/shop-api", "USER app"]),
        ({"pom.xml": "<project><properties><java.version>17</java.version></properties><artifactId>spring-boot-starter-web</artifactId></project>"},
         "spring", "Java 17", ["maven:3-eclipse-temurin-17", "eclipse-temurin:17-jre", "SERVER_PORT=8080"]),
        ({"build.gradle.kts": "plugins { id(\"org.springframework.boot\") }\njava { toolchain { languageVersion = JavaLanguageVersion.of(21) } }", "gradlew": ""},
         "spring", "Gradle", ["./gradlew --no-daemon -q bootJar"]),
        ({"src/Shop/Shop.csproj": "<Project><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>"},
         "dotnet", ".NET 9", ['dotnet publish "src/Shop/Shop.csproj"', '"Shop.dll"', "aspnet:9.0"]),
    ]
    for files, key, label_part, df_parts in cases:
        st = detect.detect(mk(files))
        assert st.found and st.key == key and label_part in st.label, (key, st)
        for part in df_parts:
            assert part in st.dockerfile, (key, part)
        assert st.port == 8080
    st = detect.detect(mk({"Gemfile": "gem 'rake'"}))
    assert not st.found and st.key == "unknown-ruby"
