"""Read-only LSF discovery MVP. No job submission or termination."""
import concurrent.futures
import ipaddress
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import time
import urllib.request

REG = Path(os.environ.get("REGISTRY_DIR", "/registry"))
OUT = Path(os.environ.get("ROUTER_CONFIG", "/config/backends.json"))
INTERVAL = int(os.environ.get("POLL_SECONDS", "5"))
NATIVE_HEALTH = os.environ.get("ROUTER_NATIVE_HEALTH", "false").lower() == "true"
CIDRS = [ipaddress.ip_network(x.strip()) for x in os.environ["ALLOWED_CIDRS"].split(",")]
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def probe(path):
    if path.with_suffix(".drain").exists():
        return []
    d = json.loads(path.read_text())
    job = path.stem
    if not job.isdigit() or d["job_id"] != job or d["mode"] not in ("cpu", "gpu"):
        return []
    ip = ipaddress.IPv4Address(d["host"])
    if not any(ip in n for n in CIDRS):
        raise ValueError("Host outside allowed CIDRs")
    port = int(d["port"])
    if not 9610 <= port <= 19609:
        raise ValueError("Port outside PoC range")
    fields = subprocess.check_output(["bjobs", "-noheader", "-o", "stat exec_host", job],
                                     text=True, stderr=subprocess.STDOUT, timeout=10).split()
    if len(fields) != 2 or fields[0] != "RUN":
        return []
    host = fields[1].split("*")[-1]
    if str(ip) not in socket.gethostbyname_ex(host)[2]:
        raise ValueError("Execution host mismatch")
    base = "http://{}:{}".format(ip, port)
    with OPENER.open(base + "/health", timeout=3) as res:
        if res.status != 200:
            return []
    with OPENER.open(base + "/v1/models", timeout=3) as res:
        ids = [m["id"] for m in json.load(res)["data"]]
    # Register each advertised chat model ID against the same engine URL.
    if not ids or any(not isinstance(model_id, str) or not model_id.strip()
                      or "," in model_id for model_id in ids):
        raise ValueError("Expected non-empty chat model IDs without commas")
    return [(base, model_id) for model_id in sorted(set(ids))]

def safe_probe(path):
    try:
        return probe(path)
    except Exception as exc:
        logging.warning("EXCLUDED job=%s error=%s", path.name, exc)
        return []

def publish(rows):
    rows = sorted(set(rows))
    # Empty snapshot uses a deliberately unreachable loopback sentinel.
    # Never advertise a real stale backend when all jobs disappear.
    has_backends = bool(rows)
    if not rows:
        rows = [("http://127.0.0.1:1", "__lsf_unavailable__")]
    config = dict(service_discovery="static", routing_logic="roundrobin",
                  static_backends=",".join(x[0] for x in rows),
                  static_models=",".join(x[1] for x in rows),
                  static_model_types=",".join("chat" for x in rows),
                  static_backend_health_checks=NATIVE_HEALTH and has_backends)
    content = json.dumps(config, indent=2) + "\n"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.exists() and OUT.read_text() == content:
        return
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(content)
    tmp.replace(OUT)
    logging.info("PUBLISHED %s", json.dumps(config))

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%dT%H:%M:%S%z")
    publish([])
    while True:
        try:
            paths = list(REG.glob("*.json"))
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                rows = [row for result in pool.map(safe_probe, paths) for row in result]
            publish(rows)
        except Exception as exc:
            logging.exception("SCAN FAILED")
            publish([])
        time.sleep(INTERVAL)

if __name__ == "__main__":
    main()
