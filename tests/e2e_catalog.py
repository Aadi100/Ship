"""Real Docker check of a one-click install through the API (needs Docker). Usage: python tests/e2e_catalog.py grafana"""
import os, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
d = tempfile.mkdtemp()
os.environ.update(RDEPLOY_DATA_DIR=d, RDEPLOY_PROXY_HTTP_PORT="18080", RDEPLOY_PROXY_HTTPS_PORT="18443", RDEPLOY_LLM="none",
                  RDEPLOY_NO_SCHEDULER="1")
from fastapi.testclient import TestClient
from rdeploy.main import create_app
tid = sys.argv[1]
c = TestClient(create_app())
code = open(f"{d}/setup-token.txt").read().strip()
r = c.post("/api/setup", json={"setup_code": code, "email": "t@example.com", "password": "a strong pass phrase 9", "name": "T"})
c.headers["x-csrf-token"] = r.json()["csrf"]
r = c.post(f"/api/catalog/{tid}", json={"name": tid, "domain": f"{tid}.localhost"})
print("install", r.status_code, r.text[:300])
for _ in range(300):
    st = {a["name"]: a["status"] for a in c.get("/api/apps").json()}
    if all(v in ("live", "failed") for v in st.values()):
        break
    time.sleep(2)
print("apps", st)
for a in c.get("/api/apps").json():
    ds = c.get(f"/api/apps/{a['id']}/deployments").json()
    if ds and ds[0]["status"] == "failed":
        print("failed", a["name"], ds[0].get("error"))
        for ln in c.get(f"/api/deployments/{ds[0]['id']}/logs").json()[-25:]:
            print("   |", ln.get("line", "")[:200])
req = urllib.request.Request("http://127.0.0.1:18080/", headers={"Host": f"{tid}.localhost"})
try:
    with urllib.request.urlopen(req, timeout=10) as resp:
        print("GET", resp.status, resp.read(200))
except Exception as e:
    print("GET error", e)
for a in c.get("/api/apps").json():
    c.delete(f"/api/apps/{a['id']}")
print("cleaned up")
