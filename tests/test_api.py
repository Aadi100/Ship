import hashlib
import hmac
import json
import time

from conftest import setup_owner
from rdeploy import security


def test_setup_needs_code_and_strong_password(client):
    assert client.get("/api/state").json()["setup_needed"] is True
    r = client.post("/api/setup", json={"setup_code": "wrong", "email": "a@b.co", "password": "x" * 20})
    assert r.status_code == 403
    code = (client.data_dir / "setup-token.txt").read_text().strip()
    r = client.post("/api/setup", json={"setup_code": code, "email": "a@b.co", "password": "short"})
    assert r.status_code == 400
    setup_owner(client)
    assert not (client.data_dir / "setup-token.txt").exists()
    assert client.post("/api/setup", json={}).status_code == 409


def test_csrf_and_auth_required(client):
    assert client.get("/api/apps").status_code == 401
    setup_owner(client)
    assert client.get("/api/apps").status_code == 200
    tok = client.headers.pop("x-csrf-token")
    assert client.post("/api/apps", json={"name": "web", "kind": "image", "image": "nginx:1.27"}).status_code == 403
    client.headers["x-csrf-token"] = tok


def test_login_throttle_and_2fa(client):
    setup_owner(client)
    client.cookies.clear()
    for _ in range(8):
        assert client.post("/api/login", json={"email": "aadi@example.com", "password": "nope"}).status_code == 401
    assert client.post("/api/login", json={"email": "aadi@example.com", "password": "a strong pass phrase 9"}).status_code == 429


def test_2fa_flow(client):
    setup_owner(client)
    secret = client.post("/api/2fa/start").json()["secret"]
    assert client.post("/api/2fa/enable", json={"code": "000000"}).status_code == 400
    assert client.post("/api/2fa/enable", json={"code": security.totp_code(secret)}).status_code == 200
    client.cookies.clear()
    r = client.post("/api/login", json={"email": "aadi@example.com", "password": "a strong pass phrase 9"})
    assert r.json()["need_2fa"] is True
    client.headers["x-csrf-token"] = r.json()["csrf"]
    assert client.get("/api/apps").status_code == 401           # half-signed-in sessions can't use the API
    assert client.post("/api/login/2fa", json={"code": "123456"}).status_code == 401
    assert client.post("/api/login/2fa", json={"code": security.totp_code(secret)}).status_code == 200
    assert client.get("/api/apps").status_code == 200


def test_roles(client):
    setup_owner(client)
    r = client.post("/api/users", json={"email": "viewer@example.com", "role": "viewer"})
    pw = r.json()["temporary_password"]
    owner_cookies = dict(client.cookies)
    client.cookies.clear()
    r = client.post("/api/login", json={"email": "viewer@example.com", "password": pw})
    client.headers["x-csrf-token"] = r.json()["csrf"]
    assert client.get("/api/apps").status_code == 200
    assert client.post("/api/apps", json={"name": "web", "kind": "image", "image": "nginx:1.27"}).status_code == 403
    assert client.get("/api/audit").status_code == 403


def test_create_image_app_and_injection_blocked(client):
    setup_owner(client)
    bad = ["nginx;rm -rf /", "$(id)", "nginx:1.27 --privileged"]
    for b in bad:
        r = client.post("/api/apps", json={"name": "web", "kind": "image", "image": b})
        assert r.status_code == 400, b
    for repo in ["https://github.com/a/b;id", "https://169.254.169.254/a/b", "git@github.com:a/b.git", "https://github.com/a/b`id`"]:
        r = client.post("/api/apps", json={"name": "web", "kind": "git", "repo": repo})
        assert r.status_code == 400, repo
    r = client.post("/api/apps", json={"name": "web", "kind": "image", "image": "nginx:1.27", "port": 80,
                                       "domains": ["web.localhost"], "env": [{"key": "API_KEY", "value": "s3cretvalue", "secret": True}]})
    assert r.status_code == 200, r.text
    app = r.json()
    assert app["env"][0]["value"] == ""            # secrets never come back without asking
    assert app["domains"][0]["https"] is False      # .localhost gets plain http
    for _ in range(50):
        d = client.get(f"/api/deployments/{app['deploy_id']}").json()
        if d["status"] not in ("queued", "building", "starting"):
            break
        time.sleep(0.1)
    assert d["status"] == "live", d
    log = (client.data_dir / "docker.log").read_text()
    assert "--security-opt no-new-privileges" in log and "--memory 1024m" in log and "--env-file" in log
    assert "s3cretvalue" not in log                 # values travel in a 0600 file, never on the command line
    assert client.get(f"/api/apps/{app['id']}/env/API_KEY").json()["value"] == "s3cretvalue"
    audit = client.get("/api/audit").json()
    assert any(a["action"] == "env.reveal" for a in audit)


