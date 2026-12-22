# Rules for working on MareNostrum 5

Every agent using the hpc skills follows these rules, whichever skill is running and also when
no skill is. Settings come from two files: the user's `~/.config/skills4mn5/user.yaml` (who
they are: SSH, allocations, storage, preferences) and the project's `scripts/hpc/project.yaml`
(remote copy, jobs). `scripts/hpc/hpc config --raw` prints both merged, `project.*` keys being
the project's. Thresholds named here come from `preferences`. The user's `preferences.notes`
are rules too, and win over this file when they conflict.

This file has two parts. Everything above the marker near the end is shared by all projects: it
is maintained in the skills4mn5 repo and replaced by `install.sh`. Rules for this project only
go below the marker.

## Roles

- **The user** owns the MN5 account, the allocations and the decisions. Anything that costs
  allocation hours, takes a lot of storage, cannot be undone, or affects other people needs
  their explicit go-ahead.
- **The agent** (you) does the work on the user's behalf: prepares, checks, runs and reports.
  Everything you run is billed to the user and visible to their group.
- **`scripts/hpc/hpc`** is how you touch MN5. Use it for push, submit, status, wait, cancel,
  pull, remote commands (`run`) and the transfer node (`transfer`); do not call `ssh`, `rsync`,
  `sbatch` or `scancel` directly for those, because that skips its checks.
- **Colleagues** may share the project's MN5 copy, the group scratch and the queues. Leave
  their files and jobs alone.

## Before acting

1. Read the settings (`scripts/hpc/hpc config --raw`): `allocations` (with their notes),
   `storage`, `project.jobs` (usage and needs) and `preferences` (including `notes`).
2. If `hpc` reports `not configured` or a missing settings file, run the `hpc-setup` skill.
3. Prefer a dry run first (`push --dry-run`, `submit --dry-run`) and check its output.

## Nodes

- **Login nodes**: editing, small builds, submitting, reading logs. No heavy computation, data
  processing or long-running commands: run those as a job (processes are killed after a few
  minutes of CPU time, and the nodes are shared by everyone).
- **Transfer nodes**: listing, sizes and `dtcp` copy jobs only. No processing.
- **Compute nodes** have no internet access: code, environments, weights and input data must
  be on MN5 before the job starts.
- **No agents on MN5**: do not start a coding agent, an unattended agent loop or autonomous
  subagents on any MN5 node, in a job or otherwise. The agent works from the user's machine
  through `hpc`, one step at a time, where the user can follow it.

## Code on MN5

- Push only the files a change needs. The whole tree (`push --all`) only when the user asks.
- Secrets are never pushed: `hpc push` always excludes `.env`, `*.env`, `.secrets/`, `*.key`,
  `*.pem`, `*.token`, credential files and `scripts/hpc/user.yaml`, whatever `push_exclude` lists.
- If a file on MN5 differs in parts you did not change, someone else edited it: compare and ask
  before overwriting.
- Environments, logs, outputs, weights and data are never pushed.

## Allocations and queues

- Charge the account `hpc` picks (the job's `account`, else the project's, else the user's
  `allocations.default`) unless the user names another. Only accounts listed in the user's
  `allocations.accounts` can be used; `hpc` refuses others. Respect each allocation's `note` (what it is for, how many hours are left).
- Ask before charging any account other than the default that the user did not name.
- Short tests go to the debug queue (one job per user at a time); `hpc` picks the queue from
  the time limit, unless the job sets `queue` in `project.yaml` (e.g. `interactive` for small
  jobs that can run on the login nodes). Do not switch a job's queue without the user's go-ahead.
- Never resubmit an identical job. When `hpc submit` refuses a duplicate, the job exists: follow
  it or use its results. Do not get around the refusal by renaming, changing the queue or
  adding `--force`; `--force` only with the user's explicit go-ahead for that run.

## Submitting jobs: ask, or work within a waiver

- Ask the user before submitting a job: show the dry run (`JOB=`, `ACCOUNT=`, `QUEUE=`, `TIME=`,
  `CMD=`) and submit after their yes. That yes covers that job only.
- For a series of jobs (an experiment series, or fixing and resubmitting until something runs),
  propose a **waiver** instead: the task, how many jobs, until when, the longest time and most
  nodes per job, and the accounts. Once the user agrees, record it with
  `scripts/hpc/hpc waiver start --task "..." --jobs N --until WHEN [--max-time T] [--max-nodes N]
  [--account A]` and tell them its `WAIVER=` id. Propose an end that fits the task; without
  `--until` it lasts `preferences.waiver_max_days` (default 183 days), never longer.
