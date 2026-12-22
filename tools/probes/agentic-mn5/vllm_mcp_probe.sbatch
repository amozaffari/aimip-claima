#!/bin/bash
# Probe 5: can vLLM itself call an MCP tool server (server-side tool loop, Responses API)?
# Starts a tiny MCP server (aimip_plan) over SSE in the vLLM rootfs, starts vLLM with
# --tool-server 127.0.0.1:45700 and --tool-call-parser qwen4, then posts one /v1/responses
# request with an mcp tool and records what comes back.
#SBATCH --account=ehpc1164
#SBATCH --qos=acc_ehpc
#SBATCH --gres=gpu:4
#SBATCH --nodes=1
#SBATCH --cpus-per-task=80
#SBATCH --time=00:35:00
#SBATCH --job-name=probe-vllm-mcp
#SBATCH --output=/gpfs/projects/bsc32/%u/aimip-claima-probes/logs/%x-%j.out
set -uo pipefail
module purge
module load singularity
export VLLM_CACHE_ROOT=/gpfs/projects/bsc32/llms/images/.vllm_cache
export HF_HUB_OFFLINE=1
mkdir -p "$VLLM_CACHE_ROOT"
ROOTFS=/gpfs/projects/bsc32/llms/images/vllm-rootfs
MODEL=/gpfs/projects/bsc32/llms/models/Qwen/Qwen4-35B-A3B
PORT=45124
MCP_PORT=45700
DIR=/gpfs/projects/bsc32/$USER/aimip-claima-probes
mkdir -p "$DIR"
J=${SLURM_JOB_ID:-manual}
echo "probe=vllm_mcp job=$J node=$(hostname) $(date)"
nvidia-smi --query-gpu=index,name,memory.total --format=csv,noheader | head -4

# 1) MCP stub server (mcp 2.x: MCPServer) serving aimip_plan over SSE at /sse
cat > "$DIR/mcp_stub_server.py" <<'PY'
import json

from mcp.server.mcpserver import MCPServer

srv = MCPServer(
    "aimip_probe",
    instructions="Probe MCP server that exposes one aimip-claima planning tool.",
)


@srv.tool()
def aimip_plan(model: str, start: str, length: str = "1y", name: str = "") -> str:
    """Validate and plan an aimip-claima climate model run; returns a JSON plan card."""
    return json.dumps({"ok": True, "digest": "deadbeef1234",
                       "card": f"{model} {start} {length} name={name}"})


if __name__ == "__main__":
    srv.run(transport="sse", host="127.0.0.1", port=45700)
PY
singularity exec --nv --env LD_LIBRARY_PATH=/.singularity.d/libs "$ROOTFS" \
  python3 "$DIR/mcp_stub_server.py" > "$DIR/mcp_stub_$J.log" 2>&1 &
STUB=$!
sleep 6
echo "stub pid=$STUB http_code=$(curl -s --max-time 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:$MCP_PORT/sse || true)"
tail -5 "$DIR/mcp_stub_$J.log"

# 2) vLLM with --tool-server and the qwen4 tool parser
singularity exec --nv --env LD_LIBRARY_PATH=/.singularity.d/libs "$ROOTFS" \
  python3 -m vllm.entrypoints.openai.api_server \
    --model "$MODEL" \
    --served-model-name Qwen/Qwen4-35B-A3B \
    --port "$PORT" --tensor-parallel-size 4 \
    --gpu-memory-utilization 0.9 --max-model-len 65536 \
    --gdn-prefill-backend triton \
    --trust-remote-code \
    --enable-auto-tool-choice --tool-call-parser qwen4 \
    --tool-server "127.0.0.1:$MCP_PORT" \
    > "$DIR/server_mcp_$J.log" 2>&1 &
SRV=$!
echo "server pid=$SRV"
ok=0
for i in $(seq 1 60); do
  sleep 15
  if curl -s --max-time 5 "http://localhost:$PORT/v1/models" | grep -q Qwen4; then ok=1; break; fi
  if ! kill -0 "$SRV" 2>/dev/null; then
    echo "SERVER_DIED at poll $i"
    tail -60 "$DIR/server_mcp_$J.log"
    kill "$STUB" 2>/dev/null
    exit 1
  fi
done
if [ "$ok" != "1" ]; then
  echo "SERVER_TIMEOUT"
  tail -60 "$DIR/server_mcp_$J.log"
  kill "$SRV" "$STUB" 2>/dev/null
  exit 1
fi
echo "READY after ~$((i * 15))s on port $PORT"
echo "--- server log: tool server lines ---"
grep -i -E "mcp|tool" "$DIR/server_mcp_$J.log" | head -20

# 3) one Responses API request with an mcp tool
cat > "$DIR/mcp_responses_client.py" <<'PY'
import json
import sys
import urllib.error
import urllib.request

port, out = sys.argv[1], sys.argv[2]
url = f"http://127.0.0.1:{port}/v1/responses"
body = {
    "model": "Qwen/Qwen4-35B-A3B",
    "input": "Plan a one-year run of ace2-era5 starting 1979-01-01 with name my-first-year.",
    "tools": [{"type": "mcp", "server_label": "aimip_probe", "allowed_tools": ["aimip_plan"]}],
    "tool_choice": "auto",
    "max_output_tokens": 1024,
}
req = urllib.request.Request(url, data=json.dumps(body).encode(),
                             headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=600) as r:
        raw = r.read().decode()
        code = r.status
except urllib.error.HTTPError as e:
    raw = e.read().decode()
    code = e.code
except Exception as e:
    raw = f"EXC {type(e).__name__}: {e}"
    code = -1
print("STATUS=", code, flush=True)
print("BODY_HEAD=", raw[:600].replace("\n", " "), flush=True)
open(f"{out}/responses_body.json", "w").write(raw)
try:
    r = json.loads(raw)
    print("RESP_ID=", r.get("id"), flush=True)
    print("RESP_STATUS=", r.get("status"), "ERROR=", str(r.get("error"))[:300], flush=True)
    items = r.get("output") or []
    print("OUTPUT_TYPES=", [it.get("type") for it in items], flush=True)
    for it in items:
        if it.get("type") == "mcp_call":
            print("MCP_CALL=", it.get("server_label"), it.get("name"), str(it.get("arguments"))[:200],
                  "OUTPUT=", str(it.get("output"))[:200], flush=True)
        if it.get("type") == "message":
            txt = "".join(c.get("text", "") for c in it.get("content", []) if isinstance(c, dict))
            print("FINAL_TEXT=", txt[:300].replace("\n", " "), flush=True)
except Exception as e:
    print("PARSE_ERR=", e, flush=True)
PY
python3 "$DIR/mcp_responses_client.py" "$PORT" "$DIR" 2>&1 | tee "$DIR/mcp_responses_result_$J.txt"

kill "$SRV" "$STUB" 2>/dev/null
wait "$SRV" 2>/dev/null
echo "RESULT=vllm_mcp DONE"
