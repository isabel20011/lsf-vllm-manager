#!/bin/csh -f
# Usage: csh run_vllm.sh mock|cpu|gpu profile [gpu_count]
if ($#argv == 1) then
    if ("$argv[1]" == "--help" || "$argv[1]" == "-h") then
        echo "Usage: csh run_vllm.sh mock|cpu|gpu PROFILE [GPU_COUNT]"
        echo "mock: HTTP infrastructure test; no model YAML required"
        echo "cpu: CPU-built vLLM SIF and CPU-compatible YAML required"
        echo "gpu: GPU-built vLLM SIF, YAML and positive GPU_COUNT required"
        exit 0
    endif
endif
if ($#argv < 2) then
    echo "Usage: csh run_vllm.sh mock|cpu|gpu profile [gpu_count]"
    exit 2
endif
# Resolve settings relative to this script, not the caller's working directory.
set script_path = "`readlink -f "$0"`"
set settings_file = "$script_path:h/settings.csh"
if (! -r "$settings_file") then
    echo "Missing settings: $settings_file (copy settings.example.csh first)"
    exit 2
endif
source "$settings_file"
if ($status != 0) exit 2
if (! $?profile_dir) then
    echo "Set profile_dir in settings.csh"
    exit 2
endif
source "$singularity_env"
if ($status != 0) exit 2
source "$lsf_env"
if ($status != 0) exit 2
set mode = "$argv[1]"
set profile = "$argv[2]"
set gpu_args = ()
if ("$mode" == "gpu") then
    if ($#argv != 3) then
        echo "ERROR: GPU count is required. Usage: csh run_vllm.sh gpu PROFILE GPU_COUNT"
        exit 2
    endif
    set gpu_count = "$argv[3]"
    echo "$gpu_count" | grep -Eq '^[1-9][0-9]*
else if ("$mode" != "cpu" && "$mode" != "mock") then
    echo "ERROR: Unknown mode. Use mock, cpu or gpu."
    exit 2
else if ($#argv != 2) then
    echo "ERROR: mock and cpu accept only MODE PROFILE."
    exit 2
endif
mkdir -p "$shared_root/logs" "$shared_root/registry"
bsub -q "$queue" -n "$slots" -R "span[hosts=1]" -W 00:30 -J "vllm_$profile" -o "$shared_root/logs/%J.out" -e "$shared_root/logs/%J.err" $gpu_args:q bash "$shared_root/wrapper/lsf_vllm_serve.sh" "$shared_root" "$image" "$mode" "$profile" "$profile_dir"
exit $status

    if ($status != 0) then
        echo "ERROR: GPU_COUNT must be a positive integer."
        exit 2
    endif
    set gpu_args = ( -gpu "num=${gpu_count}:mode=exclusive_process" )
else if ("$mode" != "cpu" && "$mode" != "mock") then
    exit 2
endif
mkdir -p "$shared_root/logs" "$shared_root/registry"
bsub -q "$queue" -n "$slots" -R "span[hosts=1]" -W 00:30 -J "vllm_$profile" -o "$shared_root/logs/%J.out" -e "$shared_root/logs/%J.err" $gpu_args:q bash "$shared_root/wrapper/lsf_vllm_serve.sh" "$shared_root" "$image" "$mode" "$profile" "$profile_dir"
exit $status
