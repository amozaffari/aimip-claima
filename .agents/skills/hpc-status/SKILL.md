---
name: hpc-status
description: Check SLURM job status on MareNostrum 5 (MN5) for aimip-claima runs and show the tail of a job's log. Use when asked how a job is doing, whether it finished or failed, or to see the MN5 queue, logs, budget or quota.
---

# Check jobs on MN5

```bash
mn5 status                 # your queue
mn5 status JOBID           # queue + sacct for the job + tail of its .out and .err
mn5 status --all           # also every job of the last 24 h
mn5 log JOBID [-n N] [--err]
mn5 wait JOBID             # block until the job ends (<= 100 s; call again while PENDING/RUNNING)
mn5 budget | quota | waits # CPU khours per account, disk quota, queue waits
```

aimip jobs are named `aimip-<model>` by default and write `slurm-<id>.out|.err` into their run
directory (not the repo's `logs/`). `mn5 status JOBID` finds the log from the job's accounting.

Report the job state and exit code, elapsed time, and what the log shows (progress, the first
real error). Report only what the tool printed: never estimate elapsed or waiting time. Common
failures on MN5: download attempts in the job (compute nodes are offline: the model was not
fetched beforehand on MN5ACC4), CUDA out of memory, a lock-file checksum mismatch (`aimip setup`
refuses files that differ from `src/aimip/aimip.lock`). To stop a job: `mn5 cancel JOBID`, only
your own and only if the user agrees.
