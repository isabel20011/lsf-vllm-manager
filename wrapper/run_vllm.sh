#!/bin/csh -f
# Usage: csh run_vllm.sh mock|cpu|gpu profile [gpu_count]
if ($#argv < 2) then
    echo "Usage: csh run_vllm.sh mock|cpu|gpu profile [gpu_count]"
    exit 2
endif
if (! $?LSF_VLLM_SETTINGS) then
    echo "Set LSF_VLLM_SETTINGS to absolute settings.csh path"
    exit 2
endif
source "$LSF_VLLM_SETTINGS"
source "$singularity_env"
source "$lsf_env"
set mode = "$argv[1]"
set profile = "$argv[2]"
set gpu_args = ()
if ("$mode" == "gpu") then
    if ($#argv != 3) exit 2
    set gpu_args = ( -gpu "num=$argv[3]:mode=exclusive_process" )
else if ("$mode" != "cpu" && "$mode" != "mock") then
    exit 2
endif
mkdir -p "$shared_root/logs" "$shared_root/registry"
bsub -q "$queue" -n "$slots" -R "span[hosts=1]" -W 00:30 -J "vllm_$profile" -o "$shared_root/logs/%J.out" -e "$shared_root/logs/%J.err" $gpu_args:q bash "$shared_root/wrapper/lsf_vllm_serve.sh" "$shared_root" "$image" "$mode" "$profile"
exit $status
