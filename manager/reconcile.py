"""Single-writer LSF reconciler. Run on an authorized submission host.
Only tracks jobs submitted by this controller. Optional managed scale-in.
"""
import argparse
from contextlib import contextmanager
import base64
import hashlib
import fcntl
import json
import logging
import pwd
import os
from pathlib import Path
import re
import subprocess
import time

ACTIVE = {"PEND", "RUN", "PSUSP", "USUSP", "SSUSP", "WAIT", "UNKWN", "ZOMBI"}
TERMINAL = {"DONE", "EXIT"}
LOG = logging.getLogger('controller')
MISSING = re.compile(r'Job\s+<?([0-9]+)>?\s+is not found\.?', re.I)

def command(args):
    return subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, env=dict(os.environ, LC_ALL='C'))

def explicitly_missing(result, job):
    message = (result.stdout + '\n' + result.stderr).strip()
    match = MISSING.fullmatch(message)
    return bool(match and match.group(1) == job)

def scope():
    output = run(['lsid'])
    match = re.search(r'My cluster name is\s+(\S+)', output, re.I)
    if not match:
        raise RuntimeError('Cannot identify LSF cluster')
    return [match.group(1), pwd.getpwuid(os.getuid()).pw_name, os.getuid()]


def save(path, state):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(state, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)

