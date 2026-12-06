# Running aimip on MareNostrum 5 (BSC)

This page lists what had to change for `aimip` to run on MareNostrum 5 (MN5), and how it was installed there. The
changes are opt-in through `site.json`: on every other site `aimip` behaves exactly as before.

## Why MN5 needed changes

MN5 differs from the clusters `aimip` was written for (Levante, generic Slurm) in three ways.

1. **Group directories are writable by the whole group.** Every user directory sits in a root-owned directory of
   its Unix group that all members can write, without a sticky bit:

   ```text
   drwxrws---  root       bsc32  /gpfs/scratch/bsc32
   drwxr-sr-x  bsc032013  bsc32  /gpfs/scratch/bsc32/bsc032013
   ```

   The same holds for `/gpfs/projects/<group>` and for the EuroHPC project groups (`/gpfs/scratch/ehpc819`, …).
   `aimip` refuses to prepare or submit a run when any directory above the run directory is writable by other users
   without a sticky bit (another user could rename the run directory away and put their own in its place). On MN5
   that rule refused every location with room for model output; only the home directory passed, and its quota is
   80 GB.

2. **Jobs are placed by QOS, not by partition.** An MN5 job names its account and QOS (`acc_ehpc`: up to 3 days;
   `acc_debug`: up to 2 h, one job at a time) and no partition; the QOS selects the accelerated partition. `aimip`
   required a partition in every job script and could not write a `--qos` line.

3. **Jobs may not ask for memory.** MN5 gives memory per core (8 GB per core on the accelerated nodes, so 160 GB
   for 20 cores) and refuses any job that sets `--mem`:
   `sbatch: error: You cannot submit a job requesting memory parameters, memory is automatically set for each asked cpu`.
   `aimip` wrote `#SBATCH --mem=64G` into every job script.

## The modifications

| # | change | files |
|---|---|---|
| 1 | `site.json` may list `trusted_group_parents`: root-owned group directories that are accepted above a run directory. A listed directory passes only if, when checked, it is owned by root and writable by its group but **not** by everyone; every other directory in the path is checked as before. An empty list (the default) keeps the strict rule. | `src/aimip/submit.py` (`trusted_group_parents`, `is_trusted_group_parent`, `check_ancestry`), `src/aimip/services/core.py` (`_check_existing_ancestry`, `doctor` hint), `src/aimip/site_config.py` |
| 2 | New Slurm setting `qos`: `site.json` `sbatch.qos`, `--qos` on `plan`/`run`/`ic spin` (`--qos none` drops it), `qos:` in `--config` files and in the web UI's resources. The job script gets `#SBATCH --qos=…`. | `src/aimip/site_config.py`, `src/aimip/runner.py` (`SlurmOptions`, `render_sbatch_script`, manifest), `src/aimip/emu.py` (manifest), `src/aimip/cli.py`, `src/aimip/services/cards.py`, `src/aimip/ui/server.py`, `src/aimip/completion.py` |
| 3 | The partition may be empty (or `"none"`) when a QOS is given; then no `#SBATCH --partition` line is written. Without a QOS a partition is still required. | `src/aimip/site_config.py`, `src/aimip/runner.py` |
| 4 | The submit gates accept `#SBATCH --qos=`: the Python gate used by native installs and the shell gate in the container wrapper, which must stay identical (the test suite checks this). | `src/aimip/submit.py` (`ALLOWED_SBATCH_KEYS`), `container/aimip-wrapper.in`, `tests/wrapper/gate_cases.json` |
| 5 | The QOS is part of the plan a person approves: it is in the plan's resources and digest and on the plan card. It is added only when set, so digests on sites without a QOS are unchanged. | `src/aimip/services/core.py`, `src/aimip/services/cards.py` |
| 6 | Preset `mn5`: no partition, QOS `acc_ehpc`, no `mem`, one GPU with 20 cores (MN5 asks for 20 cores per GPU), run root and trusted group directories for BSC Earth Sciences (`bsc32`). | `install/presets/mn5.json`, `SiteConfig.preset("mn5")`, `aimip site init --preset mn5` |
| 7 | `mem` may be empty (or `"none"`, also `--mem none`): then no `#SBATCH --mem` line is written. The `mn5` preset has no `mem`. | `src/aimip/site_config.py`, `src/aimip/runner.py`, `src/aimip/cli.py` |
| 8 | Tests for all of the above. | `tests/test_mn5.py` |
| 9 | `aimip fetch` hashes each file once per call. It used to hash most files two or three times (the "already staged?" scan, the download step, the rebuild check, the final check against the lock, `registry.json`); for the models with 24–39 GiB of forcing that went past the login nodes' 300 s CPU limit every time. The memo lives only for one `run_setup` call and is keyed by the file's device, inode, size, mtime and ctime, so a changed file is hashed again. | `src/aimip/setup_data.py` (`sha256_file`, `_sha256_memo_scope`, `run_setup`), `tests/test_mn5.py` |

