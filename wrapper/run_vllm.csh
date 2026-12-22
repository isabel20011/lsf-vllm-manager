#!/bin/csh -f
set script_path = `readlink -f "$0"`
set script_dir = "$script_path:h"
exec csh "$script_dir/run_vllm.sh" $argv:q
