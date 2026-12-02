#!/bin/bash
# Body of every job-gN.sh: start one worker per GPU with srun and record the step's wall time.
set -uo pipefail
PREFIX=$1 UNITS=$2 LABEL=$3 NDIRS=${4:-32}
OUT=/gpfs/scratch/bsc32/$USER/aimip-scaling/results/${LABEL}-${SLURM_JOB_ID}
mkdir -p "$OUT"
N=$SLURM_NTASKS
GPN=$(( N < 4 ? N : 4 ))
{
  echo "label=$LABEL"; echo "prefix=$PREFIX"; echo "units=$UNITS"; echo "ndirs=$NDIRS"; echo "ntasks=$N"
  echo "nodes=$SLURM_JOB_NUM_NODES"; echo "nodelist=$SLURM_JOB_NODELIST"; echo "jobid=$SLURM_JOB_ID"
  echo "start=$(date +%s.%N)"
} > "$OUT/job.txt"
srun --ntasks="$N" --ntasks-per-node="$GPN" --cpus-per-task=20 --gres=gpu:"$GPN" --cpu-bind=cores \
  bash /gpfs/projects/bsc32/$USER/git/aimip-claima/bench/mn5-scaling/worker.sh "$PREFIX" "$UNITS" "$OUT" "$NDIRS"
rc=$?
{ echo "end=$(date +%s.%N)"; echo "srun_rc=$rc"; } >> "$OUT/job.txt"
exit $rc
