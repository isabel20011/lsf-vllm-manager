"""Read candidate registry, verify RUN, execution host and health."""
import json, pathlib, subprocess, sys, urllib.request, socket, os, argparse
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('root')
parser.add_argument('job')
parser.add_argument('--model-id', help='Select an advertised model ID explicitly')
args = parser.parse_args()
root, job = args.root, args.job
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
def request(path):
    key = os.environ.get("VLLM_API_KEY")
    headers = {"Authorization": "Bearer " + key} if key else {}
    return urllib.request.urlopen(urllib.request.Request(base+path, headers=headers), timeout=5)
with request("/health") as response:
    if response.status!=200: raise SystemExit("Unhealthy")
with request("/v1/models") as response:
    models=json.load(response)
# Legacy registry stored the profile in model_name.
data["profile"] = data.get("profile") or data.get("model_name")
ids = list(dict.fromkeys(m["id"] for m in models["data"] if isinstance(m.get("id"), str) and m["id"]))
if not ids:
    raise SystemExit("No model IDs advertised")
if args.model_id:
    if args.model_id not in ids:
        raise SystemExit("Requested model ID not advertised: " + repr(ids))
    selected = args.model_id
elif len(ids) == 1:
    selected = ids[0]
else:
    raise SystemExit("Multiple model IDs advertised; specify --model-id: " + repr(ids))
data["model_name"] = selected
data["model_ids"] = ids
data["endpoint"]=base
print(json.dumps(data,indent=2))
if data["mode"]=="mock":
    print("MOCK ONLY: do not register as production model",file=sys.stderr)
