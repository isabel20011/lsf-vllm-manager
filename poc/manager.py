#!/usr/bin/env python3
"""Single-job CPU PoC. Python 3.6+ standard library only."""
import argparse
import json
import pathlib
import re
import subprocess
import urllib.request
import os
import sys

ROOT = pathlib.Path(__file__).resolve().parent
STATE = ROOT / "state.json"

def cmd(args):
    return subprocess.check_output(args, universal_newlines=True, stderr=subprocess.STDOUT).strip()

def save(s):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2))
    tmp.replace(STATE)

def load():
    return json.loads(STATE.read_text())

def request(url, payload=None, key=None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, data=None if payload is None else json.dumps(payload).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read().decode()
        return json.loads(body) if body.strip() else None

def discover(s):
    raw = cmd(["bjobs", "-noheader", "-o", "stat exec_host", s["job_id"]])
    fields = raw.split()
    if len(fields) != 2 or fields[0] != "RUN":
        raise RuntimeError("Job not running or ambiguous host: " + raw)
    host = re.sub(r"^\d+\*", "", fields[1])
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", host):
        raise RuntimeError("Unexpected execution host: " + host)
    s["endpoint"] = "http://{}:{}".format(host, s["port"])
    save(s)
    return s["endpoint"]

def verify(s):
    base = discover(s)
    request(base + "/health")
    models = request(base + "/v1/models")
    if s["model_name"] not in [m["id"] for m in models["data"]]:
        raise RuntimeError("Expected model missing")
    result = request(base + "/v1/completions", {"model":s["model_name"],"prompt":"Hello","max_tokens":8,"temperature":0})
    if not result.get("choices"):
        raise RuntimeError("No completion choices")
    print(json.dumps(result, ensure_ascii=False))
    return base

def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["submit","status","discover","test","route-config","register","unregister","stop","clear"])
    p.add_argument("--profile", default=str(ROOT / "profile.json"))
    p.add_argument("--gateway", default=os.environ.get("LITELLM_URL",""))
    a = p.parse_args()
    if a.action == "submit":
        if STATE.exists():
            raise RuntimeError("state.json exists; inspect existing job first")
        c = json.loads(pathlib.Path(a.profile).read_text())
        if c["queue"] == "CHANGE_ME":
            raise RuntimeError("Set approved CPU queue in profile.json")
        logs = ROOT / "logs"
        logs.mkdir(exist_ok=True)
        args = ["bsub","-q",c["queue"],"-n",str(c["cores"]),"-R","span[hosts=1]","-W",c["runlimit"],"-J",c["model_name"],"-o",str(logs/"%J.out"),"-e",str(logs/"%J.err")]
        if c.get("host"):
            args += ["-m",c["host"]]
        args += ["bash",str(ROOT/"run_cpu.sh"),c["image"],c["model"],c["model_name"],str(c["port"]),str(c["cores"]),str(c["max_model_len"]),str(c["cpu_kvcache_gb"])]
        out = cmd(args)
        print(out)
        match = re.search(r"Job <(\d+)>",out)
        if not match:
            raise RuntimeError("Cannot parse Job ID; inspect bjobs before retry")
        save({"job_id":match.group(1),"port":c["port"],"model_name":c["model_name"]})
        return
    s = load()
    if a.action == "status":
        print(cmd(["bjobs","-l",s["job_id"]]))
    elif a.action == "discover":
        print(discover(s))
    elif a.action == "test":
        verify(s)
    elif a.action in ("route-config","register"):
        base = verify(s)
        payload = {"model_name":s["model_name"],"litellm_params":{"model":"openai/"+s["model_name"],"api_base":base+"/v1","api_key":"EMPTY"}}
        if a.action == "route-config":
            print(json.dumps(payload,indent=2))
            return
        if s.get("route_id"):
            raise RuntimeError("Already registered")
        key = os.environ.get("LITELLM_API_KEY")
        if not a.gateway or not key:
            raise RuntimeError("Set LITELLM_URL and LITELLM_API_KEY")
        import uuid
        s["route_id"] = str(uuid.uuid4())
        s["gateway"] = a.gateway.rstrip("/")
        payload["model_info"] = {"id":s["route_id"]}
        save(s)
        print(request(s["gateway"]+"/model/new",payload,key))
    elif a.action == "unregister":
        key = os.environ.get("LITELLM_API_KEY")
        if not key or not s.get("route_id"):
            raise RuntimeError("Missing key or route ID")
        print(request(s["gateway"]+"/model/delete",{"id":s["route_id"]},key))
        del s["route_id"]
        save(s)
    elif a.action == "stop":
        if s.get("route_id"):
            raise RuntimeError("Unregister route first")
        print(cmd(["bkill",s["job_id"]]))
    elif a.action == "clear":
        if s.get("route_id"):
            raise RuntimeError("Unregister first")
        status = cmd(["bjobs","-a","-noheader","-o","stat",s["job_id"]])
        if status not in ("DONE","EXIT"):
            raise RuntimeError("Job not confirmed terminal")
        STATE.unlink()

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("ERROR:",e,file=sys.stderr)
        sys.exit(1)
