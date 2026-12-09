#!/usr/bin/env bash
#SBATCH --job-name=emdb-molstar
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=8G
#SBATCH --time=01:00:00
#SBATCH --output=molstar-%j.out
#SBATCH --error=molstar-%j.err

set -euo pipefail

if (( $# < 2 )); then
    echo "Usage: sbatch $0 IMAGE.sif PROJECT_DIRECTORY [renderer options...]" >&2
    exit 2
fi

image_path=$(realpath -- "$1")
project_dir=$(realpath -- "$2")
shift 2
[[ -f "$image_path" ]] || { echo "Container not found: $image_path" >&2; exit 2; }
[[ -d "$project_dir" ]] || { echo "Project directory not found: $project_dir" >&2; exit 2; }

container_runtime=${CONTAINER_RUNTIME:-}
if [[ -z "$container_runtime" ]]; then
    if command -v apptainer >/dev/null 2>&1; then
        container_runtime=apptainer
    elif command -v singularity >/dev/null 2>&1; then
        container_runtime=singularity
    else
        echo "Load your site's Apptainer or Singularity module before submitting this job." >&2
        exit 2
    fi
fi
command -v "$container_runtime" >/dev/null 2>&1 || { echo "Runtime not found: $container_runtime" >&2; exit 2; }

# Private browser profiles/caches go on node-local scratch rather than home/NFS.
scratch_base=${SLURM_TMPDIR:-${TMPDIR:-/tmp}}
[[ -d "$scratch_base" && -w "$scratch_base" ]] || { echo "Scratch is not writable: $scratch_base" >&2; exit 2; }
job_tmp=$(mktemp -d "${scratch_base%/}/emdb-molstar.${SLURM_JOB_ID:-local}.XXXXXX")
trap 'rm -rf -- "$job_tmp"' EXIT

printf 'Job: %s | Node: %s | CPUs: %s\n' "${SLURM_JOB_ID:-local}" "$(hostname)" "${SLURM_CPUS_PER_TASK:-4}"
printf 'Image: %s\nProject: %s\nScratch: %s\n' "$image_path" "$project_dir" "$job_tmp"

# One renderer per task; Chromium and FFmpeg inherit the task's CPU affinity.
# Relative --mrc/--model/--outdir paths are resolved inside PROJECT_DIRECTORY.
# Use --outdir results to keep output and temporary movie frames on this bind.
srun --ntasks=1 --cpus-per-task="${SLURM_CPUS_PER_TASK:-4}" --cpu-bind=cores \
    "$container_runtime" run --cleanenv \
    --bind "$project_dir:/work" --bind "$job_tmp:/tmp" --pwd /work \
    "$image_path" "$@"
