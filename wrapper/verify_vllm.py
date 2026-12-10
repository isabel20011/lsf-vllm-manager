#!/usr/bin/env python3
"""One-shot deployment smoke test; Python standard library only."""
import argparse
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("job_id")
    p.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parent.parent))
    p.add_argument("--wait", type=int, default=120, help="Discovery readiness wait in seconds")
    p.add_argument("--timeout", type=int, default=120, help="Inference timeout in seconds")
    p.add_argument("--litellm-url", help="LiteLLM base URL, with or without /v1")
    p.add_argument("--litellm-model", help="Registered LiteLLM model alias")
    p.add_argument("--model-id", help="Select an advertised backend model ID")
    p.add_argument("--namespace")
    p.add_argument("--pod", help="Optional LiteLLM pod network check (requires kubectl)")
    a = p.parse_args()
    if not a.job_id.isdigit() or a.wait < 0 or a.timeout < 1:
        p.error("Invalid job ID or timeout")
    if bool(a.litellm_url) != bool(a.litellm_model) or bool(a.namespace) != bool(a.pod):
        p.error("Provide both LiteLLM URL/model or both namespace/pod")
    root = pathlib.Path(a.root).resolve()
    stage = "LSF job"
    def cmd(args, timeout=15):
        return subprocess.check_output(args, stderr=subprocess.STDOUT,
                                       universal_newlines=True, timeout=timeout)
    def request(url, payload=None, key=None, timeout=10):
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = "Bearer " + key
        body = None if payload is None else json.dumps(payload).encode()
        return urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=timeout)
    def check_api(base, model, key=None):
        with request(base + "/models", key=key) as res:
            ids = [m["id"] for m in json.load(res)["data"]]
        if model not in ids:
            raise RuntimeError("Model not listed: " + model)
        print("[PASS] Model list: " + model, flush=True)
        payload = {"model": model, "messages": [{"role": "user", "content": "What is 1+1? Answer briefly."}],
                   "max_tokens": 32, "temperature": 0, "stream": False}
        with request(base + "/chat/completions", payload, key, a.timeout) as res:
            result = json.load(res)
        answer = result["choices"][0]["message"].get("content")
        if not isinstance(answer, str) or not answer.strip():
            raise RuntimeError("Empty completion content")
        print("[PASS] Chat completion: " + repr(answer), flush=True)
        payload["stream"] = True
        done = False
        generated = False
        with request(base + "/chat/completions", payload, key, a.timeout) as res:
            for line in res:
                line = line.decode("utf-8").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    done = True
                    break
                event = json.loads(data)
                if event.get("error"):
                    raise RuntimeError("Streaming error")
                for choice in event.get("choices", []):
                    if choice.get("delta", {}).get("content"):
                        generated = True
        if not (done and generated):
            raise RuntimeError("Streaming missing content or [DONE]")
        print("[PASS] Streaming", flush=True)
    try:
        print(cmd(["bjobs", "-a", a.job_id]).strip(), flush=True)
        stage = "Registry / Discovery / Health"
        deadline = time.monotonic() + a.wait
        while True:
            try:
                discovery_args = [sys.executable, str(root / "wrapper" / "discover.py"), str(root), a.job_id]
                if a.model_id:
                    discovery_args += ["--model-id", a.model_id]
                raw = cmd(discovery_args)
                # discover.py emits a mock warning on stderr.
                data = json.loads(raw[raw.index("{"):raw.rindex("}")+1])
                break
            except (subprocess.SubprocessError, ValueError) as exc:
                if time.monotonic() >= deadline:
                    raise
                detail = getattr(exc, "output", None) or str(exc)
                if "Multiple model IDs advertised" in str(detail) or "Requested model ID not advertised" in str(detail):
                    raise
                print("[WAIT] Discovery not ready: {}".format(str(detail).strip()), flush=True)
                time.sleep(min(5, max(0, deadline - time.monotonic())))
        print(json.dumps(data, indent=2), flush=True)
        print("[PASS] Registry, RUN, host, /health, /v1/models, discovery", flush=True)
        endpoint = data["endpoint"].rstrip("/")
        if a.pod:
            stage = "LiteLLM pod connectivity"
            probe = "import sys,urllib.request; print(urllib.request.urlopen(sys.argv[1],timeout=10).status)"
            result = cmd(["kubectl", "exec", "-n", a.namespace, a.pod, "--", "python3", "-c", probe, endpoint + "/health"], 30)
            if result.strip().splitlines()[-1] != "200":
                raise RuntimeError("Pod health check failed")
            print("[PASS] LiteLLM pod connectivity", flush=True)
        else:
            print("[SKIP] LiteLLM pod connectivity", flush=True)
        if data["mode"] == "mock":
            print("[SKIP] Mock has no inference; do not register in LiteLLM", flush=True)
            if a.litellm_url:
                raise RuntimeError("LiteLLM inference cannot be tested with mock")
        else:
            stage = "Direct vLLM inference"
            check_api(endpoint + "/v1", data["model_name"], os.environ.get("VLLM_API_KEY"))
            if a.litellm_url:
                stage = "LiteLLM inference"
                base = a.litellm_url.rstrip("/")
                if not base.endswith("/v1"):
                    base += "/v1"
                check_api(base, a.litellm_model, os.environ.get("LITELLM_API_KEY"))
            else:
                print("[SKIP] LiteLLM inference (no URL/model supplied)", flush=True)
        print("[PASS] All requested checks completed", flush=True)
        return 0
    except Exception as exc:
        detail = getattr(exc, "output", None) or str(exc)
        print("[FAIL] {}: {}".format(stage, detail), file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
