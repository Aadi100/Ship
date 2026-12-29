import os
import stat
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FAKE_DOCKER = """#!/bin/sh
echo "$@" >> "$FAKE_DOCKER_LOG"
case "$1" in
  inspect) case "$*" in *rdeploy-proxy*) echo running;; *) echo "running 0 0";; esac ;;
  exec) echo "  HTTP/1.1 200 OK" ;;
  volume) [ "$2" = "inspect" ] && [ -z "$FAKE_VOLUMES_EXIST" ] && exit 1 ;;
esac
exit 0
"""


@pytest.fixture(scope="session")
def pg_admin_url():
    """A throwaway PostgreSQL server. Set RDEPLOY_TEST_PG_URL to use your own; otherwise an embedded one is started."""
    url = os.environ.get("RDEPLOY_TEST_PG_URL")
    if url:
        yield url
        return
    import pixeltable_pgserver
    srv = pixeltable_pgserver.get_server(tempfile.mkdtemp(), cleanup_mode="delete")
    yield srv.get_uri()
    srv.cleanup()


@pytest.fixture()
def test_db_url(pg_admin_url):
    """A fresh empty database for one test."""
    import uuid
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    name = "t_" + uuid.uuid4().hex[:12]
    with psycopg.connect(pg_admin_url, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    return make_conninfo(pg_admin_url, dbname=name)


@pytest.fixture()
def client(monkeypatch, test_db_url):
    monkeypatch.setenv("RDEPLOY_DATABASE_URL", test_db_url)
    d = tempfile.mkdtemp()
    fake = Path(d) / "docker"
    fake.write_text(FAKE_DOCKER)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FAKE_DOCKER_LOG", str(Path(d) / "docker.log"))
    for k, v in dict(RDEPLOY_DATA_DIR=d, RDEPLOY_DOCKER=str(fake), RDEPLOY_LLM="none", RDEPLOY_ALLOW_LOCAL_REPOS="1", RDEPLOY_NO_SCHEDULER="1").items():
        monkeypatch.setenv(k, v)
    from fastapi.testclient import TestClient
    from rdeploy.main import create_app
    app = create_app()
    c = TestClient(app)
    c.data_dir = Path(d)
    c.app_ = app
    return c


def setup_owner(c, email="aadi@example.com", pw="a strong pass phrase 9"):
    code = (c.data_dir / "setup-token.txt").read_text().strip()
    r = c.post("/api/setup", json={"setup_code": code, "email": email, "password": pw, "name": "Aadi"})
    assert r.status_code == 200, r.text
    c.headers["x-csrf-token"] = r.json()["csrf"]
    return r.json()
