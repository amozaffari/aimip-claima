---
name: hpc-pull
description: Copy logs or run outputs of aimip-claima from MareNostrum 5 (MN5) back to the local machine. Use when asked to pull, fetch or download results or logs from MN5.
---

# Pull results from MN5

```bash
mn5 pull                              # MN5_PULL_DIRS (logs/) of the repo copy, into ./logs
mn5 pull PATH                         # a path in the repo's MN5 copy -> the same path locally
mn5 pull /gpfs/scratch/... --to DIR   # anything else under /gpfs (e.g. an aimip run directory) -> DIR/<name>
mn5 pull --dry-run ...                # size and file list, copies nothing
```

aimip run directories are not in the repo: they live under the run root of the MN5 install
(`aimip site show` prints its template; pass `--run-root` on a large disk such as scratch). A run
directory holds `job.sbatch`, `manifest`, `slurm-<id>.out|.err` and the model output (NetCDF, can be
many GB). `pull` measures first (`SIZE_GB=`) and refuses more than 5 GB: tell the user the size and
ask before rerunning with `--max-gb N`. Pull only the logs and summaries unless the user asks for
the data.

Report the host (`HOST=`), what was transferred, and the `PULLED=` paths.
