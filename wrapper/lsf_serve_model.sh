#!/bin/bash
set -euo pipefail
root=$1 mode=$2 profile=$3 host=$4 port=$5
if [[ "$mode" == mock ]]; then
  exec python3 "$root/wrapper/mock_api.py" "$host" "$port" "$profile"
fi
# CPU mode requires a CPU-built image and CPU-compatible profile.
# GPU mode preserves the existing vLLM config-based CLI.
exec vllm serve --config "$root/profiles/$profile.yaml" --port "$port" --host "$host"
