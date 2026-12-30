"""Minimal local management API. Run beside the existing controller."""
import argparse
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
from http.server import BaseHTTPRequestHandler, HTTPServer

import yaml
from reconcile import validate, validate_state, load_desired, save, desired_lock

FIELDS = {"name", "profile", "mode", "gpu_count", "replicas", "enabled",
          "lsf_profile", "env_profile", "env", "image", "deleting", "retry_seconds", "max_submissions",
          "submission_window_seconds", "missing_confirmations", "scale_in_grace_seconds"}
LIMIT = 1024 * 1024


def normalized(rows):
    if not isinstance(rows, list):
        raise ValueError("services must be a list")
    for row in rows:
        if not isinstance(row, dict) or set(row) - FIELDS:
            raise ValueError("Unknown service fields")
        for key in ("name", "profile"):
            if not isinstance(row.get(key), str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", row[key]):
                raise ValueError("Invalid " + key)
        if row.get("mode") == "cpu" and row.get("gpu_count") is not None:
            raise ValueError("CPU cannot specify gpu_count")
    return validate(rows)


def launch_key(s):
    return [s["mode"], s["profile"], s.get("gpu_count"),
            s.get("lsf_profile"), s.get("env_profile"),
            sorted(s.get("env", []), key=lambda x: x["name"]), s.get("image")]


class Conflict(ValueError):
    pass


class Store:
    def __init__(self, desired, state):
        self.desired = desired
        self.state = state

    def read(self):
        rows = normalized(load_desired(self.desired))
        state = json.loads(self.state.read_text()) if self.state.exists() else {}
        validate_state(state)
        return rows, state

    def list(self):
        rows, state = self.read()
        return [{"spec": s, "tracked_jobs": state.get(s["name"], {}).get("jobs", []),
                 "uncertain": state.get(s["name"], {}).get("uncertain", False)}
                for s in rows]

    def change(self, action, body, name=None):
        with desired_lock(self.desired):
            return self._change(action, body, name)

    def _change(self, action, body, name=None):
        rows, state = self.read()
        by_name = {s["name"]: s for s in rows}
        if action == "apply":
            incoming = normalized(body["services"])
            for s in incoming:
                n = s["name"]
                if "deleting" in s:
                    raise ValueError("deleting is internal")
                if by_name.get(n, {}).get("deleting"):
                    raise Conflict("Deployment is deleting; wait until it disappears")
                if n in by_name and launch_key(by_name[n]) != launch_key(s):
                    raise Conflict("Launch configuration is immutable; delete and wait before reapplying")
                if n not in by_name and n in state:
                    raise Conflict("Name exists in historical controller state; use a new name")
                entry = state.get(n)
                if entry:
                    launch = {"lsf_profile": s.get("lsf_profile"), "env_profile": s.get("env_profile"),
                              "env": sorted(s.get("env", []), key=lambda x: x["name"])}
                    if s.get("image") is not None:
                        launch["image"] = s["image"]
                    fp = hashlib.sha256(json.dumps(launch, sort_keys=True).encode()).hexdigest()
                    if entry["identity"] != launch_key(s)[:3] or entry.get("launch_fingerprint", fp) != fp or (
                        "launch_fingerprint" not in entry and (entry["jobs"] or entry["uncertain"]) and any(launch.values())):
                        raise Conflict("Existing controller state is incompatible; inspect state first")
                by_name[n] = s
            affected = [s["name"] for s in incoming]
        elif action == "delete_many":
            names = body["names"]
            if not isinstance(names, list) or not names or any(not isinstance(n, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", n) for n in names):
                raise ValueError("Invalid deployment names")
            affected = list(dict.fromkeys(names))
            if any(n not in by_name for n in affected):
                raise KeyError("Unknown deployment")
            for n in affected:
                by_name[n]["replicas"] = 0
                by_name[n]["enabled"] = True
                by_name[n]["deleting"] = True
        else:
            if name not in by_name:
                raise KeyError(name)
            s = by_name[name]
            if action == "scale" and s.get("deleting"):
                raise Conflict("Deployment is deleting; wait until it disappears")
            if action == "delete":
                s["deleting"] = True
            s["replicas"] = 0 if action == "delete" else body["replicas"]
            s["enabled"] = True
            affected = [name]
        result = normalized(list(by_name.values()))
        # JSON is valid YAML; atomic replacement preserves the existing reader.
        save(self.desired, {"services": result})
        return {"accepted": affected, "message": "Desired state saved; reconciliation is asynchronous"}


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def reply(self, code, data):
        payload = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def handle_request(self):
        if not hmac.compare_digest(self.headers.get("Authorization", "").encode(),
                                   ("Bearer " + self.server.token).encode()):
            return self.reply(401, {"error": "Unauthorized"})
        try:
            path = self.path
            if self.command == "GET" and path == "/healthz":
                return self.reply(200, {"status": "ok"})
            if self.command == "GET" and path == "/api/v1/deployments":
                return self.reply(200, self.server.store.list())
            if self.command == "POST" and path == "/api/v1/apply":
                action, name = "apply", None
            elif self.command == "POST" and path == "/api/v1/delete":
                action, name = "delete_many", None
            else:
                match = re.fullmatch(r"/api/v1/deployments/([A-Za-z0-9][A-Za-z0-9_.-]*)(/scale)?", path)
                if not match:
                    return self.reply(404, {"error": "Not found"})
                name = match.group(1)
                if self.command == "PATCH" and match.group(2):
                    action = "scale"
                elif self.command == "DELETE" and not match.group(2):
                    action = "delete"
                else:
                    return self.reply(405, {"error": "Method not allowed"})
            body = {}
            if action != "delete":
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= LIMIT:
                    raise ValueError("Invalid request size")
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict) or set(body) != ({"services"} if action == "apply" else {"names"} if action == "delete_many" else {"replicas"}):
                    raise ValueError("Invalid request body")
            return self.reply(202, self.server.store.change(action, body, name))
        except Conflict as exc:
            self.reply(409, {"error": str(exc)})
        except KeyError:
            self.reply(400 if self.command == "POST" else 404, {"error": "Missing field or service"})
        except (ValueError, TypeError, AttributeError, yaml.YAMLError):
            self.reply(400, {"error": "Invalid configuration or request"})
        except Exception:
            self.log_error("Request failed")
            self.reply(500, {"error": "Storage or server error"})

    do_GET = do_POST = do_PATCH = do_DELETE = handle_request


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--desired", required=True, type=Path)
    p.add_argument("--state", required=True, type=Path)
    p.add_argument("--port", type=int, default=18080)
    a = p.parse_args()
    token = os.environ.get("LSFCTL_TOKEN", "")
    if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
        p.error("Set LSFCTL_TOKEN to a random ASCII token of at least 32 characters")
    os.umask(0o077)
    desired, state = a.desired.resolve(), a.state.resolve()
    if desired == state or desired.with_suffix(".tmp") == state.with_suffix(".tmp"):
        p.error("Desired and state must have distinct paths and temporary paths")
    store = Store(desired, state)
    store.read()
    # One API writer; the controller remains the sole state writer.
    with Path(str(desired) + ".api.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with HTTPServer(("127.0.0.1", a.port), Handler) as server:
            server.store, server.token = store, token
            print("Management API listening on 127.0.0.1:" + str(a.port), flush=True)
            server.serve_forever()


if __name__ == "__main__":
    main()
