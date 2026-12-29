"""Real Docker check of Compose projects (needs a running Docker daemon). Not part of the fast test suite."""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rdeploy import config, db as dbm, security, engine as eng

d = tempfile.mkdtemp()
os.environ.update(RDEPLOY_DATA_DIR=d, RDEPLOY_ALLOW_LOCAL_REPOS="1", RDEPLOY_PROXY_HTTP_PORT="18080", RDEPLOY_PROXY_HTTPS_PORT="18443")
s = config.load(); db = dbm.DB(s.database_url); box = security.Box("", d); e = eng.Engine(db, box, s)
sid = e.ensure_local_server()
pid = db.x("INSERT INTO projects(name,created_at) VALUES('default',?)", time.time())
repo = sys.argv[1]
aid = db.x("INSERT INTO apps(project_id,server_id,name,kind,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
           pid, sid, "cstack", "git", json.dumps({"repo": "file://" + repo, "branch": "main"}), time.time(), time.time())
e.set_env(aid, [{"key": "GREETING", "value": "hello it's $ecret", "secret": True}])
db.x("INSERT INTO domains(app_id,host,https,created_at) VALUES(?,?,0,?)", aid, "cstack.localhost", time.time())


def wait(dep):
    for _ in range(300):
        st = db.one("SELECT status,error FROM deployments WHERE id=?", dep)
        if st["status"] not in eng.ACTIVE:
            return st
        time.sleep(2)


def get():
    req = urllib.request.Request("http://127.0.0.1:18080/", headers={"Host": "cstack.localhost"})
    return urllib.request.urlopen(req, timeout=5).read().decode()


def sh(c):
    return subprocess.run(c, shell=True, capture_output=True, text=True).stdout.strip()


dep = e.queue(aid, "manual")
st = wait(dep); print("deploy1", st)
logs = "\n".join(l["line"] for l in e.logs(dep)); print(logs[-2500:])
assert st["status"] == "live", st
assert "it's $ecret" not in logs
print("GET:", get())
app = db.one("SELECT * FROM apps WHERE id=?", aid)
print("build mode:", json.loads(app["build"]).get("mode"), "port:", app["port"])
print("containers:", sh("docker ps --format '{{.Names}} {{.Ports}}' | grep rdc-"))
print("helper env:", sh("docker exec rdc-cstack-helper-1 sh -c 'echo $GREETING'"))
print("extra conf mount:", sh("docker exec rdc-cstack-web-1 wget -qO- http://127.0.0.1:8090/"))
print("published ports on host:", sh("docker port rdc-cstack-web-1") or "none")
print("runtime logs:", e.runtime_logs(app, 5)[-300:])
print("services:", [(x["service"], x["state"]) for x in e.compose_services(app)])
e.compose_service_action(app, "helper", "restart"); print("helper restarted")
print("helper logs:", e.runtime_logs(app, 3, "helper").strip()[-200:])
try:
    e.compose_service_action(app, "nope", "restart")
except eng.DeployFailed as x:
    print("unknown service refused:", x)
print("restart:", e.action(app, "restart"))
time.sleep(3); print("GET after restart:", get())
# second deploy with a change
subprocess.run(f"cd {repo} && echo '<h1>compose v2</h1>' > web/index.html && git -c user.email=t@t -c user.name=t commit -qam v2", shell=True)
dep2 = e.queue(aid, "manual"); print("deploy2", wait(dep2)); print("GET:", get())
print("stack folders:", sh(f"ls {d}/work/stacks/cstack"))
dep3 = e.queue(aid, "rollback", rollback_of=dep); print("rollback", wait(dep3)); print("GET after rollback:", get())
e.delete_app(db.one("SELECT * FROM apps WHERE id=?", aid)); time.sleep(2)
print("after delete:", sh("docker ps -a --format '{{.Names}}' | grep rdc-") or "no containers", "| volume kept:", sh("docker volume ls -q | grep rdc-cstack"))