@contextmanager
def desired_lock(path):
    # Stable lock inode, shared by API mutations and controller finalization.
    with Path(str(path.resolve()) + ".mutation.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def finalize_delete(s, state, state_path, desired_path):
    name = s["name"]
    with desired_lock(desired_path):
        rows = validate(load_desired(desired_path))
        current = next((row for row in rows if row["name"] == name), None)
        entry = state.get(name)
        if current is None or not current.get("deleting") or current["replicas"] != 0:
            return
        if entry is None or entry["jobs"] or entry["uncertain"]:
            return
        # State first: a crash before desired replacement leaves a zero-replica
        # deletion marker, which the next cycle can safely finalize again.
        state.pop(name)
        save(state_path, state)
        save(desired_path, {"services": [row for row in rows if row["name"] != name]})
        LOG.info("DELETED service=%s", name)


def run(args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT, timeout=60)

def status(job):
    result = command(["bjobs", "-a", "-noheader", "-o", "stat", job])
    output = result.stdout.strip()
    if result.returncode == 0 and not result.stderr.strip() and output in ACTIVE | TERMINAL:
        return output
    if not explicitly_missing(result, job):
        raise RuntimeError("Unknown job status: " + job + " " + (result.stdout + result.stderr).strip()[:500])
    history = command(["bhist", "-l", job])
    if not explicitly_missing(history, job) and (history.stdout + "\n" + history.stderr).strip() not in {"No matching job found", "No matching job found."}:
        # History output varies by LSF version; never infer absence from it.
        raise RuntimeError("History requires verification: " + job + " " + (history.stdout + history.stderr).strip()[:500])
    # Require a successful independent active-job inventory, not just a failed lookup.
    inventory = command(["bjobs", "-u", "all", "-noheader", "-o", "jobid stat"])
    message = (inventory.stdout + "\n" + inventory.stderr).strip()
    if message in {"No unfinished job found", "No unfinished job found."}:
        return "MISSING"
    if inventory.returncode or inventory.stderr.strip():
        raise RuntimeError("Active inventory unavailable: " + inventory.stderr.strip()[:500])
    if not inventory.stdout.strip():
        raise RuntimeError("Empty active inventory without explicit no-job message")
    for line in inventory.stdout.splitlines():
        fields = line.split()
        if len(fields) != 2 or not re.fullmatch(r"[0-9]+(?:\[[0-9]+\])?", fields[0]) or fields[1] not in ACTIVE | TERMINAL:
            raise RuntimeError("Unexpected active inventory format")
        if fields[0].split("[")[0] == job:
            raise RuntimeError("Job still present in active inventory: " + job)
    return "MISSING"

def load_desired(path):
    if path.suffix.lower() in (".yaml", ".yml"):
        import yaml
        return yaml.safe_load(path.read_text())["services"]
    return json.loads(path.read_text())["services"]


def scale_in(s, entry, statuses, registry, apply, path, state):
    # Explicit opt-in via --registry-dir. Never adopt external jobs.
    if registry is None:
        return
    draining = entry.setdefault("draining", {})
    excess = max(0, len(entry["jobs"]) - s["replicas"])
    candidates = sorted(entry["jobs"], key=lambda j: (statuses.get(j) != "PEND", -int(j)))
    selected = set(candidates[:excess])
    for job in list(draining):
        if job not in selected:
            if apply:
                (registry / (job + ".drain")).unlink(missing_ok=True)
                draining.pop(job)
    for job in candidates[:excess]:
        st = statuses.get(job)
        if st not in {"PEND", "RUN", "PSUSP", "USUSP", "SSUSP"}:
            continue
        LOG.info("SCALE_IN service=%s job=%s status=%s", s["name"], job, st)
        if not apply:
            continue
        # Verify current owner and expected wrapper job name before any kill.
        info = command(["bjobs", "-noheader", "-o", "user job_name", job])
        if info.returncode or info.stderr.strip() or info.stdout.split() != [scope()[1], "vllm_" + s["profile"]]:
            LOG.warning("SCALE_IN ownership/name verification failed job=%s", job)
            continue
        marker = registry / (job + ".drain")
        if job not in draining or not marker.exists():
            marker.touch()
            draining[job] = time.time()
            save(path, state)
        if st != "PEND" and time.time() - draining[job] < s["scale_in_grace_seconds"]:
            continue
        if status(job) != st:
            continue
        result = command(["bkill", job])
        LOG.info("BKILL job=%s rc=%s", job, result.returncode)
        # Retain state until LSF confirms terminal; retry only after grace.
        draining[job] = time.time()
        save(path, state)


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
        for key in ("lsf_profile", "env_profile"):
            if s.get(key) is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", s[key]):
                raise ValueError("Invalid " + key)
        image = s.get("image")
        if image is not None and (not isinstance(image, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.sif", image)):
            raise ValueError("Invalid image: use a SIF filename")
        env = s.get("env", [])
        if not isinstance(env, list):
            raise ValueError("env must be a list")
        seen = set()
        for item in env:
            if not isinstance(item, dict) or set(item) != {"name", "value"} or not isinstance(item["name"], str) or not isinstance(item["value"], str):
                raise ValueError("env requires name/value strings")
            key = item["name"]
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or key in seen or key == "CUDA_VISIBLE_DEVICES" or key.startswith(("LSB_", "LSF_", "SINGULARITY", "APPTAINER")) or any(c in item["value"] for c in ("\x00", "\n", "\r")):
                raise ValueError("Invalid or reserved env variable")
            seen.add(key)
        if s["mode"] not in ("cpu", "gpu"):
            raise ValueError("Invalid mode")
        for k, lo, hi in [("replicas", 0, 8), ("retry_seconds", 30, 86400)]:
            if type(s[k]) is not int or not lo <= s[k] <= hi:
                raise ValueError("Invalid " + k)
        for key, default, lo, hi in [("max_submissions", 5, 1, 100), ("submission_window_seconds", 3600, 60, 86400), ("missing_confirmations", 3, 2, 20), ("scale_in_grace_seconds", 60, 30, 3600)]:
            s.setdefault(key, default)
            if type(s[key]) is not int or not lo <= s[key] <= hi:
                raise ValueError("Invalid " + key)
        if type(s.get("deleting", False)) is not bool:
            raise ValueError("Invalid deleting")
        if s.get("deleting") and (s["replicas"] != 0 or s["enabled"] is not True):
            raise ValueError("Deletion requires zero replicas and enabled=true")
        if type(s["enabled"]) is not bool:
            raise ValueError("Invalid enabled")
        if s["mode"] == "gpu" and (type(s.get("gpu_count")) is not int or not 1 <= s["gpu_count"] <= 8):
            raise ValueError("Invalid gpu_count")
    return config

def validate_state(state):
    if not isinstance(state, dict):
        raise ValueError("Invalid state object")
    for name, entry in state.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("identity"), list) or len(entry["identity"]) != 3:
            raise ValueError("Invalid state identity: " + name)
        jobs = entry.get("jobs")
        if not isinstance(jobs, list) or any(not isinstance(j, str) or not j.isdigit() for j in jobs) or len(set(jobs)) != len(jobs):
            raise ValueError("Invalid state jobs: " + name)
        if type(entry.get("attempts")) is not int or entry["attempts"] < 0 or type(entry.get("uncertain")) is not bool:
            raise ValueError("Invalid state counters: " + name)
        if type(entry.get("last")) not in (int, float):
            raise ValueError("Invalid state timestamp: " + name)

def reconcile(config, state, path, wrapper, apply, registry=None, desired_path=None):
    for s in config:
        name = s["name"]
        identity = [s["mode"], s["profile"], s.get("gpu_count")]
        entry = state.setdefault(name, {"identity": identity, "jobs": [], "attempts": 0, "last": 0, "uncertain": False})
        if entry["identity"] != identity:
            LOG.error("IDENTITY CHANGED; use new service name: %s", name)
            continue
        launch = {"lsf_profile": s.get("lsf_profile"), "env_profile": s.get("env_profile"), "env": sorted(s.get("env", []), key=lambda x: x["name"])}
        if s.get("image") is not None:
            launch["image"] = s["image"]
        fingerprint = hashlib.sha256(json.dumps(launch, sort_keys=True).encode()).hexdigest()
        if entry.get("launch_fingerprint", fingerprint) != fingerprint or ("launch_fingerprint" not in entry and (entry["jobs"] or entry["uncertain"]) and any(launch.values())):
            LOG.error("LAUNCH CONFIG CHANGED; use new service name after retiring old jobs: %s", name)
            continue
        entry["launch_fingerprint"] = fingerprint
        try:
            current_scope = scope()
            if entry.get("scope", current_scope) != current_scope:
                raise RuntimeError("LSF cluster/account changed")
            entry["scope"] = current_scope
            active = []
            statuses = {}
            missing = entry.setdefault("missing", {})
            blocked = False
            for job in entry["jobs"]:
                st = status(job)
                statuses[job] = st
                if st == "MISSING":
                    missing[job] = missing.get(job, 0) + 1
                    if missing[job] < s["missing_confirmations"]:
                        active.append(job)
                        blocked = True
                        LOG.warning("MISSING_PENDING service=%s job=%s confirmations=%s", name, job, missing[job])
                    else:
                        LOG.warning("STALE_REMOVED service=%s job=%s", name, job)
                        missing.pop(job, None)
                elif st in TERMINAL:
                    missing.pop(job, None)
                    LOG.info("TERMINAL service=%s job=%s status=%s", name, job, st)
                else:
                    missing.pop(job, None)
                    active.append(job)
            entry["jobs"] = active
        except Exception as e:
            entry["missing"] = {}
            LOG.warning("STATUS UNKNOWN; no submission service=%s error=%s", name, e)
            if apply:
                save(path, state)
            continue
        now = time.time()
        recent = entry.setdefault("submission_times", [])
        # Legacy cumulative attempts remain audit-only. Preserve the last known attempt.
        if not recent and entry.get("last", 0) and not entry.get("window_migrated"):
            recent.append(entry["last"])
        entry["window_migrated"] = True
        entry["submission_times"] = [t for t in recent if t > now - s["submission_window_seconds"]]
        LOG.info("STATE service=%s active=%s desired=%s attempts=%s recent=%s", name, len(active), s["replicas"], entry["attempts"], len(entry["submission_times"]))
        if apply:
            save(path, state)
        if not s["enabled"]:
            LOG.info("SKIP service=%s reason=disabled", name)
            continue
        if entry["uncertain"] or blocked:
            LOG.warning("SKIP service=%s reason=uncertain_submission_or_missing_confirmation", name)
            continue
        if registry is not None:
            scale_in(s, entry, statuses, registry, apply, path, state)
        if s.get("deleting"):
            if not active and apply and desired_path is not None:
                finalize_delete(s, state, path, desired_path)
            continue
        if len(active) >= s["replicas"]:
            LOG.info("SKIP service=%s reason=replicas_satisfied", name)
            continue
        if len(entry["submission_times"]) >= s["max_submissions"]:
            LOG.warning("SKIP service=%s reason=rolling_submission_limit", name)
            continue
        if now - entry["last"] < s["retry_seconds"]:
            LOG.info("SKIP service=%s reason=cooldown remaining=%.0fs", name, s["retry_seconds"] - (now - entry["last"]))
            continue
        if not apply:
            LOG.info("WOULD SUBMIT service=%s", name)
            continue
        # Persist intent before bsub: crash/timeout cannot cause blind retry.
        entry.update(uncertain=True, last=time.time(), attempts=entry["attempts"] + 1)
        entry["submission_times"].append(entry["last"])
        save(path, state)
        args = ["csh", str(wrapper), s["profile"], "-m", s["mode"]]
        if s["mode"] == "gpu":
            args += ["-g", str(s["gpu_count"])]
        for key, flag in (("lsf_profile", "-l"), ("env_profile", "-e"), ("image", "-i")):
            if s.get(key):
                args += [flag, s[key]]
        if s.get("env"):
            args += ["--env-json-b64", base64.b64encode(json.dumps(s["env"]).encode()).decode()]
        try:
            out = run(args + ["--submit-only"])
            ids = re.findall(r"^SUBMITTED_JOB_ID=([0-9]+)$", out, re.M)
            if len(ids) != 1:
                raise RuntimeError("Missing unique job ID")
            entry["jobs"].append(ids[0])
            entry["uncertain"] = False
            save(path, state)
            LOG.info("SUBMITTED service=%s job=%s", name, ids[0])
        except Exception as e:
            LOG.error("SUBMISSION BLOCKED service=%s error_type=%s", name, type(e).__name__)

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%dT%H:%M:%S%z")
    p = argparse.ArgumentParser()
    p.add_argument("--desired", required=True, type=Path)
    p.add_argument("--state", required=True, type=Path)
    p.add_argument("--wrapper", required=True, type=Path)
    p.add_argument("--registry-dir", type=Path, help="Enable managed scale-in and registry GC using shared registry")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--watch", action="store_true")
    a = p.parse_args()
    os.umask(0o077)
    if a.registry_dir is not None and not a.registry_dir.is_dir():
        p.error("--registry-dir must be an existing shared registry directory")
    if a.registry_dir is not None:
        from registry_gc import collect
    last_gc = 0
    with a.state.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            try:
                config = validate(load_desired(a.desired))
                state = json.loads(a.state.read_text()) if a.state.exists() else {}
                validate_state(state)
                reconcile(config, state, a.state, a.wrapper.resolve(), a.apply, a.registry_dir, a.desired)
                if a.registry_dir is not None and a.apply and time.time() - last_gc >= 300:
                    collect(a.registry_dir, a.state.with_suffix(".gc.json"), status)
                    last_gc = time.time()
            except Exception:
                LOG.exception("RECONCILE FAILED; cycle stopped")
                if not a.watch:
                    raise
            if not a.watch:
                break
            time.sleep(10)

if __name__ == "__main__":
    main()
