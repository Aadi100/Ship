"""Real Docker end-to-end check of the engine (needs a running Docker daemon). Not part of the fast test suite."""
import os, sys, tempfile, time, json, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rdeploy import config, db as dbm, security, engine as eng

d = tempfile.mkdtemp()
os.environ.update(RDEPLOY_DATA_DIR=d, RDEPLOY_ALLOW_LOCAL_REPOS="1", RDEPLOY_PROXY_HTTP_PORT="18080", RDEPLOY_PROXY_HTTPS_PORT="18443")
s = config.load(); db = dbm.DB(s.database_url); box = security.Box("", d); e = eng.Engine(db, box, s)
sid = e.ensure_local_server()
pid = db.x("INSERT INTO projects(name,created_at) VALUES('default',?)", time.time())
repo = sys.argv[1]
aid = db.x("INSERT INTO apps(project_id,server_id,name,kind,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
           pid, sid, "hello", "git", json.dumps({"repo": repo, "branch": "main"}), time.time(), time.time())
e.set_env(aid, [{"key": "GREETING", "value": "supersecretvalue", "secret": True}])
db.x("INSERT INTO domains(app_id,host,https,created_at) VALUES(?,?,0,?)", aid, "hello.localhost", time.time())

def wait(dep):
    for _ in range(300):
        st = db.one("SELECT status,error FROM deployments WHERE id=?", dep)
        if st["status"] not in eng.ACTIVE: return st
        time.sleep(2)

def get():
    req = urllib.request.Request("http://127.0.0.1:18080/", headers={"Host": "hello.localhost"})
    return urllib.request.urlopen(req, timeout=5).read().decode()

dep = e.queue(aid, "manual")
st = wait(dep); print("deploy1", st)
logs = "\n".join(l["line"] for l in e.logs(dep)); print(logs[-1500:])
assert "supersecretvalue" not in logs
print("GET:", get())
# second deploy: zero downtime switch
dep2 = e.queue(aid, "manual"); hits=[]
while db.one("SELECT status FROM deployments WHERE id=?", dep2)["status"] in eng.ACTIVE:
    try: hits.append(get()[:5])
    except Exception as ex: hits.append("ERR")
    time.sleep(0.5)
print("deploy2", db.one("SELECT status,error FROM deployments WHERE id=?", dep2), "errors during switch:", hits.count("ERR"), "of", len(hits))
print("\n".join(l["line"] for l in e.logs(dep2))[-1200:])
print("GET:", get())
# rollback
dep3 = e.queue(aid, "rollback", rollback_of=dep); print("rollback", wait(dep3)); print("GET:", get())
print("containers:", os.popen("docker ps --format '{{.Names}}' | grep rd-").read())
e.delete_app(db.one("SELECT * FROM apps WHERE id=?", aid)); print("deleted")
