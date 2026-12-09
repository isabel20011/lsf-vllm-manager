"""Read candidate registry, verify RUN, execution host and health."""
import json, pathlib, subprocess, sys, urllib.request, socket
root, job = sys.argv[1:]
if not job.isdigit():
    raise SystemExit("Invalid job ID")
data = json.loads((pathlib.Path(root)/"registry"/(job+".json")).read_text())
if data["job_id"] != job:
    raise SystemExit("Job mismatch")
fields = subprocess.check_output(["bjobs","-noheader","-o","stat exec_host",job],universal_newlines=True).split()
if len(fields)!=2 or fields[0]!="RUN":
    raise SystemExit("Job not RUN or ambiguous host")
host=fields[1].split("*")[-1]
if data["host"] not in socket.gethostbyname_ex(host)[2]:
    raise SystemExit("Registry host does not match LSF host")
base="http://{}:{}".format(data["host"],int(data["port"]))
with urllib.request.urlopen(base+"/health",timeout=5) as response:
    if response.status!=200: raise SystemExit("Unhealthy")
with urllib.request.urlopen(base+"/v1/models",timeout=5) as response:
    models=json.load(response)
if data["model_name"] not in [m["id"] for m in models["data"]]:
    raise SystemExit("Model mismatch")
data["endpoint"]=base
print(json.dumps(data,indent=2))
if data["mode"]=="mock":
    print("MOCK ONLY: do not register as production model",file=sys.stderr)
