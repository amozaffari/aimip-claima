#!/bin/bash
# One-node probe: serve Qwen4 with vLLM and run `aimip agent-serve` in the same allocation,
# then ask the agent (through POST /v1/chat) to plan a run using the aimip tools.
# Writes logs to $DIR/{agent_serve_mcpcheck,agent_serve_http,agent_serve_chat}_$J.*
#SBATCH --account=ehpc1164
#SBATCH --qos=acc_ehpc
#SBATCH --gres=gpu:4
#SBATCH --nodes=1
#SBATCH --cpus-per-task=80
#SBATCH --time=01:00:00
#SBATCH --job-name=agent-serve-qwen4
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
AGENT_PORT=8087
AGENT_TOKEN=probe-token-agent-serve
VENV=/gpfs/projects/bsc32/$USER/venvs/aimip-serve
REPO=/gpfs/projects/bsc32/$USER/git/aimip-claima
DIR=/gpfs/projects/bsc32/$USER/aimip-claima-probes
WORK=$DIR/agent_serve_state
mkdir -p "$DIR" "$WORK/data" "$WORK/state" "$WORK/runs"
chmod 700 "$WORK/state"
J=${SLURM_JOB_ID:-manual}
echo "probe=agent_serve job=$J node=$(hostname) $(date)"

singularity exec --nv --env LD_LIBRARY_PATH=/.singularity.d/libs "$ROOTFS" \
  python3 -m vllm.entrypoints.openai.api_server \
    --model "$MODEL" \
    --served-model-name Qwen/Qwen4-35B-A3B \
    --port "$PORT" --tensor-parallel-size 4 \
    --gpu-memory-utilization 0.9 --max-model-len 65536 \
    --gdn-prefill-backend triton \
    --trust-remote-code \
    --enable-auto-tool-choice --tool-call-parser qwen4 \
    > "$DIR/server_agent_serve_$J.log" 2>&1 &
SRV=$!
echo "vllm pid=$SRV"
ok=0
for i in $(seq 1 72); do
  sleep 10
  if curl -s --max-time 5 "http://localhost:$PORT/v1/models" | grep -q Qwen4; then ok=1; break; fi
  if ! kill -0 "$SRV" 2>/dev/null; then
    echo "SERVER_DIED at poll $i"; tail -80 "$DIR/server_agent_serve_$J.log"; exit 1
  fi
done
if [ "$ok" != "1" ]; then
  echo "SERVER_TIMEOUT"; tail -80 "$DIR/server_agent_serve_$J.log"; kill "$SRV" 2>/dev/null; exit 1
fi
echo "VLLM_READY after ~$((i * 10))s on port $PORT"

# Local aimip site (scheduler none) under the probe directory; inputs are not downloaded.
"$VENV/bin/aimip" site init --out "$WORK/site.json" --preset local \
  --scheduler none --runtime native --run-root "$WORK/runs" \
  --trusted-group-parent /gpfs/projects/bsc32 --overwrite > "$DIR/agent_serve_site_$J.log" 2>&1 || {
    echo "SITE_INIT_FAILED"; cat "$DIR/agent_serve_site_$J.log"; kill "$SRV" 2>/dev/null; exit 1; }
export AIMIP_DATA="$WORK/data" AIMIP_STATE="$WORK/state" AIMIP_SITE_CONFIG="$WORK/site.json"

"$VENV/bin/python" -m aimip.mcp_check > "$DIR/agent_serve_mcpcheck_$J.txt" 2>&1
echo "MCP_CHECK_RC=$?"; tail -2 "$DIR/agent_serve_mcpcheck_$J.txt"

"$VENV/bin/aimip" agent-serve \
  --model-endpoint "http://127.0.0.1:$PORT/v1" \
  --model Qwen/Qwen4-35B-A3B \
  --host 127.0.0.1 --port "$AGENT_PORT" --token "$AGENT_TOKEN" \
  --state-dir "$WORK/state" --max-steps 6 --timeout 300 \
  > "$DIR/agent_serve_http_$J.log" 2>&1 &
AG=$!
echo "agent-serve pid=$AG"
got=0
for i in $(seq 1 30); do
  sleep 2
  if curl -s -H "Authorization: Bearer $AGENT_TOKEN" "http://127.0.0.1:$AGENT_PORT/v1/health" | grep -q '"ok": true'; then got=1; break; fi
  if ! kill -0 "$AG" 2>/dev/null; then
    echo "AGENT_DIED"; cat "$DIR/agent_serve_http_$J.log"; kill "$SRV" 2>/dev/null; exit 1
  fi
done
if [ "$got" != "1" ]; then
  echo "AGENT_TIMEOUT"; cat "$DIR/agent_serve_http_$J.log"; kill "$AG" "$SRV" 2>/dev/null; exit 1
fi
echo "HEALTH: $(curl -s -H "Authorization: Bearer $AGENT_TOKEN" "http://127.0.0.1:$AGENT_PORT/v1/health")"

printf '%s\n' '{"prompt": "Plan a one-year run of ace2-era5 starting 1979-01-01, named demo."}' > "$WORK/chat_req.json"
curl -s --max-time 320 -H "Authorization: Bearer $AGENT_TOKEN" -H "Content-Type: application/json" \
  --data @"$WORK/chat_req.json" "http://127.0.0.1:$AGENT_PORT/v1/chat" \
  > "$DIR/agent_serve_chat_$J.json"
echo "CHAT_BYTES=$(wc -c < "$DIR/agent_serve_chat_$J.json")"

"$VENV/bin/python" - "$DIR/agent_serve_chat_$J.json" "$WORK/state/audit.jsonl" <<'PY'
import json
import sys

doc = json.load(open(sys.argv[1]))
res = doc.get("result") or {}
print("AGENT_OK=", doc.get("ok"), "STATUS=", res.get("status"), "STEPS=", res.get("steps"))
for t in res.get("tool_calls") or []:
    print("TOOL_CALL", t.get("name"), str(t.get("arguments"))[:200])
print("ANSWER:", (res.get("answer") or "")[:1500].replace("\n", " "))
try:
    events = [json.loads(line) for line in open(sys.argv[2])]
except Exception as exc:  # noqa: BLE001
    events = []
    print("AUDIT_ERR", exc)
kinds = [e.get("event") for e in events]
print("AUDIT:", {k: kinds.count(k) for k in sorted(set(kinds))})
PY

kill "$AG" 2>/dev/null
kill "$SRV" 2>/dev/null
wait 2>/dev/null
echo "RESULT=agent_serve_probe DONE"
