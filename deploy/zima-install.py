import json, secrets, string, sys, time, threading
import paramiko

host, user, pw = sys.argv[1], sys.argv[2], sys.argv[3]
LOG = "deploy/zima-install.log"

logf = open(LOG, "w", encoding="utf-8")
def log(msg):
    print(msg, flush=True)
    logf.write(msg + "\n")
    logf.flush()

def rand(n):
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(n))

secret_key = secrets.token_urlsafe(32)
admin_pw = rand(12)

yaml = open("deploy/zimaos-custom-app.yaml", encoding="utf-8").read()
yaml = yaml.replace("SECRET_KEY=change-this-to-a-long-random-string", f"SECRET_KEY={secret_key}")
yaml = yaml.replace("ADMIN_PASSWORD=admin", f"ADMIN_PASSWORD={admin_pw}")
log("yaml prepared with generated SECRET_KEY and ADMIN_PASSWORD")

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pw, timeout=15, allow_agent=False, look_for_keys=False)
log(f"connected to {host} as {user}")

def run(cmd, sudo=False, tmo=90):
    if sudo:
        cmd = f"echo '{pw}' | sudo -S -p '' {cmd}"
    results = {}
    def work():
        stdin, stdout, stderr = c.exec_command(cmd, timeout=tmo)
        out = stdout.read().decode(errors="replace")
        err = stderr.read().decode(errors="replace")
        rc = stdout.channel.recv_exit_status()
        results.update(out=out, err=err, rc=rc)
    t = threading.Thread(target=work)
    t.start()
    t.join(tmo + 15)
    if t.is_alive():
        log(f"  !! command exceeded {tmo}s: {cmd[:80]}")
        return None
    r = results
    return {"rc": r.get("rc"), "out": r.get("out", ""), "err": r.get("err", "")}

sftp = c.open_sftp()
with sftp.open("/tmp/family-tree-import.yaml", "w") as f:
    f.write(yaml)
sftp.close()
log("uploaded yaml to /tmp/family-tree-import.yaml")

r = run(f"curl -s -m 10 -X POST http://localhost/v1/users/login -H 'Content-Type: application/json' -d '{json.dumps({'username': user, 'password': pw})}'")
log("login raw: " + (r["out"][:400] if r else "FAILED"))
token = None
if r and r["out"].strip():
    try:
        token = json.loads(r["out"])["data"]["token"]["access_token"]
    except Exception as e:
        log(f"login parse failed: {e}")
if not token:
    log("FATAL: no access token")
    sys.exit(1)
log("got access token")

r = run(
    "curl -s -m 120 -X POST 'http://localhost/v2/app_management/compose?uncontrolled=true' "
    "-H 'Content-Type: application/yaml' "
    f"-H 'Authorization: Bearer {token}' "
    "--data-binary @/tmp/family-tree-import.yaml"
)
log("install response: " + (r["out"][:600] if r else "FAILED"))

ok = False
for i in range(36):
    r = run("docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}' | grep -i family", sudo=True, tmo=30)
    if r and "funnydigital" in r["out"]:
        ok = True
        log(f"containers up after {i*5}s:")
        log(r["out"])
        break
    time.sleep(5)

if not ok:
    r = run("docker ps -a --format '{{.Names}}\t{{.Image}}\t{{.Status}}' | grep -i family", sudo=True)
    log("containers (all states): " + (r["out"] if r else "?"))
    log("FATAL: containers did not come up")
    sys.exit(1)

r = run("curl -s -m 10 http://localhost:8080/api")
log("backend /api: " + (r["out"][:200] if r else "?"))
r = run("curl -s -m 10 -o /dev/null -w '%{http_code}' http://localhost:8080/")
log("frontend http code: " + (r["out"] if r else "?"))

run("rm -f /tmp/family-tree-import.yaml")
c.close()
log(f"DONE admin_pw={admin_pw}")
