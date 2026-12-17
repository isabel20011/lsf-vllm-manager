"""Opt-in, add-only LiteLLM registration from healthy Router model inventory."""
import argparse
import json
import os
import time
import urllib.request
from urllib.error import HTTPError

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

def request(base, path, key="", payload=None):
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    req = urllib.request.Request(base.rstrip("/") + path, data=body, headers=headers)
    with OPENER.open(req, timeout=15) as response:
        return json.load(response)

def plan(router_models, deployments, mapping, router_base, backend_key):
    available = {m["id"] for m in router_models["data"]} - {"__lsf_unavailable__"}
    existing = {}
    for item in deployments["data"]:
        existing.setdefault(item["model_name"], []).append(item)
    additions = []
    for alias, model in sorted(mapping.items()):
        if not alias.startswith("lsf-") or not isinstance(model, str) or not model or model == "__lsf_unavailable__":
            raise ValueError("Expected lsf- alias and real model ID")
        if alias in existing:
            entries = existing[alias]
            if any(e.get("litellm_params", {}).get("model") != "openai/" + model or
                   e.get("litellm_params", {}).get("api_base", "").rstrip("/") != router_base.rstrip("/")
                   for e in entries):
                print("CONFLICT", alias, flush=True)
            else:
                print("EXISTS", alias, flush=True)
            continue
        if model not in available:
            print("NOT AVAILABLE", alias, flush=True)
            continue
        additions.append({"model_name": alias, "litellm_params": {
            "model": "openai/" + model, "api_base": router_base, "api_key": backend_key}})
    return additions

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Allow model/new writes")
    parser.add_argument("--watch", action="store_true", help="Repeat every 30 seconds")
    args = parser.parse_args()
    router = os.environ["ROUTER_URL"].rstrip("/")
    lite = os.environ["LITELLM_URL"].rstrip("/")
    key = os.environ["LITELLM_ADMIN_KEY"]
    if not key:
        raise ValueError("Admin key required")
    with open(os.environ["MODEL_MAP"]) as f:
        mapping = json.load(f)
    if not isinstance(mapping, dict):
        raise ValueError("MODEL_MAP must be a JSON object")
    while True:
        try:
            models = request(router, "/v1/models", os.getenv("ROUTER_API_KEY", ""))
            deployments = request(lite, "/model/info", key)
            additions = plan(models, deployments, mapping, router + "/v1",
                             os.getenv("ROUTER_API_KEY") or "EMPTY")
            for item in additions:
                alias = item["model_name"]
                print("ADD" if args.apply else "WOULD ADD", alias, flush=True)
                if args.apply:
                    request(lite, "/model/new", key, item)
                    print("ADDED", alias, flush=True)
        except HTTPError as exc:
            print("HTTP ERROR", exc.code, flush=True)
            if not args.watch:
                raise SystemExit(1)
        except Exception as exc:
            print("SYNC FAILED", type(exc).__name__, flush=True)
            if not args.watch:
                raise SystemExit(1)
        if not args.watch:
            return
        time.sleep(30)

if __name__ == "__main__":
    main()