def test_env_rules(client):
    setup_owner(client)
    app = client.post("/api/apps", json={"name": "web", "kind": "image", "image": "nginx:1.27", "deploy": False}).json()
    assert client.put(f"/api/apps/{app['id']}/env", json={"env": [{"key": "1BAD", "value": "x"}]}).status_code == 400
    assert client.put(f"/api/apps/{app['id']}/env", json={"env": [{"key": "OK", "value": "a\nb"}]}).status_code == 400
    r = client.put(f"/api/apps/{app['id']}/env", json={"env": [{"key": "DB_PASSWORD", "value": "hunter2hunter2"}]})
    assert r.status_code == 200
    # browser re-sends the list without the hidden value: the stored one is kept
    r = client.put(f"/api/apps/{app['id']}/env", json={"env": [{"key": "DB_PASSWORD", "value": "", "keep": True}]})
    assert client.get(f"/api/apps/{app['id']}/env/DB_PASSWORD").json()["value"] == "hunter2hunter2"


def test_webhook_signature(client):
    setup_owner(client)
    app = client.post("/api/apps", json={"name": "site", "kind": "git", "repo": "https://github.com/owner/site", "deploy": False}).json()
    secret = client.get(f"/api/apps/{app['id']}/webhook-secret").json()["secret"]
    body = json.dumps({"ref": "refs/heads/main", "head_commit": {"id": "abc123"}}).encode()
    hdr = {"x-github-event": "push", "content-type": "application/json"}
    assert client.post(f"/api/hooks/github/{app['id']}", content=body, headers={**hdr, "x-hub-signature-256": "sha256=00"}).status_code == 401
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    r = client.post(f"/api/hooks/github/{app['id']}", content=body, headers={**hdr, "x-hub-signature-256": sig})
    assert r.status_code == 200 and r.json().get("deploy_id")
    other = json.dumps({"ref": "refs/heads/dev"}).encode()
    sig2 = "sha256=" + hmac.new(secret.encode(), other, hashlib.sha256).hexdigest()
    assert "ignored" in client.post(f"/api/hooks/github/{app['id']}", content=other, headers={**hdr, "x-hub-signature-256": sig2}).json()


def test_catalog_install_with_dependencies(client):
    setup_owner(client)
    r = client.post("/api/catalog/evolution-api", json={"name": "wapp", "domain": "wa.example.com"})
    assert r.status_code == 200, r.text
    assert r.json()["created"] == ["wapp-db", "wapp-cache", "wapp"]
    env = {e["key"] for e in client.get(f"/api/apps/{r.json()['id']}").json()["env"]}
    assert {"DATABASE_CONNECTION_URI", "CACHE_REDIS_URI", "AUTHENTICATION_API_KEY"} <= env
    uri = client.get(f"/api/apps/{r.json()['id']}/env/DATABASE_CONNECTION_URI").json()["value"]
    assert uri.startswith("postgresql://app:") and "@rd-wapp-db:5432/app" in uri
    assert client.post("/api/catalog/postgres", json={"name": "wapp"}).status_code == 400   # name taken


def test_link_database(client):
    setup_owner(client)
    db = client.post("/api/catalog/postgres", json={"name": "maindb"}).json()
    assert db["connection"]["url"].startswith("postgresql://")
    app = client.post("/api/apps", json={"name": "shop-api", "kind": "image", "image": "nginx:1.27", "deploy": False}).json()
    r = client.post(f"/api/apps/{app['id']}/link/{db['id']}")
    assert r.json()["variable"] == "DATABASE_URL"


