#!/bin/bash
# One task = one GPU: runs units P, P+N, P+2N, ... one after another (unit u uses run dir PREFIX-(u mod NDIRS))
# and samples its GPU once per second. NDIRS (default 32) run dirs exist: PREFIX-00 .. PREFIX-(NDIRS-1).
set -uo pipefail
PREFIX=$1 UNITS=$2 OUT=$3 NDIRS=${4:-32}
AIMIP=/gpfs/projects/bsc32/$USER/aimip/bin/aimip
RUNS=/gpfs/scratch/bsc32/$USER/aimip-runs
P=$SLURM_PROCID; N=$SLURM_NTASKS; L=$SLURM_LOCALID
UUID=$(nvidia-smi --query-gpu=uuid --format=csv,noheader | sed -n "$((L+1))p" | tr -d ' ')
export CUDA_VISIBLE_DEVICES=$UUID
T=$OUT/task-$(printf %02d "$P")
nvidia-smi -i "$UUID" --query-gpu=timestamp,utilization.gpu,utilization.memory,memory.used,power.draw,clocks.sm \
  --format=csv,noheader,nounits -lms 1000 > "$T.gpu.csv" 2>/dev/null &
SMI=$!
echo "task=$P host=$(hostname) gpu=$UUID localid=$L" > "$T.txt"
for ((u=P; u<UNITS; u+=N)); do
  d=$RUNS/$PREFIX-$(printf %02d $((u % NDIRS)))
  U=$T.u$(printf %02d "$u")
  t0=$(date +%s.%N)
  "$AIMIP" exec-fme "$d" > "$U.out" 2> "$U.err"
  rc=$?
  t1=$(date +%s.%N)
  echo "unit=$u dir=$d t0=$t0 t1=$t1 rc=$rc" >> "$T.txt"
done
kill "$SMI" 2>/dev/null; wait "$SMI" 2>/dev/null
exit 0