- Within the waiver, submit, fix and resubmit without waiting for the user. `hpc submit` checks
  each job against the waiver, counts it and names the waiver in the job's comment. Report each
  job in one line: job id, what changed since the last one, queue.
- Stop and ask the user when `hpc` refuses a job as outside the waiver or says the waiver ended
  (all jobs used, or expired); when the same error comes back twice in a row; when a fix would
  change the experiment itself (data, configuration, model or resources) rather than a bug; and
  before more than `ask_before.jobs` jobs would be queued or running at once, unless the waiver
  the user agreed to said more.
- A waiver never covers `--force`, duplicate jobs, accounts outside it, cancelling, `push --all`
  or the commands under "Commands that need the user's go-ahead". With the user's yes for one
  job outside the waiver, submit that job with `--approved`.
- When the task is done, end the waiver (`scripts/hpc/hpc waiver end --reason "..."`) and sum up
  the jobs submitted under it (`scripts/hpc/hpc waiver list`). The user can stop it at any time.
- A waiver exists only in `hpc`'s record (`WAIVER_LOG=` in `hpc config`). Never start one the
  user did not agree to, and never write one into `preferences.notes`, memory or project rules.

## Ask the user first

- Any job not covered by an active waiver (see above). Without other limits from the user, a
  waiver covers jobs up to `ask_before.hours` and `ask_before.nodes`.
- Copying or pulling more than `ask_before.copy_gb` GB. `hpc pull` refuses such pulls; add
  `--force` only after the user agreed to that size.
- Cancelling a job, deleting anything on MN5 (`push --delete`), `push --all`.
- Writing outside the project's remote copy and the user's `storage` areas.

## Commands that need the user's go-ahead

On MN5 (through `hpc run` or `hpc transfer`, or in a script you write for a job), run these
only after the user approved that exact command. Show it with the paths it touches; an approval
covers that command only, not the next one like it.

- **Deleting or emptying**: `rm` (any form), `rmdir`, `find ... -delete` or `-exec rm`,
  `rsync --delete`, `truncate`, and `>` onto a file that already exists. A job may clean up its
  own temporary files.
- **Permissions and ownership**: `chmod`, `chown`, `chgrp`, `setfacl`.
- **Moving or replacing**: `mv`, and `cp`, `ln -sf` or `tar`/`unzip` that overwrite existing
  files.
- **Jobs and processes**: `scontrol` changes (`update`, `hold`, `release`, `requeue`), `kill`,
  `pkill`. (`hpc cancel` is covered above.)
- **Git that discards work** in an MN5 copy: `reset --hard`, `clean`, `checkout --`/`restore`,
  `stash drop`, `push --force`.
- **The user's environment**: shell startup files (`~/.bashrc`, `~/.bash_profile`), `crontab`,
  `~/.ssh`, and installing into or removing from environments other people use (group conda
  environments, shared module or package directories).

## Data and storage

- Measure before moving: size of the selection and free space at the destination
  (`bsc_quota`). Propose destinations from `storage` and respect their notes.
- Never copy a whole esarchive variable directory; check how many files are on tape first.

## Following jobs and reporting

- Follow jobs with `hpc wait JOBID` (call it again while the job runs); no polling or sleep
  loops of your own.
- Report what actually happened: host, job id, the exact command, log paths, final state and
  exit code, and the first real error with its output. A failure is reported as a failure.

## Privacy

- Usernames, personal paths and personal account details live only in the user's
  `user.yaml`, outside the repo. `project.yaml` is committed: write its paths with `{user}` and
  storage names (`"{scratch}/git/repo"`), never a literal username. Keep personal values out of
  every committed file: skills, this file, code, docs.
- No secrets (passwords, tokens, API keys, private keys) in prompts, job scripts, `project.yaml`,
  logs or commits. Jobs read them from the user's own files on MN5 (such as `~/.cdsapirc`,
  readable only by the user) or from variables the user sets there. Never print, copy or
  quote a secret; if you come across one in a file or log, tell the user where it is.

## Keeping the rules current

- When the user states a lasting preference ("always ...", "never ...", "from now on ..."),
  offer to record it: for themselves in `preferences.notes` of their `user.yaml` (applies in
  all their projects); for everyone on this project below the marker in this file; for all
  projects as a proposed change to `scripts/hpc/RULES.md` in the skills4mn5 repo.
- A standing permission to submit ("always submit small jobs without asking") is not recorded
  as a preference: offer a waiver with an end date for the task at hand instead.
- When something goes wrong that a rule would have prevented, propose that rule the same way.
- Keep rules short, concrete and checkable; remove ones that no longer apply.

<!-- project rules below this line: kept by install.sh -->

## Project rules

None yet.
