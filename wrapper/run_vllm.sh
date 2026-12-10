#!/bin/csh -f
# Usage: csh run_vllm.sh mock|cpu|gpu PROFILE [GPU_COUNT]
if ($#argv == 1) then
    if ("$argv[1]" == "--help" || "$argv[1]" == "-h") then
        echo "Usage: csh run_vllm.sh mock|cpu|gpu PROFILE [GPU_COUNT]"
        echo "Run without arguments to list available profiles."
        exit 0
    endif
endif
set script_path = `readlink -f "$0"`
set script_dir = "$script_path:h"
set settings_file = "$script_dir/settings.csh"
if (! -r "$settings_file") then
    echo "ERROR: Missing settings: $settings_file"
    exit 2
endif
source "$settings_file"
if ($status != 0) exit 2
if (! $?profile_dir) then
    echo "ERROR: Set profile_dir in settings.csh"
    exit 2
endif
if ($#argv == 0) then
    echo "Usage: csh run_vllm.sh mock|cpu|gpu PROFILE [GPU_COUNT]"
    echo "Available profiles (copy a name without .yaml):"
    if (! -d "$profile_dir") then
        echo "ERROR: Profile directory not found: $profile_dir"
        exit 2
    endif
    find -L "$profile_dir" -maxdepth 1 -type f -name "*.yaml" -printf "%f\n" | sort | sed "s/[.]yaml$//"
    exit 0
endif
if ($#argv < 2) then
    echo "ERROR: Usage: csh run_vllm.sh mock|cpu|gpu PROFILE [GPU_COUNT]"
    exit 2
endif
set mode = "$argv[1]"
set profile = "$argv[2]"
set gpu_args = ()
if ("$mode" == "gpu") then
    if ($#argv != 3) then
        echo "ERROR: GPU count is required."
        exit 2
    endif
    set gpu_count = "$argv[3]"
    echo "$gpu_count" | grep -Ex '[1-9][0-9]*' > /dev/null
    if ($status != 0) then
        echo "ERROR: GPU_COUNT must be a positive integer."
        exit 2
    endif
    set gpu_args = ( -gpu "num=${gpu_count}:mode=exclusive_process" )
else if ("$mode" != "cpu" && "$mode" != "mock") then
    echo "ERROR: Unknown mode."
    exit 2
else if ($#argv != 2) then
    echo "ERROR: mock and cpu accept only MODE PROFILE."
    exit 2
endif
if (! $?model_dir || ! $?image_dir || ! $?cpu_image || ! $?gpu_image || ! $?mock_image) then
    echo "ERROR: Update settings.csh using settings.example.csh (model_dir, image_dir, cpu_image, gpu_image, mock_image)."
    exit 2
endif
if ("$mode" == "cpu") then
    set image = "$image_dir/$cpu_image"
else if ("$mode" == "gpu") then
    set image = "$image_dir/$gpu_image"
else
    set image = "$image_dir/$mock_image"
endif
if (! -r "$image") then
    echo "ERROR: Image not readable: $image"
    exit 2
endif
if ("$mode" != "mock") then
    if (! -r "$profile_dir/$profile.yaml" || ! -d "$model_dir") then
        echo "ERROR: Profile or model directory not accessible."
        exit 2
    endif
endif
source "$singularity_env"
if ($status != 0) exit 2
source "$lsf_env"
if ($status != 0) exit 2
mkdir -p "$shared_root/logs" "$shared_root/registry"
if ($status != 0) exit 2
bsub -q "$queue" -n "$slots" -R "span[hosts=1]" -W 00:30 -J "vllm_$profile" -o "$shared_root/logs/%J.out" -e "$shared_root/logs/%J.err" $gpu_args:q bash "$shared_root/wrapper/lsf_vllm_serve.sh" "$shared_root" "$image" "$mode" "$profile" "$profile_dir" "$model_dir"
exit $status
