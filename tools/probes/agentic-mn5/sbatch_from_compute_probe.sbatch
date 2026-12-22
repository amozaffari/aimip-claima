#!/bin/bash
# Probe 4: can a compute node submit a Slurm job (sbatch) on MN5? An aimip tool server
# would live on a compute node and may need to call sbatch for the climate runs.
# It submits one tiny job that just prints a line and exits.
#SBATCH --account=ehpc1164
#SBATCH --qos=acc_ehpc
#SBATCH --job-name=probe-sbatch-from-compute
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=20
#SBATCH --time=00:05:00
#SBATCH --output=/gpfs/projects/bsc32/%u/aimip-claima-probes/logs/%x-%j.out
set -uo pipefail
DIR=/gpfs/projects/bsc32/$USER/aimip-claima-probes
mkdir -p "$DIR"
echo "probe=sbatch_from_compute job=${SLURM_JOB_ID} host=$(hostname) $(date -u +%FT%TZ)"
echo "sbatch_version=$(sbatch --version 2>&1 | head -1)"

cat > "$DIR/nested_job.sbatch" <<'SB'
#!/bin/bash
#SBATCH --account=ehpc1164
#SBATCH --qos=acc_ehpc
#SBATCH --job-name=probe-nested
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=20
#SBATCH --time=00:02:00
#SBATCH --output=/gpfs/projects/bsc32/%u/aimip-claima-probes/logs/nested-%j.out
echo "NESTED_JOB_OK host=$(hostname) job=${SLURM_JOB_ID} from_job=${SLURM_JOB_ID}"
SB

out=$(sbatch "$DIR/nested_job.sbatch" 2>&1)
rc=$?
echo "SBATCH_RC=$rc"
echo "SBATCH_OUT=$out"
if [ "$rc" -eq 0 ]; then
  echo "RESULT=sbatch_from_compute SUBMIT_OK"
else
  echo "RESULT=sbatch_from_compute SUBMIT_FAIL"
fi
