#!/bin/bash
# Login node: prepare run dirs 32..127 per model (no submission), 6 aimip processes at a time.
set -uo pipefail
export A=/gpfs/projects/bsc32/$USER/aimip/bin/aimip
mkdir -p /gpfs/scratch/bsc32/$USER/aimip-scaling/logs /gpfs/scratch/bsc32/$USER/aimip-scaling/results
one() {
  local m=$1 i=$2
  if [ "$m" = ace ]; then
    "$A" run ace2-era5 --start 1979-01-01T00:00:00 --steps 1460 --name scal-ace-$i --qos acc_debug --time 00:30:00 --no-fetch --submit > /dev/null 2>/gpfs/scratch/bsc32/$USER/aimip-scaling/logs/prep-$m-$i.err
  else
    "$A" run archesweathergen --start 1978-09-30T00:00:00 --steps 30 --name scal-awg-$i --qos acc_debug --time 00:30:00 --no-fetch --submit > /dev/null 2>/gpfs/scratch/bsc32/$USER/aimip-scaling/logs/prep-$m-$i.err
  fi
  echo "$m $i rc=$?"
}
export -f one
for m in ace awg; do for i in $(seq 32 127); do echo "$m $i"; done; done | xargs -P 6 -L 1 bash -c 'one "$0" "$1"'
echo PREP_DONE
