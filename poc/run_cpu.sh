#!/bin/bash
set -eu
image=$1
model=$2
name=$3
port=$4
cores=$5
length=$6
cache=$7
test -r "$image"
test -d "$model"
export APPTAINERENV_HF_HUB_OFFLINE=1
export APPTAINERENV_TRANSFORMERS_OFFLINE=1
export APPTAINERENV_OMP_NUM_THREADS="$cores"
export APPTAINERENV_VLLM_CPU_KVCACHE_SPACE="$cache"
exec apptainer exec --bind "$model:$model:ro" "$image" vllm serve "$model" --served-model-name "$name" --host 0.0.0.0 --port "$port" --device cpu --dtype float32 --max-model-len "$length" --max-num-seqs 1 --tensor-parallel-size 1
