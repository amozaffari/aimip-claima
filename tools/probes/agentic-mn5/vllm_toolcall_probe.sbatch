#!/bin/bash
# Probe 3: does vLLM on the MN5 rootfs serve OpenAI tool calling for Qwen4-35B-A3B?
# Starts the server with --enable-auto-tool-choice and a tool-call parser picked from the
# parsers this vLLM offers, sends a chat request with an aimip_plan tool, feeds the tool
# result back, and records the responses under /gpfs/projects/bsc32/%u/aimip-claima-probes/.
#SBATCH --account=ehpc1164
#SBATCH --qos=acc_ehpc
#SBATCH --gres=gpu:4
#SBATCH --nodes=1
#SBATCH --cpus-per-task=80
#SBATCH --time=00:35:00
#SBATCH --job-name=probe-vllm-tools
#SBATCH --output=/gpfs/projects/bsc32/%u/aimip-claima-probes/logs/%x-%j.out
set -uo pipefail
module purge
module load singularity
export VLLM_CACHE_ROOT=/gpfs/projects/bsc32/llms/images/.vllm_cache
export HF_HUB_OFFLINE=1
mkdir -p "$VLLM_CACHE_ROOT"
ROOTFS=/gpfs/projects/bsc32/llms/images/vllm-rootfs
MODEL=/gpfs/projects/bsc32/llms/models/Qwen/Qwen4-35B-A3B
PORT=45123
DIR=/gpfs/projects/bsc32/$USER/aimip-claima-probes
mkdir -p "$DIR"
J=${SLURM_JOB_ID:-manual}
echo "probe=vllm_tools job=$J node=$(hostname) $(date)"
nvidia-smi --query-gpu=index,name,memory.total --format=csv,noheader | head -4

# Which tool-call parsers does this vLLM offer?
singularity exec --nv --env LD_LIBRARY_PATH=/.singularity.d/libs "$ROOTFS" \
  python3 -c "from vllm.tool_parsers import ToolParserManager as M; print('TOOL_PARSERS=' + ','.join(sorted(M.list_registered())))" \
  > "$DIR/parsers_$J.txt" 2>&1 || true
echo "--- parsers ---"
tail -3 "$DIR/parsers_$J.txt"

PREF=${1:-qwen4}
PARSERS=$(grep -h '^TOOL_PARSERS=' "$DIR/parsers_$J.txt" | head -1 | cut -d= -f2-)
PARSER=""
for p in "$PREF" qwen4 qwen3_coder qwen3_xml hermes; do
  case ",$PARSERS," in *",$p,"*) PARSER=$p; break ;; esac
done
if [ -z "$PARSER" ]; then
  PARSER=$(echo "$PARSERS" | cut -d, -f1)
  case "$PARSER" in ERR*|"") PARSER=hermes ;; esac
fi
echo "PARSER=$PARSER (offered: ${PARSERS:-none})"

singularity exec --nv --env LD_LIBRARY_PATH=/.singularity.d/libs "$ROOTFS" \
  python3 -m vllm.entrypoints.openai.api_server \
    --model "$MODEL" \
    --served-model-name Qwen/Qwen4-35B-A3B \
    --port "$PORT" --tensor-parallel-size 4 \
    --gpu-memory-utilization 0.9 --max-model-len 65536 \
    --gdn-prefill-backend triton \
    --trust-remote-code \
    --enable-auto-tool-choice --tool-call-parser "$PARSER" \
    > "$DIR/server_$J.log" 2>&1 &
SRV=$!
echo "server pid=$SRV"
ok=0
for i in $(seq 1 60); do
  sleep 15
  if curl -s --max-time 5 "http://localhost:$PORT/v1/models" | grep -q Qwen4; then ok=1; break; fi
  if ! kill -0 "$SRV" 2>/dev/null; then
    echo "SERVER_DIED at poll $i"
    tail -60 "$DIR/server_$J.log"
    exit 1
  fi
done
if [ "$ok" != "1" ]; then
  echo "SERVER_TIMEOUT"
  tail -60 "$DIR/server_$J.log"
  kill "$SRV" 2>/dev/null
  exit 1
fi
echo "READY after ~$((i * 15))s on port $PORT"

cat > "$DIR/toolcall_client.py" <<'PY'
import json, sys, urllib.request

port = sys.argv[1]
out = sys.argv[2]
base = f"http://127.0.0.1:{port}/v1/chat/completions"

tools = [{
    "type": "function",
    "function": {
        "name": "aimip_plan",
        "description": "Validate and plan an aimip-claima climate model run; returns a plan digest and card.",
        "parameters": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "registered model id, e.g. ace2-era5"},
                "start": {"type": "string", "description": "ISO start date, e.g. 1979-01-01"},
                "length": {"type": "string", "description": "run length, e.g. 1y or 30d"},
                "name": {"type": "string"},
            },
            "required": ["model", "start"],
        },
    },
}]
system = {"role": "system", "content": "You are a climate experiment assistant. Use the aimip_plan tool to plan runs; do not invent parameters."}
user = {"role": "user", "content": "Plan a one-year run of ace2-era5 starting 1979-01-01 with the name my-first-year."}


def call(messages, max_tokens=1024):
    body = {"model": "Qwen/Qwen4-35B-A3B", "messages": messages, "tools": tools,
            "tool_choice": "auto", "temperature": 0.2, "max_tokens": max_tokens}
    req = urllib.request.Request(base, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)


res = {}
r1 = call([system, user])
json.dump(r1, open(f"{out}/turn1.json", "w"), indent=1)
m1 = r1["choices"][0]["message"]
tc = m1.get("tool_calls") or []
print("TURN1_HAS_TOOL_CALLS=", bool(tc), flush=True)
for t in tc:
    f = t.get("function", {})
    print("TURN1_TOOL_NAME=", f.get("name"), flush=True)
    args = f.get("arguments")
    try:
        print("TURN1_ARGS_OK=", json.dumps(json.loads(args)), flush=True)
    except Exception as e:
        print("TURN1_ARGS_BAD=", repr(args)[:300], e, flush=True)

if tc:
    msgs = [system, user, m1]
    for t in tc:
        msgs.append({"role": "tool", "tool_call_id": t.get("id", "call_0"),
                     "content": json.dumps({"ok": True, "digest": "deadbeef1234",
                                            "card": "ace2-era5 1979-01-01 1y, 2 members, estimate 24 GPU-min"})})
    r2 = call(msgs, max_tokens=512)
    json.dump(r2, open(f"{out}/turn2.json", "w"), indent=1)
    m2 = r2["choices"][0]["message"]
    txt = m2.get("content") or ""
    print("TURN2_CONTENT_LEN=", len(txt), flush=True)
    print("TURN2_CONTENT=", txt[:500].replace("\n", " "), flush=True)
else:
    print("TURN1_CONTENT=", (m1.get("content") or "")[:400].replace("\n", " "), flush=True)
PY
python3 "$DIR/toolcall_client.py" "$PORT" "$DIR" 2>&1 | tee "$DIR/toolcall_result_$J.txt"

kill "$SRV" 2>/dev/null
wait "$SRV" 2>/dev/null
echo "RESULT=vllm_tools DONE"
