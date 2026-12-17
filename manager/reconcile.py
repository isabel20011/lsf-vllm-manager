"""Single-writer LSF reconciler. Run on an authorized submission host.
Only tracks jobs submitted by this controller. Never kills jobs.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import time

ACTIVE = {"PEND", "RUN", "PSUSP", "USUSP", "SSUSP", "WAIT", "UNKWN", "ZOMBI"}
TERMINAL = {"DONE", "EXIT"}

def save(path, state):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(state, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)

def run(args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT, timeout=60)

def status(job):
    # Query history-inclusive view; missing/ambiguous results are NOT terminal.
    output = run(["bjobs", "-a", "-noheader", "-o", "stat", job]).strip()
    if output not in ACTIVE | TERMINAL:
        raise RuntimeError("Unknown job status: " + job)
    return output

def validate(config):
    if not isinstance(config, list):
        raise ValueError("services must be a list")
    names = set()
    for s in config:
        name = s["name"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in names:
            raise ValueError("Invalid/duplicate service name")
        names.add(name)
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", s["profile"]):
            raise ValueError("Invalid profile")
        if s["mode"] not in ("cpu", "gpu"):
            raise ValueError("Invalid mode")
        for k, lo, hi in [("replicas", 0, 8), ("max_submissions", 1, 100), ("retry_seconds", 30, 86400)]:
            if type(s[k]) is not int or not lo <= s[k] <= hi:
                raise ValueError("Invalid " + k)
        if type(s["enabled"]) is not bool:
            raise ValueError("Invalid enabled")
        if s["mode"] == "gpu" and (type(s.get("gpu_count")) is not int or not 1 <= s["gpu_count"] <= 8):
            raise ValueError("Invalid gpu_count")
    return config

def reconcile(config, state, path, wrapper, apply):
    for s in config:
        name = s["name"]
        identity = [s["mode"], s["profile"], s.get("gpu_count")]
        entry = state.setdefault(name, {"identity": identity, "jobs": [], "attempts": 0, "last": 0, "uncertain": False})
        if entry["identity"] != identity:
            print("IDENTITY CHANGED; use new service name", name, flush=True)
            continue
        if not s["enabled"]:
            print("DISABLED", name, flush=True)
            continue
        if entry["uncertain"]:
            print("BLOCKED ambiguous submission; manual reconciliation required", name, flush=True)
            continue
        try:
            active = [j for j in entry["jobs"] if status(j) not in TERMINAL]
        except Exception as e:
            print("STATUS UNKNOWN; no submission", name, str(e), flush=True)
            continue
        entry["jobs"] = active
        print("STATE", name, "active", len(active), "desired", s["replicas"], "attempts", entry["attempts"], flush=True)
        if len(active) >= s["replicas"] or entry["attempts"] >= s["max_submissions"] or time.time() - entry["last"] < s["retry_seconds"]:
            if apply:
                save(path, state)
            continue
        if not apply:
            print("WOULD SUBMIT", name, flush=True)
            continue
        # Persist intent before bsub: crash/timeout cannot cause blind retry.
        entry.update(uncertain=True, last=time.time(), attempts=entry["attempts"] + 1)
        save(path, state)
        args = ["csh", str(wrapper), s["mode"], s["profile"]]
        if s["mode"] == "gpu":
            args.append(str(s["gpu_count"]))
        try:
            out = run(args + ["--submit-only"])
            ids = re.findall(r"^SUBMITTED_JOB_ID=([0-9]+)$", out, re.M)
            if len(ids) != 1:
                raise RuntimeError("Missing unique job ID")
            entry["jobs"].append(ids[0])
            entry["uncertain"] = False
            save(path, state)
            print("SUBMITTED", name, ids[0], flush=True)
        except Exception as e:
            print("SUBMISSION BLOCKED", name, type(e).__name__, flush=True)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--desired", required=True, type=Path)
    p.add_argument("--state", required=True, type=Path)
    p.add_argument("--wrapper", required=True, type=Path)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--watch", action="store_true")
    a = p.parse_args()
    os.umask(0o077)
    with a.state.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            config = validate(json.loads(a.desired.read_text())["services"])
            state = json.loads(a.state.read_text()) if a.state.exists() else {}
            reconcile(config, state, a.state, a.wrapper.resolve(), a.apply)
            if not a.watch:
                break
            time.sleep(10)

if __name__ == "__main__":
    main()