def test_security_report_and_headers(client):
    setup_owner(client)
    r = client.get("/api/security")
    rep = r.json()
    assert rep["counts"]["bad"] >= 1 and any("Two-step" in c["title"] for c in rep["checks"])
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"


def test_ai_off_uses_rules(client):
    setup_owner(client)
    p = client.post("/api/ai/plan", json={"text": "deploy https://github.com/aadi/shop with postgres and n8n"}).json()
    kinds = {i["type"] for i in p["items"]}
    assert kinds == {"git", "template"} and p["source"] == "rules"
    shop = next(i for i in p["items"] if i["type"] == "git")
    assert shop["link"] == "postgres"


def test_backup_endpoints_validate(client):
    setup_owner(client)
    db = client.post("/api/catalog/postgres", json={"name": "maindb"}).json()
    r = client.get(f"/api/apps/{db['id']}/backups").json()
    assert r["kind"] == "db" and r["schedule"]["enabled"] is True and r["restorable"]
    assert client.get(f"/api/apps/{db['id']}/backups/..%2Fsecret.key").status_code in (400, 404)
    assert client.post(f"/api/apps/{db['id']}/backups/other-20261222-164230-db.sql.gz/restore").status_code == 400
    app = client.post("/api/apps", json={"name": "site", "kind": "image", "image": "nginx:1.27", "deploy": False}).json()
    assert client.get(f"/api/apps/{app['id']}/backups").json()["kind"] == "none"


def _hook(client, aid, event, payload):
    secret = client.get(f"/api/apps/{aid}/webhook-secret").json()["secret"]
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(f"/api/hooks/github/{aid}", content=body, headers={"x-github-event": event, "x-hub-signature-256": sig,
                                                                         "content-type": "application/json"})


def test_pull_request_previews(client):
    setup_owner(client)
    app = client.post("/api/apps", json={"name": "shop", "kind": "git", "repo": "https://github.com/aadi/shop", "deploy": False,
                                         "env": [{"key": "API_KEY", "value": "k3y-value", "secret": True}]}).json()
    pr = {"action": "opened", "number": 7, "pull_request": {"number": 7, "title": "New checkout", "head": {"ref": "feature/checkout",
          "sha": "abcdef1234567", "repo": {"full_name": "aadi/shop"}}, "base": {"repo": {"full_name": "aadi/shop"}}}}
    assert "off" in _hook(client, app["id"], "pull_request", pr).json()["ignored"]
    client.patch(f"/api/apps/{app['id']}", json={"previews": {"enabled": True, "copy_env": False}})
    r = _hook(client, app["id"], "pull_request", pr).json()
    assert r["preview"] == "shop-pr7" and r["deploy_id"]
    p = next(a for a in client.get("/api/apps").json() if a["name"] == "shop-pr7")
    assert p["preview_of"] == app["id"] and p["source"]["branch"] == "feature/checkout" and p["pr"] == 7
    assert client.get(f"/api/apps/{p['id']}").json()["env"] == []        # secrets not copied unless asked
    fork = json.loads(json.dumps(pr)); fork["number"] = 8; fork["pull_request"]["head"]["repo"]["full_name"] = "evil/shop"
    assert "fork" in _hook(client, app["id"], "pull_request", fork).json()["ignored"]
    bad = json.loads(json.dumps(pr)); bad["number"] = 9; bad["pull_request"]["head"]["ref"] = "x;rm -rf /"
    assert _hook(client, app["id"], "pull_request", bad).status_code == 400
    closed = dict(pr, action="closed")
    assert _hook(client, app["id"], "pull_request", closed).json()["removed"] == "shop-pr7"
    assert not any(a["name"] == "shop-pr7" for a in client.get("/api/apps").json())


