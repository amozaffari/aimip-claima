---
name: hpc-pull
description: Copy logs, wandb offline runs or other outputs from the project's copy on MareNostrum 5 (MN5) back to the local machine. Use when asked to pull, fetch or download results or logs from MN5.
---

# Pull results from MN5

Follow `scripts/hpc/RULES.md`; `scripts/hpc/hpc config --raw` shows the settings.

```bash
scripts/hpc/hpc pull                  # logs only (default; logs_dir in project.yaml)
scripts/hpc/hpc pull wandb            # wandb offline runs only (wandb_dir)
scripts/hpc/hpc pull all              # both
scripts/hpc/hpc pull outputs/run1     # any file or directory of the MN5 copy (repo-relative)
```

Each path lands at the same place in the local repo. `hpc` measures first and prints
`PULL_ESTIMATE_GB=`; above `preferences.ask_before.copy_gb` it refuses. Then tell the user the
size and ask; only with their go-ahead rerun with `--force`. Checkpoints and model outputs
(Zarr/NetCDF) can be tens of GB: pull only the files needed.

It prints `PULLED=` per path and `LATEST_LOG=` (the newest `.out` file, local path); show the
last lines of that log. A non-zero exit means at least one path failed (`pull failed for: ...`):
report which. After pulling wandb runs, tell the user to upload them with
`wandb sync --sync-all ./wandb`.
