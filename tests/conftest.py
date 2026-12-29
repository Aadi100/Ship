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


@pytest.fixture()
def client(monkeypatch):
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