Not changed:

- **The container wrapper's directory check.** `container/aimip-wrapper.in` does not read `trusted_group_parents`, so
  container mode still refuses MN5's group directories. MN5 has no Apptainer and the image for this development
  version is not published, so the MN5 install is native.
- **`agent/security.py`.** It checks the files that hold the agent's credentials, which belong in the home directory.

## Install on MN5

Only the login node `alogin4` (`MN5ACC4`) reaches the internet; compute nodes and the other login nodes do not.
Login nodes stop any process after 300 s of CPU time. A native install without `--with-emu` fits within that limit:
the pip installs and the 341-test suite each took under 300 s.

```bash
# on alogin4, in the repository copy
export PIP_CACHE_DIR=/gpfs/scratch/bsc32/$USER/.cache/pip   # the home quota is 80 GB: keep caches off it
nohup setsid bash install/install-native.sh --prefix /gpfs/projects/bsc32/$USER/aimip --site mn5 \
    --account ehpc819 --run-root /gpfs/scratch/bsc32/$USER/aimip-runs \
    --python /apps/GPP/MINICONDA/24.1.2/bin/python3.12 > /gpfs/scratch/bsc32/$USER/aimip-install.log 2>&1 &
/gpfs/projects/bsc32/$USER/aimip/bin/aimip doctor
```

For another group, edit `run_root` and `trusted_group_parents` in `<prefix>/site.json` (for example
`/gpfs/scratch/ehpc819`). An install made with `--site generic-slurm` can be switched by adding to its `site.json`:
`"qos": "acc_ehpc"`, `"partition": ""` and `"mem": ""` in `sbatch`, `"cpus_per_task": 20`, and
`"trusted_group_parents": ["/gpfs/scratch/bsc32", "/gpfs/projects/bsc32"]`.

## Running

- Download models on `alogin4` before submitting (`aimip fetch -m ace2-era5`); jobs cannot download.
- Set `HF_HUB_DISABLE_XET=1` before `aimip fetch`. Hugging Face's Xet transfer uses about one CPU second per
  second, so a download longer than about 5 minutes is stopped by the 300 s CPU limit; plain HTTP uses much less
  CPU. A stopped fetch (exit code 137) can be rerun: files already downloaded are kept.
- `aimip run … --qos acc_debug --time 00:30:00` for short tests (one job at a time), the default `acc_ehpc` otherwise.
- The first job recorded `billing=40` (its 40 CPUs), not a whole node; check your project's accounting rules.

## First MN5 job (2026-11-17)

`aimip run ace2-era5 --start 1979-01-01T00:00:00 --steps 8 --name mn5-check --qos acc_debug --time 00:30:00 --submit`
then `aimip submit`: job 49144909 completed (exit 0) in 7 min 11 s on one H100 (`cuda:0`), with all outputs written.

- MN5 accepted one GPU with 20 cores (`--hint=nomultithread`, no `--mem`) on partition `acc`. Slurm gave it 40 CPUs
  (20 cores, 2 threads each) and 125 000 MB of memory, and recorded `billing=40`, not a whole node.
- The forward pass took 266 s for 8 steps (33 s per step). The one-month run below shows this was start-up cost,
  not the steady speed.

## Speed: one month of ACE2 (2026-11-26)

`aimip run ace2-era5 --start 1979-01-01T00:00:00 --steps 124 --name mn5-speed-1m --qos acc_ehpc --time 01:30:00 --submit`
then `aimip submit`: job 49420823 completed (exit 0) in 2 min 15 s on one H100, `billing=40` again.

- The forward pass took 10.5 s for 124 steps (0.085 s per step); fme reports 4.85 steps per second overall,
  including 12 s of initialization. One model year (1460 steps) is about 2 minutes of forward pass.
- Queue: Slurm first estimated a start 3 days out, but the 1 h 30 job started about 2.5 hours after submission.
  Short time limits help. `acc_debug` allows one submitted job per user (`MaxSubmitPU=1`), so a job already
  waiting there blocks the next one.

## Emulator environment (`--with-emu`, 2026-11-26)

