---
name: hpc-esarchive
description: Search the BSC Earth Sciences data archive (esarchive) on the MN5 transfer node for datasets such as ERA5 (initial conditions, forcing, SST/sea ice for the emulators), and plan dtcp copies to MN5 scratch. Use when asked where a dataset is on MN5/BSC, what period or variables it covers, or to copy archive data.
---

# Search the BSC-ES esarchive

The archive (`/gpfs/archive/bsc32/esarchive/`) is mounted only on the MN5 **transfer nodes**.
Run every command there with:

```bash
mn5 transfer 'COMMAND'
mn5 archive help        # search, coverage, tape state and copy plans
```

Read `references/esarchive.md` (next to this file) before searching: archive layout, CMOR-style
variable names, search commands, tape (HSM) pitfalls and how to copy with `dtcp`.

Rules:
- Transfer nodes are for moving data only: listing, sizes and `dtcp` copy jobs. No processing.
- Prefer `ls | grep` over `find`; if `find` is needed, bound it (`timeout 120 find ... -maxdepth 3`).
- Measure the size of any selection and check how many files are on tape before proposing a
  copy; never copy a whole variable directory. Ask the user before submitting copy jobs.
- aimip checks every input against `src/aimip/aimip.lock` (sha256). Archive files are a different
  source from what the lock pins (ARCO-ERA5, Hugging Face, Zenodo), so they cannot replace a locked
  file; use them only for new inputs, and say so.

For each dataset found, report: full path, variable/level naming, grid, time resolution, first
and last month, file count and size, gaps or known issues. With no specific request, summarise
the top-level layout and the ERA5 product.