def test_mcp_agent_keys(client):
    setup_owner(client)
    client.post("/api/apps", json={"name": "shop", "kind": "image", "image": "nginx:1.27", "port": 80, "deploy": False})
    rk = client.post("/api/agent-keys", json={"name": "claude", "scope": "read"}).json()
    dk = client.post("/api/agent-keys", json={"name": "cursor", "scope": "deploy", "days": 30}).json()
    assert rk["token"].startswith("rdk_") and "token" not in json.dumps(client.get("/api/agent-keys").json()["keys"])
    rpc = lambda tok, m, p=None: client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": m, "params": p or {}},
                                             headers={"authorization": f"Bearer {tok}"})
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    assert rpc("rdk_wrong", "tools/list").status_code == 401
    init = rpc(rk["token"], "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}).json()
    assert init["result"]["serverInfo"]["name"] == "radixyn-deploy"
    names = {t["name"] for t in rpc(rk["token"], "tools/list").json()["result"]["tools"]}
    assert "list_apps" in names and "deploy_app" not in names
    r = rpc(rk["token"], "tools/call", {"name": "deploy_app", "arguments": {"app": "shop", "confirm": True}}).json()
    assert r["result"]["isError"]
    r = rpc(dk["token"], "tools/call", {"name": "deploy_app", "arguments": {"app": "shop"}}).json()
    assert "Dry run" in r["result"]["content"][0]["text"]
    r = rpc(dk["token"], "tools/call", {"name": "deploy_app", "arguments": {"app": "shop", "confirm": True}}).json()
    assert json.loads(r["result"]["content"][0]["text"])["deploy_id"]
    r = rpc(dk["token"], "tools/call", {"name": "set_env", "arguments": {"app": "shop", "variables": {"BAD KEY": "x"}, "confirm": True}}).json()
    assert r["result"]["isError"]
    r = rpc(dk["token"], "tools/call", {"name": "set_env", "arguments": {"app": "shop", "variables": {"FEATURE_X": "on"}, "confirm": True}}).json()
    assert not r["result"]["isError"]
    apps = json.loads(rpc(rk["token"], "tools/call", {"name": "list_apps", "arguments": {}}).json()["result"]["content"][0]["text"])
    assert apps[0]["app"] == "shop"
    client.delete(f"/api/agent-keys/{dk['id']}")
    assert rpc(dk["token"], "tools/list").status_code == 401
    assert any(a["action"] == "agent.deploy_app" for a in client.get("/api/audit").json())


def test_install_docker_on_server(client):
    setup_owner(client)
    st = client.app_.state
    sid = st.db.x("INSERT INTO servers(name,kind,host,port,\"user\",key_enc,status,created_at) VALUES('vps1','ssh','203.0.113.5',22,'root','x','docker-missing',0)")
    assert client.post(f"/api/servers/{sid}/install-docker").status_code == 400  # not connected yet
    st.db.x("UPDATE servers SET host_key='203.0.113.5 ssh-ed25519 AAAA' WHERE id=?", sid)
    from rdeploy.executor import Out
    ran = []

    class FakeEx:
        def run(self, args, input=None, timeout=120, check=False):
            ran.append(args)
            return Out(0, "Docker 27.4.1 installed.\n")
    st.engine._ex[sid] = FakeEx()
    st.engine.server_health = lambda _sid: {"ok": True}
    r = client.post(f"/api/servers/{sid}/install-docker")
    assert r.status_code == 200, r.text
    assert r.json()["message"] == "Docker 27.4.1 installed."
    assert ran[0][:2] == ["sh", "-c"] and "download.docker.com" in ran[0][2]
    assert any(a["action"] == "server.install_docker" for a in client.get("/api/audit").json())


def test_compose_build_fields(client):
    setup_owner(client)
    r = client.post("/api/apps", json={"kind": "git", "name": "stack1", "repo": "https://github.com/acme/stack", "build_mode": "compose",
                                       "web_service": "web", "deploy": False})
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    a = client.get(f"/api/apps/{aid}").json()
    assert a["build"]["mode"] == "compose" and a["build"]["web_service"] == "web"
    assert client.patch(f"/api/apps/{aid}", json={"compose_file": "/etc/passwd"}).status_code == 400
    assert client.patch(f"/api/apps/{aid}", json={"compose_file": "deploy/x.txt"}).status_code == 400
    assert client.patch(f"/api/apps/{aid}", json={"web_service": "bad name!"}).status_code == 400
    assert client.patch(f"/api/apps/{aid}", json={"build_mode": "auto", "compose_file": "deploy/prod.yml"}).status_code == 200
    b = client.get(f"/api/apps/{aid}").json()["build"]
    assert "mode" not in b and b["compose_file"] == "deploy/prod.yml"


def test_urdu_files_served(client):
    for p in ("/assets/i18n.js", "/assets/fonts/noto-naskh-arabic-arabic-400-normal.woff2"):
        assert client.get(p).status_code == 200, p
    assert "/assets/i18n.js" in client.get("/").text


def test_move_app_between_servers(client):
    import time
    setup_owner(client)
    st = client.app_.state
    from rdeploy.executor import LocalExecutor
    sid2 = st.db.x("INSERT INTO servers(name,kind,host,port,\"user\",key_enc,status,created_at) VALUES('vps2','ssh','203.0.113.9',22,'root','x','online',0)")
    st.engine._ex[sid2] = LocalExecutor(str(client.data_dir / "work2"))

    def wait(dep):
        for _ in range(100):
            d = client.get(f"/api/deployments/{dep}").json()
            if d["status"] not in ("queued", "building", "starting"):
                return d
            time.sleep(0.1)

    r = client.post("/api/apps", json={"kind": "image", "name": "mover", "image": "nginx:1.27-alpine", "port": 80})
    a = r.json()
    assert wait(a["deploy_id"])["status"] == "live"
    assert client.post(f"/api/apps/{a['id']}/move", json={"server_id": st.db.one("SELECT server_id FROM apps WHERE id=?", a["id"])["server_id"]}).status_code == 409
    r = client.post(f"/api/apps/{a['id']}/move", json={"server_id": sid2})
    assert r.status_code == 200, r.text
    d = wait(r.json()["deploy_id"])
    assert d["status"] == "live", d
    row = st.db.one("SELECT server_id, build FROM apps WHERE id=?", a["id"])
    assert row["server_id"] == sid2 and "moved_from" not in row["build"]
    assert any(x["action"] == "app.moved" for x in client.get("/api/audit").json())
    st.db.x("UPDATE servers SET status='docker-missing' WHERE kind='local'")
    assert client.post(f"/api/apps/{a['id']}/move", json={"server_id": 1}).status_code in (400, 409)


def test_ai_ask_about_servers(client):
    setup_owner(client)
    assert client.post("/api/ai/ask", json={"question": ""}).status_code == 400
    r = client.post("/api/ai/ask", json={"question": "what is failing?"})
    assert r.status_code == 200 and r.json()["source"] == "rules" and "Nothing is failing" in r.json()["answer"]
    st = client.app_.state
    sid = st.db.one("SELECT id FROM servers WHERE kind='local'")["id"]
    aid = st.db.x("INSERT INTO apps(project_id,server_id,name,kind,source,status,created_at,updated_at) VALUES(1,?,'billing','git','{}','failed',0,0)", sid)
    st.db.x("INSERT INTO deployments(app_id,status,trigger,created_at,error) VALUES(?,'failed','manual',0,'The app stopped right after starting (exit code 1).')", aid)
    r = client.post("/api/ai/ask", json={"question": "anything broken?"}).json()
    assert r["apps"] == ["billing"] and "exit code 1" in r["answer"]


def test_ai_ask_with_model_keeps_to_real_apps(client):
    setup_owner(client)
    st = client.app_.state
    st.settings.llm_provider = "mock"
    r = client.post("/api/ai/ask", json={"question": "why did billing fail?"}).json()
    assert r["source"] == "ai" and r["apps"] == []  # names the model made up are dropped


def test_2fa_setup_has_qr(client):
    setup_owner(client)
    r = client.post("/api/2fa/start").json()
    assert r["uri"].startswith("otpauth://totp/") and r["qr_svg"].startswith("<svg") and "<script" not in r["qr_svg"]


def test_install_refuses_old_database_volume(client, monkeypatch):
    setup_owner(client)
    monkeypatch.setenv("FAKE_VOLUMES_EXIST", "1")
    r = client.post("/api/catalog/umami", json={"name": "stats"})
    assert r.status_code == 400 and "rd-stats-db-data" in r.json()["error"] and "different password" in r.json()["error"]
    assert not [a for a in client.get("/api/apps").json() if a["name"].startswith("stats")]