Installed on alogin4 (the login node with internet) by rerunning the installer on the existing prefix:
`MAX_JOBS=4 install/install-native.sh --prefix DIR --site mn5 --account ACCOUNT --python PYTHON3.12 --with-emu`.

- No batch job was needed. Login nodes stop any single process after 300 s of CPU (`ulimit -t 300`), but the
  CUDA HEALPix kernel of earth2grid is compiled by many short compiler processes (GCC 11.5, nvcc 13.0 from pip),
  each well under the limit. `MAX_JOBS=4` keeps the parallel build small on a shared login node.
- The rerun left the main environment as it was (all requirements already met) and rewrote `site.json` from the
  `mn5` preset (same settings; `run_root` keeps `${USER}`, which the launcher fills in).
- `venv-emu` is 6.9 GB. The import checks passed (`AIMIP_EMU_OK`, `AIMIP_GEOARCHES_OK`), 451 tests passed, and
  `aimip doctor` reports `emu=ready`.
- The installer prints "Could not import pad from earth2grid.healpix" while checking the main environment: fme
  2026.10 looks for earth2grid there as an optional extra. It is harmless; earth2grid is in `venv-emu`.

## First emulator run: one year of DLESyM-AIMIP (2026-11-27)

`aimip fetch -m dlesym-aimip` on alogin4 (4.6 GiB, mostly the 4.3 GiB AIMIP forcing from Zenodo at about 3 MB/s;
an interrupted download resumes from its `.part` file), then
`aimip run dlesym-aimip --start 1978-10-03T00:00:00 --steps 1460 --name mn5-dlesym-1y --qos acc_debug --time 00:45:00 --submit`
on alogin4 (it stages the ERA5 initial state from ARCO-ERA5 in about 2 minutes) and `aimip submit`.

- Job 49446453 completed (exit 0) in 2 min 34 s on one H100 (`billing=40`); the emulator process ran 137 s
  for one model year, with the CUDA HEALPix padding kernel (`healpix_pad_backend: cuda`).
- 13 monthly means were written for the atmosphere and the ocean (`atmosphere/`, `ocean/`), so every month was
  finite and in range.

## ArchesWeather and ArchesClimate-SSP (2026-11-27)

Fetched on alogin4 with `aimip fetch -m archesweather` (13 files, 2 GiB downloaded) and
`aimip fetch -m archesclimate-ssp` (22 files, 33.5 GiB, within the 300 s CPU limit), then prepared there and
submitted to `acc_debug` one after the other (the QOS takes one job per user):

