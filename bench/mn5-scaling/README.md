# Inference scaling of AI climate emulators on MareNostrum 5 ACC

Strong and weak scaling of inference with two AI climate emulators, ACE2-ERA5 and ArchesWeatherGen, run through
the aimip-claima command-line tool on MareNostrum 5 (MN5) ACC nodes (4 × NVIDIA H100 64 GB per node), with GPU
utilisation and energy. Measured 2–6 December 2026 on 1–32 nodes (1–128 GPUs): 28 jobs, 1,404 runs, all completed.

**Report:** [`report/scaling-report.pdf`](report/scaling-report.pdf) (one page; Word version
[`report/scaling-report.docx`](report/scaling-report.docx)). **Data:** [`results/`](results/).

![Inference scaling on MN5 ACC: weak-scaling efficiency, throughput and GPU utilisation on 1-128 H100 GPUs](results/fig6_inference_scaling.png)

## Results

Each GPU runs its own independent simulations (ensemble members, start dates, years), the way AIMIP experiments are
produced; a single simulation is not split across GPUs. One ACE2-ERA5 run is 1460 six-hourly steps (1 simulated
year), one ArchesWeatherGen run is 30 daily steps. *Strong scaling*: a fixed set of 32 runs on 1–32 GPUs.
*Weak scaling*: 2 runs per GPU on 1–128 GPUs. Times are whole-job wall times, including model loading, input checks
and output writing.

| | ACE2-ERA5 | ArchesWeatherGen |
|---|---|---|
| Weak-scaling efficiency, 1 → 128 GPUs | 86–101 % (98 % at 128) | 81–97 % (81 % at 128) |
| Simulated years per day at 128 GPUs | 54,136 | 5,255 |
| Strong scaling, 1 → 32 GPUs | 21.7× of 32 (68 %) | 16.8× of 32 (53 %) |
| GPU utilisation while computing | 90–96 % | 99 % |
| Model computation per run | about 93 s at every scale | about 83 s at every scale |
| GPU memory per run | 6.2 GiB | 5.4 GiB |
| GPU board energy per simulated year | 0.014 kWh | 0.16 kWh |

- **Near-ideal weak scaling.** The computation per run does not change with the number of concurrent runs, so runs on
  different GPUs and nodes do not slow each other down. The lower points (ACE2-ERA5 86 % at 64 GPUs,
  ArchesWeatherGen 81 % at 128) come from longer start-up while up to 256 runs read their inputs from the parallel
  file system at once. The ACE2-ERA5 point at 4 GPUs (121 %) ran on a node whose file cache already held the inputs.
- **Efficient GPU use.** While the model computes the GPU is 90–99 % busy, and the energy per simulated year does not
  grow with scale.
- **Strong-scaling loss is start-up, not the model.** Each run loads the model and checks its input files (19 GB of
  forcing for ACE2-ERA5); the first run on a node reads them from the parallel file system (ACE2-ERA5: 217 s per run
  against 166 s for later runs; ArchesWeatherGen: 176 s against 99 s). Longer runs per GPU spread this one-off cost.
- **Cost for planning.** A one-year ACE2-ERA5 run takes 200 s of wall time on average: 1.39–1.42 node-hours per 100
  simulated years on 1–128 GPUs.

GPU figures come from `nvidia-smi` samples (once per second per GPU); energy is GPU board energy only (Slurm energy
accounting is not available on MN5 ACC).

| File | Content |
|---|---|
| [`results/summary.csv`](results/summary.csv), [`summary.json`](results/summary.json) | one row per job: GPUs, wall time, throughput, efficiency, GPU utilisation, power, memory, energy |
| [`results/runs.csv`](results/runs.csv) | one row per run: wall time split into model compute, model set-up and other time |
| [`results/fig1_strong_scaling.png`](results/fig1_strong_scaling.png) … [`fig5_report_summary.png`](results/fig5_report_summary.png) | strong and weak scaling, time per run, GPU use and energy, report summary |
| [`results/fig6_inference_scaling.png`](results/fig6_inference_scaling.png) | the figure above |

## How to reproduce

### How it works

- A *unit* is one prepared aimip run dir, executed with `aimip exec-fme <dir>` (which also dispatches emulator models).
- `job-gN.sh` asks for N GPUs (1–3: one node; 4 and more: N/4 full nodes) and starts one `worker.sh` per GPU with
  `srun`. Task P runs units P, P+N, P+2N, … one after another; unit u uses run dir `PREFIX-(u mod NDIRS)`.
- Each worker pins its GPU by UUID and samples it once per second with `nvidia-smi` (utilisation, memory, power, SM clock).
- Jobs of the same size share a name and `--dependency=singleton`, so jobs that reuse run dirs never overlap.

Paths assume the MN5 layout `/gpfs/projects/bsc32/$USER/{aimip,git/aimip-claima}` and
`/gpfs/scratch/bsc32/$USER/{aimip-runs,aimip-scaling}`; edit them for another user group.

### Steps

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
model set-up and other time), `summary.json` and the figures `fig1`–`fig6`. For each label it keeps the
latest job. `results/` holds the output for the runs of 2–6 December 2026. More detail:
[`docs/mn5.md`](../../docs/mn5.md).
