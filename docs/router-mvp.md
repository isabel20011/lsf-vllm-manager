# LSF Router MVP

Uses existing wrapper registry and OSS Python router, no fork required. Read-only discovery only; automatic resubmission is deliberately disabled until desired state and ownership are implemented. Chat models, one advertised ID per job, IPv4, default port range 9610–19609, unauthenticated backend only. Do not expose directly to users. Restrict network access and registry writers. No production HA or Anthropic guarantee.

## Build and transfer

On an approved connected build host clone https://github.com/Soomin-Jung/vllm-production-stack-custom (or vllm-project/production-stack), record git rev-parse HEAD, inspect docker/Dockerfile, build from that checkout:
```sh
docker build -f docker/Dockerfile -t REGISTRY/lsf-router:POC .
docker build -t REGISTRY/lsf-manager:POC manager
docker push REGISTRY/lsf-router:POC
docker push REGISTRY/lsf-manager:POC
```
The second build runs from this repository. Use approved registry transfer or docker save/load at the destination. GitHub archive contains our integration code, not upstream image or dependencies. Pin the tested upstream commit before production.

## Deploy

Prepare existing NFS PVCs for registry directory and LSF installation. Preserve absolute paths expected by LSF, add any additional site-specific mounts, UID/GID, DNS, auth and library dependencies. Use a compatible base image for manager. Replace every REPLACE placeholder in deploy/lsf-router.yaml. Registry PVC root must contain JOBID.json files directly. Bash profile.lsf is an example, not verified at site. If only cshrc.lsf is available, use csh -fc with source and exec instead, and install csh in image. Test bjobs from manager before relying on discovery.

```sh
kubectl apply -n inference -f deploy/lsf-router.yaml
kubectl -n inference get pods -l app=lsf-vllm-router
kubectl -n inference logs deploy/lsf-vllm-router -c manager -f
kubectl -n inference exec deploy/lsf-vllm-router -c manager -- cat /config/backends.json
kubectl -n inference port-forward svc/lsf-vllm-router 18000:8000
```

Separate terminal:
```sh
curl -s http://localhost:18000/health
curl -s http://localhost:18000/v1/models
curl -s http://localhost:18000/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"ACTUAL_MODEL_ID","messages":[{"role":"user","content":"What is 1+1?"}],"max_tokens":32}'
```
Test streaming with stream:true and curl -N. Submit second test job, verify both URLs in config and actual backend access logs. Kill only disposable test job with bkill JOBID; verify terminal state, old port closed on execution host, config and router health no longer list old URL, remaining replica still serves. Kill final test job; verify no real model is routed. Empty config uses an unreachable sentinel because empty static config support is not established; sentinel must never be registered in LiteLLM. Router health alone is not evidence of backend readiness. Test router and manager restart separately, including stale config while manager is down. Router health checks are a second line of defense; stale config expiry not implemented.

LiteLLM: register actual model alias with model openai/ACTUAL_MODEL_ID and api_base http://lsf-vllm-router.inference.svc.cluster.local:8000/v1. Test existing LiteLLM endpoint and SSE. New model registration is manual for MVP; existing alias stays stable across job replacement. Do not change existing production aliases during PoC.

Next: persistent desired state, submission intent, ownership, restart backoff, intentional stop, automatic LiteLLM sync, GPU isolation, queue/runlimit, Anthropic compatibility. No HPC or Kubernetes execution tests have been performed by the author.
