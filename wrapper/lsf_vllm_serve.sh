#!/bin/bash
set -euo pipefail
root=$1 image=$2 mode=$3 profile=$4 profile_dir=$5 model_dir=$6
model_conf="$profile_dir/$profile.yaml"
env_file=${7:--} inline_env=${8:--}
[[ "$profile" =~ ^[A-Za-z0-9_.-]+$ ]] || exit 2
[[ "${LSB_JOBID:-}" =~ ^[0-9]+$ ]] || { echo "LSF job required"; exit 2; }
test -r "$image"
host=$(hostname -i | awk '{print $1}')
# Use a per-job port supplied by LSF/site policy if available.
port=${VLLM_PORT:-$((9610 + LSB_JOBID % 10000))}
if ss -ltnH "sport = :$port" | grep -q .; then
  echo "Port already in use: $port"; exit 1
fi
mkdir -p "$root/registry" "$root/logs"
record="$root/registry/$LSB_JOBID.json"
rm -f "$record"
args=()
if [[ "$mode" == gpu ]]; then args+=(--nv); fi
if [[ "$mode" != mock ]]; then
  [[ "$profile_dir" == /* && -r "$model_conf" ]] || { echo "Profile not readable: $model_conf"; exit 2; }
  [[ "$model_dir" == /* && -d "$model_dir" && -r "$model_dir" && -x "$model_dir" ]] || { echo "Model directory not accessible: $model_dir"; exit 2; }
  args+=(-B "$profile_dir:$profile_dir:ro" -B "$model_dir:$model_dir:ro")
  if grep -Eq '^distributed[-_]executor[-_]backend:.*ray' "$model_conf"; then
    echo "Multi-node Ray is not supported in this PoC"; exit 2
  fi
fi
# Publish candidate only; controller must validate LSF RUN and HTTP health.
printf '{"job_id":"%s","host":"%s","port":%s,"profile":"%s","model_name":null,"mode":"%s"}\n' "$LSB_JOBID" "$host" "$port" "$profile" "$mode" > "$record.tmp"
mv "$record.tmp" "$record"
export SINGULARITYENV_HF_HUB_OFFLINE=1
export SINGULARITYENV_TRANSFORMERS_OFFLINE=1
if [[ "$env_file" != - || "$inline_env" != - ]]; then
  # NUL-delimited assignments, validated without sourcing executable code.
  env_tmp=$(mktemp)
  trap 'rm -f "$env_tmp"' EXIT
  python3 "$root/wrapper/container_env.py" "$env_file" "$inline_env" > "$env_tmp"
  while IFS= read -r -d '' assignment; do
    export "SINGULARITYENV_$assignment"
  done < "$env_tmp"
  rm -f "$env_tmp"
  trap - EXIT
fi
exec singularity exec "${args[@]}" -B "$root:$root" -B /tmp:/tmp -B /run:/run "$image" bash "$root/wrapper/lsf_serve_model.sh" "$root" "$mode" "$profile" "$host" "$port" "$model_conf"