| Run | Command | Job | Result |
|---|---|---|---|
| ArchesWeather, 1 year | `aimip run archesweather --start 1978-09-30T00:00:00 --steps 365 --name mn5-aw-1y --qos acc_debug --time 00:45:00 --submit` | 49451413, 5 min 27 s | 0.65 s per simulated day on an H100 (the plan's A100 basis is 1.1 s); 12 monthly means and `restart.nc`; global-mean 2-m temperature over the first 12 months 287.08 K |
| ArchesClimate-SSP, 2 years | `aimip run archesclimate-ssp --start 2015-01-01T00:00:00 --steps 24 --name mn5-ac-2y --qos acc_debug --time 00:45:00 --submit` | 49451536, 1 min 53 s | 24 months (2015-03 .. 2017-02, ssp434) in 4.9 s of rollout; atmosphere and ocean outputs; first-year global-mean 2-m temperature 287.20 K |

Both were charged `billing=40` and exited 0. The only warnings in the logs are NumPy 2.5 deprecation notices.

## All other models with downloadable inputs (2026-11-28)

Each was fetched on alogin4 (`HF_HUB_DISABLE_XET=1`), prepared there with
`aimip run MODEL --start … --steps … --name … --qos acc_debug --submit` and submitted with `aimip submit`, one at a
time. All 15 jobs exited 0 on one H100 with `billing=40`. "T" is the area-weighted mean of the 2-m (or surface)
temperature over the monthly means written.

| Model | Start, steps | Job | Time | Speed | T |
|---|---|---|---|---|---|
| `ace2-shield` | 1979-01-01, 1460 (1 year) | 49493345 | 2 min 55 s | 11.9 steps/s | 287.41 K |
| `ace2s-shield-plus` | 1979-01-01, 1460 | 49493843 | 6 min 43 s | 6.9 steps/s | 287.44 K |
| `ace2-eamv3` | 1994-01-01, 1460 | 49492460 | 3 min 46 s | 11.9 steps/s | 287.94 K (surface) |
| `hiro-ace` | 1994-01-01, 1460 | 49493121 | 4 min 14 s | 9.9 steps/s | 287.68 K |
| `ace2s` | 2014-01-01, 1460 | 49492792 | 3 min 30 s | 10.2 steps/s | 287.89 K |
| `hiro-acev2` | 2014-01-01, 1460 | 49492868 | 3 min 53 s | 7.5 steps/s | 287.83 K |
| `ace2-som` (1xCO2) | 2032-01-01, 1460 | 49492972 | 2 min 34 s | 11.8 steps/s | 287.60 K |
| `samudrace-cm4` | 0311-01-01, 73 (1 year) | 49493017 | 3 min 9 s | 153 s inference | 285.64 K (preindustrial) |
| `samudrace-e3smv3` | 0425-01-03T12, 72 (the maximum) | 49493043 | 3 min 20 s | 165 s inference | 287.73 K (surface) |
| `dlesym-v0-isccp` | 1979-01-01, 1460 | 49492101 | 2 min 21 s | 36 s rollout | 287.38 K |
| `dlesym-v1.0` | 1979-01-01, 1460 | 49493061 | 2 min 12 s | 32 s rollout | 288.31 K |
| `dlesym-v1.1` | 1979-01-01, 1460 | 49493076 | 1 min 12 s | 39 s rollout | 287.68 K |
| `archesweathergen` | 1978-09-30, 365 | 49493365 | 18 min 10 s | 2.7 s per day (A100 basis 4.6 s) | 287.06 K |
| `samudra-om4` | 2014-09-30T12, 72 | 49493829 | 1 min 12 s | 6.3 s rollout; 10 ocean months, nothing clipped | — |
| `cbottle-3d` | 2000-01-01, 31 (January) | 49493888 | 3 min 33 s | 31 daily draws | 285.34 K (January) |

Notes:

- `ace2-shield`, `ace2s-shield-plus` and `hiro-ace` could be fetched only after change 9 above: their fetches were
  stopped by the CPU limit while checking the files already downloaded.
- Preparing a run checksums its forcing once on the login node. Forcing sets up to 39 GiB (`hiro-ace`) fit in
  the 300 s limit.
- `samudrace-e3smv3` starts at 12 UTC (`0425-01-03T12:00:00`); 00 UTC is refused.
- The test suite cannot run in one process on a login node any more (the 300 s limit); run it one file at a
  time. `test_samudra_unet_178_state_dict_keys_and_end_to_end_stage_run_and_summary` alone needs more than 300 s
  of CPU; all other tests pass on alogin4.

## Inference scaling: ACE2-ERA5 and ArchesWeatherGen (2026-12-02 to 2026-12-06)

Strong and weak scaling on 1–32 ACC nodes (1–128 H100), with GPU utilisation and energy. Scripts, results and
a one-page report are in [`bench/mn5-scaling/`](../bench/mn5-scaling/README.md)
([report PDF](../bench/mn5-scaling/report/scaling-report.pdf)).

- One process per GPU (`srun`); each runs its share of independent runs one after another. One ACE2-ERA5 run
  is 1460 steps (1 simulated year), one ArchesWeatherGen run is 30 days. Strong scaling: 32 runs on 1–32 GPUs.
  Weak scaling: 2 runs per GPU on 1–128 GPUs. 28 jobs (20 on `acc_debug`; the 1–2 GPU strong and 64–128 GPU
  weak jobs on `acc_ehpc`), all 1,404 runs succeeded.

| | ACE2-ERA5 | ArchesWeatherGen |
|---|---|---|
| Weak-scaling efficiency, 1 → 128 GPUs | 86–101 % (98 % at 128) | 81–97 % (81 % at 128) |
| Simulated years per day at 128 GPUs | 54,136 | 5,255 |
| Strong scaling, 1 → 32 GPUs | 21.7× of 32 (68 %) | 16.8× of 32 (53 %) |
| GPU utilisation while computing | 90–96 % | 99 % |
| Model computation per run | about 93 s at every scale | about 83 s at every scale |
| GPU board energy per simulated year | 0.014 kWh | 0.16 kWh |

- The strong-scaling loss is start-up: every run re-checksums its inputs (19 GB of forcing for ACE2-ERA5), and
  the first run on a node reads them cold from GPFS (ACE2-ERA5 217 s per run against 166 s later; ArchesWeatherGen
  176 s against 99 s). Checking the inputs once per node or job would remove most of it.
- Slurm energy accounting reports 0 on ACC nodes; energy is integrated `nvidia-smi` board power.
- The ACE2-ERA5 weak-scaling point at 4 GPUs (121 %) ran on a node whose page cache already held the inputs.
- The lower weak-scaling points (ACE2-ERA5 86 % at 64 GPUs, ArchesWeatherGen 81 % at 128) are longer start-up
  while up to 256 runs read their inputs from GPFS at once; the computation per run did not change.

## md-1.5 initial state and first run (2026-12-03)

Upstream publishes no initial state, so one was built for the authors' AIMIP start (1978-10-01) with
[`tools/md15-ic/build_md15_ic.py`](../tools/md15-ic/build_md15_ic.py) and staged as
`$AIMIP_DATA/inputs/md-1.5/ic/ic_1978-10-01.nc` (4.3 MB), where `aimip run md-1.5 --start 1978-10-01T00:00:00`
finds it without `--ic`.

- The October 1978 ERA5 monthly mean, like the authors' `era5-flat-1p5x1p5.nc`. 35 of the 37 channels come from the
  public WeatherBench2 store `1959-2023_01_10-6h-240x121_equiangular_with_poles_conservative.zarr` (6-hourly ERA5,
  already conservatively regridded to the model's 1.5° grid), averaged over the 124 times of the month;
  precipitation is the mean of the 6-hour totals converted to kg m⁻² s⁻¹.
- Skin temperature is not in that store and its 2 m dewpoint is all missing, so those two come from esarchive
  ERA5 at 0.25° (`daily_mean/ts_f1h-r1440x721cds/ts_197810.nc`, `monthly_mean/tdps_f1h-r1440x721cds/tdps_197810.nc`,
  copied with dtcp) and are regridded conservatively in the script.
- esarchive alone cannot build 1978–79 starts: specific humidity at 250 hPa starts there in 1981.
- The build runs on alogin4 (it reads WeatherBench2 over the internet) in about 30 s and 13 s of CPU.
- Through the model's own loader every channel standardises to mean 0.0 ± 0.15 and spread 0.9–1.0, except
  stratospheric humidity (q100 +0.7, q50 +0.45 against the 1979–2014 statistics).
- Test run `mn5-md15-1y` (12 months, job 49648407, `acc_debug`): 59 s job, 2.4 s rollout. Global-mean 2 m
  temperature 287.1 K in October, 284.6 K in January, 288.7 K in July; precipitation about 2.8 mm/day. The
  authors ask for at least 10 years of spin-up before reading climate from it.

## CAMulator and Spherical DYffusion (2026-12-03)

Installed on alogin4 by rerunning the installer on the existing prefix with `--with-camulator --with-sdyff`
(without `--with-emu`: `venv-emu` stays and the launcher still finds it). Every model has now run on MN5.

- The first attempt failed building `torch_harmonics` 0.7.2: alogin4 has H100s, so its build script compiles the
  CUDA kernels, with `/usr/local/cuda` = 13.2 against torch 2.4.1+cu121 ("detected CUDA version (13.2) mismatches").
  The installer now builds it with `CUDA_VISIBLE_DEVICES=` (CPU helpers only), as the container build does.
- A real install removes `bin/aimip` at its start and writes it back only when every check passes: while it runs,
  and after a failed install, `aimip` (and any job that calls it) is unavailable. Do not reinstall while jobs
  are about to start.
- Import checks passed (`AIMIP_CAMULATOR_OK 2.4.1+cu121 0.7.2 1.26.4`, `AIMIP_SDYFF_OK 2.4.1+cu121 0.7.2 2.4.0`),
  455 tests passed in one process in 183 s.
- Fetched on alogin4 with `HF_HUB_DISABLE_XET=1`: `camulator` 5.9 GiB (11 files), `spherical-dyffusion`
  25.3 GiB (15 files), both verified.

| Model | Start, steps | Job | Job time | Speed | Global mean |
|---|---|---|---|---|---|
| `camulator` | 1980-01-01, 1460 (1 year) | 49650031 | 5 min 49 s | 301 s inference | 2 m temperature 286.0 K (Jan) … 289.2 K (Jul); precipitation 2.9 mm/day |
| `spherical-dyffusion` | 2021-01-01, 124 (1 cycle month) | 49650157 | 3 min 53 s | 140 s inference | lowest-layer air temperature 283.1 K (January) |
| `md-1.5` | 1978-10-01, 12 (months) | 49648407 | 59 s | 2.4 s rollout | see the md-1.5 section above |
