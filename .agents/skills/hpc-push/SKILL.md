---
name: hpc-push
description: Sync local aimip-claima code changes to the repo's copy on MareNostrum 5 (MN5). Use before running or installing anything on MN5 that needs local edits, or when asked to push/sync/upload code to MN5 or the HPC.
---

# Push code to MN5

`mn5` (on PATH, from lacentral) reads `.mn5.env` at the repo root: the MN5 copy is
`MN5_REMOTE_DIR=/gpfs/projects/bsc32/$USER/git/aimip-claima`. Run from inside the repo.
(`$USER` here is your MN5 user name, not your local one.) `mn5 profile` shows the profile in use.

The MN5 copy may be shared with jobs and other sessions, so push only the files your change needs.

1. See what differs (compares contents, transfers nothing): `mn5 push --dry-run PATH...`
   Lines starting `<f` are files that would be sent; `+++++++` means new on MN5.
2. If a file you are about to push also differs in parts you did not change, someone else may
   have edited the MN5 copy: ask the user. (`mn5 run 'cat ...'` cannot read it: the read-only
   filter refuses any command containing `/git/`.)
3. Push: `mn5 push PATH...` (files or directories, relative to the repo root).

Only use `mn5 push --all` (whole tree) when the user asks for it; run it with `--dry-run` first and
show them the list. The first push creates the copy: ask the user before it. Never sent: `.git/`,
`.secrets/`, `.env`, `*.local.env`, plus `MN5_PUSH_EXCLUDES` (venvs, logs, NetCDF/Zarr, weights,
images, `.claude/`, `.hermes/`, `.agents/`). Push never deletes on MN5.

Report the host used (`HOST=`) and the files transferred.
