# Native Router Health Check verification

Target: lmcache/lmstack-router:0.1.9.dev9-g37bafbcf5.d20260107.
Upstream: https://github.com/vllm-project/production-stack/tree/37bafbcf5/src/vllm_router

Static checks send real model requests, sequentially, with a 10-second request timeout and 60-second sleep after a scan. One failed check excludes an endpoint; a later successful check restores it if still configured. Dynamic config must explicitly include static_backend_health_checks. Metrics can retain stale healthy values, so never use them alone to kill jobs.

## Isolated test (namespace test)

Replace both REPLACE_PYTHON_IMAGE placeholders in deploy/router-native-health-test.yaml with an available Python image. Use the mirrored router image path if required. Apply only this isolated Pod; no Service or LSF submission is created.

```bash
kubectl apply -f deploy/router-native-health-test.yaml
kubectl wait --for=condition=Ready pod/router-native-health-test -n test --timeout=120s
kubectl logs -n test router-native-health-test -c router --tail=100
kubectl exec -it -n test router-native-health-test -c mock -- /bin/sh
```

Inside mock container, run this command repeatedly (non-streaming):

```sh
python3 -c 'import urllib.request,json; q=urllib.request.Request("http://127.0.0.1:8000/v1/chat/completions",data=json.dumps({"model":"health-test","messages":[{"role":"user","content":"hi"}],"stream":False}).encode(),headers={"Content-Type":"application/json"}); print(urllib.request.urlopen(q,timeout=15).read().decode())'
```

Expect both 18081 and 18082 over repeated requests after startup. Inject failure without changing config:

```sh
touch /config/fail-18082
```

Wait at least 75 seconds and check router logs for unhealthy warning. Repeat requests: only 18081 should respond. Then remove marker:

```sh
rm /config/fail-18082
```

Wait at least 75 seconds and repeat requests: both should respond again. Verify dynamic reload by atomically changing static_backends/static_models/static_model_types together to one backend, keeping static_backend_health_checks true, then restoring both. Check logs and /health. Delete test Pod after exiting:

```bash
kubectl delete pod router-native-health-test -n test
```

## Integrate only after isolated test succeeds

Preserve live deployment's internal image paths, node selector, mounts, REGISTRY_DIR and other settings. Do not apply the repository placeholder deployment verbatim. Update the existing watch.py ConfigMap key, then enable manager environment variable ROUTER_NATIVE_HEALTH=true. If the ConfigMap has other keys, patch only watch.py. The set env command rolls the Deployment; single replica means temporary downtime.

```bash
kubectl set env deployment/lsf-vllm-router -n test -c manager ROUTER_NATIVE_HEALTH=true
kubectl rollout status deployment/lsf-vllm-router -n test
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
kubectl logs -n test deploy/lsf-vllm-router -c router --tail=100
```

Expected true with real chat backends, false for the empty sentinel. Existing watch.py LSF and HTTP checks remain unchanged. Verify LiteLLM inference and backend replacement. Rollback: set ROUTER_NATIVE_HEALTH=false and wait for rollout. No automatic bkill is introduced. Controller changes follow only after validation. Tests have not been executed in the target environment.
