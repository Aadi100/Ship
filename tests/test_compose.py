import pytest
import yaml

from rdeploy import compose

GOOD = """
services:
  db:
    image: postgres:17
    volumes: [pgdata:/var/lib/postgresql/data]
    environment: { POSTGRES_PASSWORD: "${DB_PASSWORD}" }
  web:
    build: ./frontend
    container_name: myweb
    ports: ["3000:3000"]
    depends_on: [db]
    volumes: ["./config/app.toml:/app/app.toml:ro"]
  worker:
    build: { context: ., dockerfile: worker.Dockerfile }
volumes:
  pgdata:
"""


def test_plan_rewrites_for_the_platform():
    p = compose.plan(GOOD, "shop")
    assert p.web == "web" and p.port == 3000
    assert p.services == ["db", "web", "worker"]
    d = yaml.safe_load(p.text)
    web = d["services"]["web"]
    assert "ports" not in web and "container_name" not in web
    assert "rdeploy" in web["networks"] and "default" in web["networks"]
    assert d["networks"]["rdeploy"] == {"name": "rdeploy", "external": True}
    assert "rdeploy" not in (d["services"]["db"].get("networks") or {})
    assert web["build"]["labels"]["rdeploy.app"] == "shop"
    assert web["volumes"] == ["./config/app.toml:/app/app.toml:ro"]
    for s in d["services"].values():
        assert "no-new-privileges:true" in s["security_opt"]
        assert s["restart"] == "unless-stopped" and s["labels"]["rdeploy.app"] == "shop"
        assert {"path": "rdeploy.env", "required": False} in s["env_file"]
    assert d["services"]["db"]["environment"]["POSTGRES_PASSWORD"] == "${DB_PASSWORD}"
    assert any("aren't opened to the internet" in n for n in p.notes)
    assert compose.container("shop", "web") == "rdc-shop-web-1"


@pytest.mark.parametrize("bad, words", [
    ("services: {a: {image: nginx, privileged: true}}", "privileged"),
    ("services: {a: {image: nginx, network_mode: host}}", "network_mode host"),
    ("services: {a: {image: nginx, pid: host}}", "process list"),
    ("services: {a: {image: nginx, cap_add: [SYS_ADMIN]}}", "SYS_ADMIN"),
    ("services: {a: {image: nginx, volumes: ['/var/run/docker.sock:/var/run/docker.sock']}}", "control of the server"),
    ("services: {a: {image: nginx, volumes: ['/srv/data:/data']}}", "named volume"),
    ("services: {a: {image: nginx, volumes: ['../../etc:/x']}}", "outside the repository"),
    ("services: {a: {build: ../other}}", "outside the repository"),
    ("services: {a: {build: 'https://github.com/x/y.git'}}", "inside this repository"),
    ("services: {a: {image: nginx, security_opt: ['seccomp:unconfined']}}", "security setting"),
    ("services: {a: {image: nginx}}\nnetworks: {n: {driver: host}}", "host driver"),
    ("services: {a: {command: x}}", "neither an image"),
    ("include: [other.yml]\nservices: {a: {image: nginx}}", "include"),
    ("services: [", "valid YAML"),
    ("version: '3'", "no services"),
])
def test_unsafe_files_are_refused(bad, words):
    with pytest.raises(compose.ComposeError) as e:
        compose.plan(bad, "x")
    assert words in str(e.value)


def test_host_mounts_when_owner_allows():
    p = compose.plan("services: {a: {image: nginx, volumes: ['/srv/data:/data'], expose: [80]}}", "x", allow_host_mounts=True)
    assert p.web == "a" and p.port == 80
    with pytest.raises(compose.ComposeError):
        compose.plan("services: {a: {image: nginx, volumes: ['/etc/ssl:/ssl']}}", "x", allow_host_mounts=True)


def test_web_choice_and_no_web():
    src = "services: {api: {image: a/b, expose: ['8000']}, web: {image: c/d, ports: ['80:8080']}}"
    assert compose.plan(src, "x").web == "web"
    p = compose.plan(src, "x", web="api")
    assert p.web == "api" and p.port == 8000
    p = compose.plan("services: {job: {image: busybox, command: sleep 9}}", "x")
    assert p.web is None and any("without a domain" in n for n in p.notes)
    with pytest.raises(compose.ComposeError):
        compose.plan(src, "x", web="nope")


def test_find_file():
    class F:
        def __init__(self, names):
            self.names = names

        def exists(self, p):
            return p in self.names
    assert compose.find_file(F({"docker-compose.yml"})) == "docker-compose.yml"
    assert compose.find_file(F({"compose.yaml", "docker-compose.yml"})) == "compose.yaml"
    assert compose.find_file(F({"deploy/prod.yml"}), "deploy/prod.yml") == "deploy/prod.yml"
    assert compose.find_file(F(set())) is None
    with pytest.raises(compose.ComposeError):
        compose.find_file(F(set()), "deploy/prod.txt")


def test_env_quoting():
    from rdeploy.engine import _env_q
    assert _env_q("abc123") == "abc123"
    assert _env_q("p@ss word$1") == "'p@ss word$1'"
    assert _env_q("it's $x") == '"it\'s $$x"'
