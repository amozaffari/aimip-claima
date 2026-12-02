# Inference scaling on MN5 ACC

Strong and weak scaling of aimip inference (ACE2-ERA5, ArchesWeatherGen) on MareNostrum 5 ACC nodes
(4 H100 per node), with per-GPU utilisation, power and energy. Results and discussion: [`docs/mn5.md`](../../docs/mn5.md),
one-page report: [`report/scaling-report.pdf`](report/scaling-report.pdf).

## How it works

- A *unit* is one prepared aimip run dir, executed with `aimip exec-fme <dir>` (which also dispatches emulator models).
- `job-gN.sh` asks for N GPUs (1–3: one node; 4 and more: N/4 full nodes) and starts one `worker.sh` per GPU with
  `srun`. Task P runs units P, P+N, P+2N, … one after another; unit u uses run dir `PREFIX-(u mod NDIRS)`.
- Each worker pins its GPU by UUID and samples it once per second with `nvidia-smi` (utilisation, memory, power, SM clock).
- Jobs of the same size share a name and `--dependency=singleton`, so jobs that reuse run dirs never overlap.

Paths assume the MN5 layout `/gpfs/projects/bsc32/$USER/{aimip,git/aimip-claima}` and
`/gpfs/scratch/bsc32/$USER/{aimip-runs,aimip-scaling}`; edit them for another user group.

## Steps

```bash
# 1. On a login node: prepare run dirs (32 per model; prep2.sh adds 32..127 for the 64/128-GPU weak runs)
bash bench/mn5-scaling/prep.sh

# 2. Submit (arguments: PREFIX UNITS LABEL [NDIRS])
#    strong scaling: 32 units on N GPUs        weak scaling: 2 units per GPU
sbatch -A <account> -q <qos> bench/mn5-scaling/job-g8.sh scal-ace 32 ace-strong-g8
sbatch -A <account> -q <qos> bench/mn5-scaling/job-g8.sh scal-ace 16 ace-weak-g8

# 3. Copy results/<label>-<jobid>/ back and analyse (needs matplotlib and numpy)
python bench/mn5-scaling/analyze.py <results-dir> <out-dir>
```

`analyze.py` writes `summary.csv` (one row per job), `runs.csv` (one row per run, split into model compute,
model set-up and other time), `summary.json` and the figures `fig1`–`fig5`. For each label it keeps the
latest job. `results/` holds the output for the 2026-12-02 runs.
