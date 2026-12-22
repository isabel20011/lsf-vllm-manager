# Copy to settings.csh and edit locally once.
set singularity_env = "/path/to/singularity/env.csh"
set lsf_env = "/path/to/lsf/conf/cshrc.lsf"
set shared_root = "/path/to/shared/lsf-vllm-manager"
set profile_dir = "/path/to/existing/vllm/profiles"
set model_dir = "/path/to/existing/models"
set image_dir = "/path/to/existing/images"
set cpu_image = "vllm-cpu.sif"
set gpu_image = "vllm-gpu.sif"
set mock_image = "$gpu_image"
set queue = "normal"
set slots = 4

# Optional profile directories; selection is explicit via -l / -e.
set lsf_profile_dir = "$shared_root/lsf-profiles"
set env_profile_dir = "$shared_root/env-profiles"
