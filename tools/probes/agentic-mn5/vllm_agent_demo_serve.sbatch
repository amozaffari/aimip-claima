#!/bin/bash
# Serve Qwen4 with the qwen4 tool-call parser on MN5 for the agent-loop demo.
# Writes the node/port to $DIR/agent_endpoint.txt and waits for $DIR/stop_agent to stop.
#SBATCH --account=ehpc1164
#SBATCH --qos=acc_ehpc
#SBATCH --gres=gpu:4
#SBATCH --nodes=1
#SBATCH --cpus-per-task=80
#SBATCH --time=00:30:00
#SBATCH --job-name=demo-vllm-agent
#SBATCH --output=/gpfs/projects/bsc32/%u/aimip-claima-probes/logs/%x-%j.out
set -uo pipefail
module purge
module load singularity
export VLLM_CACHE_ROOT=/gpfs/projects/bsc32/llms/images/.vllm_cache
export HF_HUB_OFFLINE=1
mkdir -p "$VLLM_CACHE_ROOT"
ROOTFS=/gpfs/projects/bsc32/llms/images/vllm-rootfs
MODEL=/gpfs/projects/bsc32/llms/models/Qwen/Qwen4-35B-A3B
PORT=45125
DIR=/gpfs/projects/bsc32/$USER/aimip-claima-probes
mkdir -p "$DIR"
J=${SLURM_JOB_ID:-manual}
rm -f "$DIR/agent_endpoint.txt" "$DIR/stop_agent"
echo "demo=agent_serve job=$J node=$(hostname) $(date)"

singularity exec --nv --env LD_LIBRARY_PATH=/.singularity.d/libs "$ROOTFS" \
  python3 -m vllm.entrypoints.openai.api_server \
    --model "$MODEL" \
    --served-model-name Qwen/Qwen4-35B-A3B \
    --port "$PORT" --tensor-parallel-size 4 \
    --gpu-memory-utilization 0.9 --max-model-len 65536 \
    --gdn-prefill-backend triton \
    --trust-remote-code \
    --enable-auto-tool-choice --tool-call-parser qwen4 \
    > "$DIR/server_agent_$J.log" 2>&1 &
SRV=$!
echo "server pid=$SRV"
ok=0
for i in $(seq 1 60); do
  sleep 15
  if curl -s --max-time 5 "http://localhost:$PORT/v1/models" | grep -q Qwen4; then ok=1; break; fi
  if ! kill -0 "$SRV" 2>/dev/null; then
    echo "SERVER_DIED at poll $i"; tail -60 "$DIR/server_agent_$J.log"; exit 1
  fi
done
if [ "$ok" != "1" ]; then
  echo "SERVER_TIMEOUT"; tail -60 "$DIR/server_agent_$J.log"; kill "$SRV" 2>/dev/null; exit 1
fi
echo "READY after ~$((i * 15))s on port $PORT"
printf 'node=%s\nport=%s\njob=%s\n' "$(hostname)" "$PORT" "$J" > "$DIR/agent_endpoint.txt.tmp"
mv "$DIR/agent_endpoint.txt.tmp" "$DIR/agent_endpoint.txt"
echo "endpoint file written: $DIR/agent_endpoint.txt"

t=0
while [ $t -lt 150 ] && [ ! -f "$DIR/stop_agent" ]; do sleep 5; t=$((t + 1)); done
echo "stopping: sentinel=$([ -f "$DIR/stop_agent" ] && echo yes || echo timeout)"
kill "$SRV" 2>/dev/null
wait "$SRV" 2>/dev/null
echo "RESULT=agent_serve DONE"
