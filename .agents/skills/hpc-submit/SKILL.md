---
name: hpc-submit
description: Submit an aimip-claima SLURM job (emulator run, install check) on MareNostrum 5 (MN5) ACC GPU nodes, or prepare one. Use when asked to run, launch or submit an emulator run or job on MN5 or the HPC.
---

# Submit a job on MN5

Submitting spends the user's allocation: prepare and show the plan first, submit only what the user asked for.

## State (2026-11-28)

Set up and tested (details: `docs/mn5.md`, branch `mn5-support`; `$USER` in paths is the MN5 user name):
- Native install at `/gpfs/projects/bsc32/$USER/aimip` (launcher `bin/aimip`, `site.json` from the
  `mn5` preset: no partition, QOS `acc_ehpc`, no `--mem`, 1 GPU + 20 cores, account `ehpc819`). Repo copy:
  `/gpfs/projects/bsc32/$USER/git/aimip-claima`. Run root `/gpfs/scratch/bsc32/$USER/aimip-runs`.
- All models with downloadable inputs are fetched and each ran one test job on `acc_debug` (2026-11-27/28,
  table in `docs/mn5.md`). Not run: `md-1.5` (needs `--ic`), `camulator` and `spherical-dyffusion` (need
  `--with-camulator` / `--with-sdyff`).
- Fetch on MN5ACC4 with `HF_HUB_DISABLE_XET=1` (Xet downloads burn the 300 s CPU limit); rerun a fetch that
  exits 137. Run the test suite one file per process on login nodes.
- First job 49144909 (`ace2-era5`, 8 steps, `acc_debug`) completed on 2026-11-17.
- Speed: job 49420823 (`ace2-era5`, 124 steps, `acc_ehpc`) took 2 min 15 s; 0.085 s per step on one H100.
- Upstream merged into `mn5-support` on 2026-11-26 and reinstalled on MN5 (451 tests pass there).
- QOS rule from the user: use `acc_debug` for jobs under 2 h whenever no job of the user is in it
  (`squeue --me`), otherwise `acc_ehpc`. Never cancel another session's job to free the slot.

There is no launch script for `mn5 submit` (`MN5_DEFAULT_SCRIPT` is empty). Jobs go through aimip itself,
so its plan digest and job-script checks apply: on MN5ACC4 over `ssh MN5ACC4` (allowed in
`.claude/settings.local.json`; `mn5 run` refuses these commands, do not get around that filter).

What the MN5 path has to respect:
- Compute nodes and glogin/alogin1 are **offline**; only MN5ACC4 (alogin4) has internet. Model
  downloads (`aimip fetch -m MODEL`, Hugging Face, Zenodo, ARCO-ERA5) must run on MN5ACC4 before the
  job (`nohup setsid`, log on scratch); the job itself must not download.
- Login nodes kill processes after 300 s of CPU time (a 20 GiB fetch used about 95 s).
- MN5 refuses any job that sets `--mem` (memory comes at 8 GB per core); keep `mem` empty.
- Queue from the time limit: `acc_debug` up to 2 h (one job per user), `acc_ehpc` beyond. The first
  job was charged `billing=40` (its CPUs), not a whole node.

## Steps (if the user only asked to prepare or check, stop after 2)

1. On MN5ACC4: `aimip run MODEL … --name NAME --qos acc_debug --time HH:MM:SS --submit --no-fetch`
   (prepares the run directory and `job.sbatch`, submits nothing). Show the plan card.
2. `sbatch --test-only job.sbatch` in the run directory: Slurm checks the request without queueing it.
3. Ask the user first if the job is long (> 2 h), multi-node, one of many, or on another account. Then
   `aimip submit <run dir>` and report the job id and run directory.
4. Follow it with `mn5 wait JOBID`, again while `STATE=` is `PENDING`/`RUNNING`; then check
   `slurm-JOBID.err` and the outputs in the run directory. Report only what was printed.

Code changes reach the MN5 install only after `hpc-push` and a reinstall
(`<prefix>/venv/bin/pip install --no-deps --force-reinstall .` in the repo copy).
