# LSF wrapper v2 — hybrid K3s/LSF
Supersedes the standalone poc/ execution design. Existing production scripts are not modified. This is an initial single-host PoC, not a production controller.

## Setup
Copy repository to shared NFS accessible at the same path from submit and execution hosts. Copy wrapper/settings.example.csh to wrapper/settings.csh and edit paths. Existing Singularity environment and LSF cshrc are sourced on submission. Confirm execution host inherits them. Set LSF_VLLM_SETTINGS to the absolute settings.csh path (csh: setenv; bash: export). Confirm normal queue and CPU-only host eligibility with administrators. No application profile required. No GPU requested in mock/cpu mode. Existing GPU SIF can be used for mock only if Python works without --nv.

## Mock PoC
csh wrapper/run_vllm.sh mock lsf-infra-poc
bjobs
python3 wrapper/discover.py /path/to/shared/lsf-vllm-manager JOBID
bkill JOBID

The mock supports /health and /v1/models only; no inference and no production LiteLLM registration. Test reachability from existing LiteLLM pod separately. Job RUNLIMIT is 30 minutes. Registry files are candidates, may remain after termination, and must not be trusted without job and health checks. Port selection is provisional, not atomic; collisions can fail the job. hostname -i first IPv4 must be routable and match LSF host DNS. Shared root and model paths must be mounted; additional model/cache bind mounts from existing scripts need local verification.

## CPU/GPU
Set image to a CPU-built SIF for cpu mode and place CPU-compatible YAML in profiles/; use csh wrapper/run_vllm.sh cpu PROFILE. For GPU use existing SIF and csh wrapper/run_vllm.sh gpu PROFILE 4 after GPU migration. Profile must expose served-model-name matching PROFILE for discovery. Existing stable-version selection, debug and model-specific cache env are not yet reproduced; select image explicitly. No multi-node Ray or SSH worker launch. GPU isolation and CUDA_VISIBLE_DEVICES propagation need verification.

## LiteLLM 1.82.1
Existing K3s deployment remains. First verify Pod-to-LSF reachability. For actual healthy model only, add model_list entry with model_name PROFILE, litellm_params.model openai/PROFILE, api_base http://HOST:PORT/v1, api_key according to backend policy. Review existing config ownership and reload mechanism; no automatic mutation of production config. Dynamic model API requires checking DB/admin settings. Do not register mock.

## Next
Kopf controller in existing K3s: CRD desired state, LSF adapter, periodic reconciliation, health, route lifecycle. LSF rerun/requeue policy requires admin verification. Controller LSF authentication, NFS mount, dependencies and offline image packaging remain future work. No production scripts or internal paths committed. No real HPC execution test performed.
