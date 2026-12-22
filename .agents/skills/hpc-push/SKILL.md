---
name: hpc-push
description: Sync local code changes to the project's copy on MareNostrum 5 (MN5). Use before submitting a job that needs local edits, or when asked to push/sync/upload code to MN5 or the HPC.
---

# Push code to MN5

Follow `scripts/hpc/RULES.md`; `scripts/hpc/hpc config --raw` shows the settings.

1. See what differs from the MN5 copy (compares contents, transfers nothing):
   `scripts/hpc/hpc push --dry-run PATH...`
   Lines starting `<f` are files that would be sent; `+++++++` means new on MN5; `*deleting`
   lines (only with `--delete`) are files that would be removed on MN5. The dry run and the real
   push compare contents the same way, so the list is exactly what `push` sends. It ends with
   `PUSH_FILES=` and `PUSH_BYTES=` (what was sent, or would be in a dry run).
2. If a file you are about to push also differs in parts you did not change, compare first
   (`scripts/hpc/hpc run 'cat PATH'`) and ask the user.
3. Push: `scripts/hpc/hpc push PATH...` (files or directories, relative to the repo root).

`scripts/hpc/hpc push --all` (whole tree) only when the user asks; run it with `--dry-run`
first and show them the list. `push_exclude` in `scripts/hpc/project.yaml` lists what is never
pushed; secrets (`.env`, `*.env`, `.secrets/`, keys, tokens, credentials, `scripts/hpc/user.yaml`)
are always excluded on top of it.

Deleted or renamed files are not removed from MN5 by a plain push. `scripts/hpc/hpc push
--delete PATH...` (or `--all`) removes the files on MN5 that are no longer in the pushed paths
(excluded files are kept). It deletes on MN5, so show the `--dry-run --delete` list and ask the
user first.

Report the host used (`HOST=`), `PUSH_FILES=`, `PUSH_BYTES=` and the files transferred.
