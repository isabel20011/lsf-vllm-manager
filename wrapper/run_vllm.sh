#!/bin/csh -f
# Usage: csh run_vllm.csh MODEL_FILE [-m cpu|gpu|mock] [-g GPU_COUNT] [-l LSF_PROFILE] [-e ENV_PROFILE] [-i IMAGE.sif] [--submit-only]
if ($#argv == 1) then
    if ("$argv[1]" == "--help" || "$argv[1]" == "-h") then
        echo "Usage: csh run_vllm.csh MODEL_FILE [-m cpu|gpu|mock] [-g GPU_COUNT] [-l LSF_PROFILE] [-e ENV_PROFILE] [-i IMAGE.sif] [--submit-only]"
        echo "Default mode: cpu. GPU requires -m gpu -g GPU_COUNT."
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
set list_profiles = 0
if ($#argv == 0) set list_profiles = 1
if ($#argv == 1) then
    if ("$argv[1]" == "cpu" || "$argv[1]" == "gpu" || "$argv[1]" == "mock") set list_profiles = 1
endif
if ($list_profiles == 1) then
    echo ""
    echo "Usage: csh run_vllm.csh MODEL_FILE [-m cpu|gpu|mock] [-g GPU_COUNT] [-l LSF_PROFILE] [-e ENV_PROFILE] [-i IMAGE.sif] [--submit-only]"
    echo "Default mode: cpu. Enter complete filenames including extensions."
    echo ""
    echo "------------------------------------------------------------"
    echo "Model Profiles"
    echo "------------------------------------------------------------"
    echo "Path: $profile_dir"
    echo ""
    if (-d "$profile_dir") then
        find -L "$profile_dir" -maxdepth 1 -type f -name "*.yaml" -printf "%f\n" | sort
    else
        echo "(Directory not found)"
    endif
    echo ""
    echo "------------------------------------------------------------"
    echo "LSF Profiles (-l)"
    echo "------------------------------------------------------------"
    if ($?lsf_profile_dir) then
        echo "Path: $lsf_profile_dir"
        echo ""
        if (-d "$lsf_profile_dir") then
            find -L "$lsf_profile_dir" -maxdepth 1 -type f -name "*.csh" -printf "%f\n" | sort
        else
            echo "(Directory not found)"
        endif
    else
        echo "(Not configured)"
    endif
    echo ""
    echo "------------------------------------------------------------"
    echo "ENV Profiles (-e)"
    echo "------------------------------------------------------------"
    if ($?env_profile_dir) then
        echo "Path: $env_profile_dir"
        echo ""
        if (-d "$env_profile_dir") then
            find -L "$env_profile_dir" -maxdepth 1 -type f -name "*.env" -printf "%f\n" | sort
        else
            echo "(Directory not found)"
        endif
    else
        echo "(Not configured)"
    endif
    echo ""
    echo "------------------------------------------------------------"
    echo ""
    exit 0
endif
if ($#argv < 1) then
    echo "ERROR: Usage: csh run_vllm.csh MODEL_FILE [-m cpu|gpu|mock] [-g GPU_COUNT] [-l LSF_PROFILE] [-e ENV_PROFILE] [-i IMAGE.sif] [--submit-only]"
    exit 2
endif
set submit_only = 0
if ("$argv[$#argv]" == "--submit-only") then
    set submit_only = 1
    set last = $#argv
    @ last --
    set argv = ( $argv[1-$last]:q )
endif
if ($#argv < 1) exit 2
set mode = "cpu"
set profile = "$argv[1]"
set lsf_profile = ""
set env_profile = ""
set inline_env = "-"
set image_override = ""
set gpu_args = ()
set gpu_count = ""
shift argv
while ($#argv > 0)
    if ($#argv < 2) exit 2
    switch ("$argv[1]")
        case -m:
            set mode = "$argv[2]"
            breaksw
        case -g:
            set gpu_count = "$argv[2]"
            breaksw
        case -l:
            set lsf_profile = "$argv[2]"
            breaksw
        case -e:
            set env_profile = "$argv[2]"
            breaksw
        case -i:
            set image_override = "$argv[2]"
            echo "$image_override" | grep -Ex '[A-Za-z0-9][A-Za-z0-9_.-]*\.sif' > /dev/null
            if ($status != 0) exit 2
            breaksw
        case --env-json-b64:
            set inline_env = "$argv[2]"
            breaksw
        default:
            echo "ERROR: Unknown option $argv[1]"
            exit 2
    endsw
    shift argv
    shift argv
end
foreach value ("$profile" "$lsf_profile" "$env_profile")
    if ("$value" != "") then
        echo "$value" | grep -Ex '[A-Za-z0-9][A-Za-z0-9_.-]*' > /dev/null
        if ($status != 0) exit 2
    endif
end
if ("$profile" == "") exit 2
if ("$mode" == "gpu") then
    echo "$gpu_count" | grep -Ex '[1-9][0-9]*' > /dev/null
    if ($status != 0) exit 2
    set gpu_args = ( -gpu "num=${gpu_count}:mode=exclusive_process" )
else if ("$mode" != "cpu" && "$mode" != "mock") then
    exit 2
else if ("$gpu_count" != "") then
    echo "ERROR: -g requires -m gpu"
    exit 2
endif
set env_file = "-"
if ("$env_profile" != "") then
    if (! $?env_profile_dir) exit 2
    set env_file = "$env_profile_dir/$env_profile"
    if (! -r "$env_file") then
        echo "ERROR: Missing ENV profile: $env_file"
        exit 2
    endif
endif
if (! $?model_dir || ! $?image_dir || ! $?cpu_image || ! $?gpu_image || ! $?mock_image) then
    echo "ERROR: Update settings.csh using settings.example.csh (model_dir, image_dir, cpu_image, gpu_image, mock_image)."
    exit 2
endif
if ("$image_override" != "") then
    set image = "$image_dir/$image_override"
else if ("$mode" == "cpu") then
    set image = "$image_dir/$cpu_image"
else if ("$mode" == "gpu") then
    set image = "$image_dir/$gpu_image"
else
    set image = "$image_dir/$mock_image"
endif
if (! -f "$image" || ! -r "$image") then
    echo "ERROR: Image not readable: $image"
    exit 2
endif
if ("$mode" != "mock") then
    if (! -r "$profile_dir/$profile" || ! -d "$model_dir") then
        echo "ERROR: Profile or model directory not accessible."
        exit 2
    endif
endif
source "$singularity_env"
if ($status != 0) exit 2
source "$lsf_env"
if ($status != 0) exit 2
# Optional explicitly selected trusted LSF profile.
set resource_req = "span[hosts=1]"
set hostgroup = ""
set host_args = ()
if ("$lsf_profile" != "") then
    if (! $?lsf_profile_dir) then
        echo "ERROR: Set lsf_profile_dir in settings.csh"
        exit 2
    endif
    set resource_file = "$lsf_profile_dir/$lsf_profile"
    if (! -r "$resource_file") then
        echo "ERROR: Missing LSF resource profile: $resource_file"
        exit 2
    endif
    source "$resource_file"
    if ($status != 0) exit 2
    if (! $?queue || ! $?slots) then
        echo "ERROR: Incomplete LSF resource profile"
        exit 2
    endif
    echo "$slots" | grep -Ex '[1-9][0-9]*' > /dev/null
    if ($status != 0) exit 2
    echo "$queue" | grep -Ex '[A-Za-z0-9][A-Za-z0-9_.-]*' > /dev/null
    if ($status != 0) exit 2
    # Memory scheduling remains on hold.
endif
if ("$hostgroup" != "") then
    echo "$hostgroup" | grep -Ex '[A-Za-z0-9][A-Za-z0-9_.-]*' > /dev/null
    if ($status != 0) exit 2
    set host_args = ( -m "$hostgroup" )
endif
echo "VLLM_IMAGE=$image"
echo "LSF_HOSTGROUP=$hostgroup"
echo "`date '+%Y-%m-%dT%H:%M:%S%z'` LSF_RESOURCE_REQUEST queue=$queue slots=$slots $resource_req"
mkdir -p "$shared_root/logs" "$shared_root/registry"
if ($status != 0) exit 2
# Capture submission output and preserve the bsub exit status.
# Use a private temporary file; do not infer the ID from bjobs.
set submit_file = `mktemp`
if ($status != 0) exit 2
setenv LC_ALL C
bsub -q "$queue" -n "$slots" -R "$resource_req" -J "vllm_$profile" -o "$shared_root/logs/%J.log" -e "$shared_root/logs/%J.error" $host_args:q $gpu_args:q bash "$shared_root/wrapper/lsf_vllm_serve.sh" "$shared_root" "$image" "$mode" "$profile" "$profile_dir" "$model_dir" "$env_file" "$inline_env" >& "$submit_file"
set submit_status = $status
cat "$submit_file"
set jobid = `sed -n 's/^Job <\([0-9][0-9]*\)> is submitted.*/\1/p' "$submit_file"`
rm -f "$submit_file"
if ($submit_status != 0) exit $submit_status
if ($#jobid != 1) then
    echo "WARNING: Submission succeeded but Job ID could not be parsed. Check bjobs; do not resubmit blindly."
    exit 1
endif
echo "SUBMITTED_JOB_ID=$jobid"
if ($submit_only == 1) exit 0
set log_dir = `readlink -f "$shared_root/logs"`
echo "Job ID: $jobid"
echo "cat '$log_dir/$jobid.log'"
echo "cat '$log_dir/$jobid.error'"
echo "bjobs -l $jobid"
echo "bpeek -f $jobid"
echo "Waiting for RUN (Ctrl+C stops local monitoring, not the LSF job)."
onintr stop_monitor
set misses = 0
while (1)
    set job_state = `bjobs -noheader -o stat "$jobid" | awk 'NF == 1 {print $1}'`
    if ($#job_state == 1) then
        set misses = 0
        echo "Job $jobid status: $job_state"
        if ("$job_state" == "RUN") then
            bpeek -f "$jobid"
            set peek_status = $status
            echo "bpeek returned ($peek_status). Rechecking job state in 5 seconds."
            # RUN may precede availability of the remote spool. Reconnect
            # even after a clean bpeek exit while the job remains active.
        endif
        if ("$job_state" == "DONE" || "$job_state" == "EXIT" || "$job_state" == "ZOMBI") then
            bjobs -l "$jobid"
            echo "Final stdout (last 100 lines, if available):"
            if (-r "$log_dir/$jobid.log") tail -n 100 "$log_dir/$jobid.log"
            echo "Final stderr (last 100 lines, if available):"
            if (-r "$log_dir/$jobid.error") tail -n 100 "$log_dir/$jobid.error"
            echo "If files are not yet staged, use the printed cat commands later."
            if ("$job_state" == "DONE") exit 0
            exit 1
        endif
    else
        @ misses ++
        if ($misses >= 6) then
            echo "Unable to query job status. Checking job history before stopping monitoring."
            bhist -l "$jobid"
            if (-r "$log_dir/$jobid.log") tail -n 100 "$log_dir/$jobid.log"
            if (-r "$log_dir/$jobid.error") tail -n 100 "$log_dir/$jobid.error"
            exit 1
        endif
    endif
    sleep 5
end
stop_monitor:
echo "Monitoring stopped. Job was not cancelled. Resume: bpeek -f $jobid"
exit 130
