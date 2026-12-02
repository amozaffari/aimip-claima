#!/bin/bash
# aimip inference scaling study on MN5 ACC: 128 GPU(s), one aimip run per GPU at a time.
# Arguments: PREFIX UNITS LABEL [NDIRS]  (run dirs PREFIX-00..NDIRS-1, default 32; UNITS runs in total). Jobs with the same
# name run one at a time (singleton), so parallel series must not share run dirs.
#SBATCH --job-name=aimip-scal-g128
#SBATCH --nodes=32
#SBATCH --ntasks-per-node=4
#SBATCH --gres=gpu:4
#SBATCH --cpus-per-task=20
#SBATCH --hint=nomultithread
#SBATCH --dependency=singleton
#SBATCH --time=00:30:00
#SBATCH --output=/gpfs/scratch/bsc32/%u/aimip-scaling/logs/%x-%j.out
#SBATCH --error=/gpfs/scratch/bsc32/%u/aimip-scaling/logs/%x-%j.err
exec bash /gpfs/projects/bsc32/$USER/git/aimip-claima/bench/mn5-scaling/scal-run.sh "$@"
