# Plan: an agentic LLM on MN5 that uses aimip-claima as a tool

Status: draft plan, 2026-12-22 (branch `plan/agentic-mn5-tool`). No implementation yet.

## Goal

Serve a model on an MN5 compute node (vLLM; Qwen4-35B-A3B on 4×H100) that can plan, validate and
run aimip-claima climate experiments through aimip's allow-listed tool surface, with **no laptop in
the orchestration path**: users send a request to an API served from the allocation; the service
calls the model, runs the tool loop against aimip, and returns the answer with provenance (run id,
digest, output paths). The two side projects supply the pieces: `mn5llms` serves the model and
runs evaluations, `mn5-gateway` is the operational contract and skill layer.

## Non-goals (v1)

- No autonomous approval: every state-changing tool call runs inside a grant recorded beforehand
  by a person; `--force`, cancelling others' jobs, host shell and arbitrary paths stay forbidden.
- Not a general-purpose coding agent. Tools = aimip's allow-listed set (`models`, `show`, `plan`,
  `propose_run`, `submit_approved`, `status`, `logs`, `ls`, `cancel`, `summary`) plus, if needed,
  read-only `hpc` status.
- No public exposure: the endpoint has no authentication; access stays behind an SSH tunnel or an
  authenticated gateway.

## What exists today (seams to reuse, not reinvent)

| Piece | Where | What it gives us |
|---|---|---|
| aimip MCP toolset | `src/aimip/mcp_server.py` (`aimip mcp`, stdio) | 10 allow-listed tools, input-validated; state-changing calls need `aimip approve <digest>` on a tty |
| aimip CLI | `aimip --json`, exit codes 0–5, 75 | structured, parseable results for an HTTP bridge |
| aimip approvals | `services/approval.py`, digest-bound, one-time, 10 min | the gate to replace with a recorded grant for unattended runs |
| aimip container | `container/Dockerfile`, `install/install-container.sh` | image that can run `aimip mcp` / `aimip --json` |
| aimip Slurm presets | `install/presets/mn5.json` | building block for running runs on MN5 (untested end to end) |
| mn5llms engine | `~/Documents/git/mn5llms` — `endpoint.py`, `launcher.py`, `transport.py`, `backends/`, `experiment.py`, `graders.py` | vLLM on MN5 rootfs via sbatch, health-wait, tunnel; YAML experiments with graders (no tool calls yet) |
| mn5-gateway pack | `~/Documents/git/mn5-gateway` — `skills/llm-serve`, `llm-tunnel`, `llm-ask`, `RULES.md` | the consent/serving/tunnel workflow; README names "tool-calling surface" as phase 2 |
| skills4mn5 `hpc` CLI | `scripts/hpc/hpc` (vendored here) | submitting, status, push, waivers (time-limited grants for jobs) |

Known caveats from earlier tests: Qwen4-35B-A3B serves on the custom 24 GB rootfs
(`/gpfs/projects/bsc32/llms/images/vllm-rootfs`) with `--gdn-prefill-backend triton`,
`--tensor-parallel-size 4`, `--max-model-len 65536` (~560 s load). Compute nodes have no
outbound network; `acc_debug` holds one job per user; a job bills the whole 4-GPU node.

## Target architecture (two nodes)

```
user (API client)
  │  ssh -N -L 8080:<nodeB>:8080 MN5ACC4    (only entry path; no public port on MN5)
  ▼
node B — tool node (allocation, no GPU needed for the loop)   node A — LLM node (4×H100)
┌───────────────────────────────────────────────┐   HTTP    ┌──────────────────────────┐
│ agent server (FastAPI)                        │◄─────────►│ vLLM                     │
│   OpenAI chat loop with tools, sessions, caps │  /v1/...  │ Qwen4-35B-A3B, TP4       │
│ aimip tool bridge (aimip --json / MCP stdio)  │           │ --enable-auto-tool-choice│
│ grant check + audit log                       │           │ --tool-call-parser <p>   │
│ aimip run root on GPFS                        │           └──────────────────────────┘
└───────────────────────────────────────────────┘
```

- **Node A** is only the model server (no tool loop): standard vLLM OpenAI API, reachable from
  node B over the job's network.
- **Node B** hosts the *agent server* — the missing component: it sends the tool schemas with the
  conversation, executes the returned `tool_calls` against aimip on the same node, feeds the
  results back, and loops until the model answers. It answers users on one port with a bearer
  token (even behind a tunnel).
- **Where the emulators run** — two variants, pick with the probe results:
  1. *Submit mode*: aimip on node B only prepares and calls `sbatch`; the climate runs land on
     other nodes as normal Slurm jobs with their own walltime. Node B needs no GPU; a single
     4-GPU node (vLLM on all 4, agent loop on its CPUs) is enough.
  2. *Local mode*: node B's 4 H100s run the emulators natively (aimip local execution), no queue
     wait per run; the 2-node job is the sandbox, bounded by its walltime.
- **Users reach the API through an SSH tunnel** (`ssh -N -L 8080:<nodeB>:8080 MN5ACC4`). A client
  on a laptop or another server is fine; the laptop carries no orchestration. A proper API gateway
  can replace the tunnel later.

## Work breakdown

### A. Agent server (new, ~300–500 lines + tests)
- FastAPI app; `POST /v1/chat` `{messages, session_id?}` → final answer + provenance + tool-call
  transcript; `GET /v1/health`, `GET /v1/sessions/{id}`.
- The loop: call vLLM `/v1/chat/completions` with `tools` + `tool_choice: auto`; for each
  `tool_call` validate the tool name and JSON arguments, call the tool (subprocess
  `aimip --json …` in a fixed run-root, or in-process `McpToolset`), append the `role: tool`
  message, repeat up to a step cap (e.g. 8) and a wall cap.
- Session state in a JSON file/SQLite under the run root; every tool call logged (name, args,
  result digest, timings) as JSONL for audit and evaluation.
- Refuse anything outside the grant (see C); never pass `--force`; no shell tool.
- Placement: inside aimip-claima as a new command (`aimip agent-serve`) reusing
  `agent/tools.py`, `services`, `McpToolset`, so the existing container just gains an entrypoint;
  the OpenAI tool JSON schema is derived from the existing toolset signatures.

### B. Tool transport
- v1: subprocess `aimip --json` per tool call in the agent server (stable contract, exit codes,
  no extra moving parts).
- v2 (if a remote MCP client is wanted): HTTP transport for `aimip mcp` (bearer token, 127.0.0.1
  bind by default), mirroring the existing web-UI security model (one-time token, no cookies).

### C. Grants replacing the tty approval
The blocker for unattended use: `submit_approved` / `cancel` require `aimip approve <digest>` on a
terminal. Proposal, modelled on the `hpc` waiver we already merged:
- `aimip grant start --models ace2-era5,... --max-runs N --max-members M --max-walltime 00:10:00
  --until DATE --tools submit_approved,cancel --account ehpc827` (recorded once by a person;
  written to `$AIMIP_STATE/grants/<id>.json`, 0600).
- Tool gate: `submit_approved` accepted only if the plan matches a live grant (model in list,
  members/runtime within limits, runs remaining); each use is counted and audited; expiry ends
  it. Without a grant, behaviour is unchanged (digest approval on the tty).
- `aimip grant status|end|list`; grants are local state, never committed, never pre-written by the
  agent.
- Decide whether `cancel` is covered by a grant at all (probably separate, explicit tool:
  cancelling own run inside a grant only).

### D. Serving side (mn5llms + gateway pack)
- vLLM flags for tool calling: `--enable-auto-tool-choice --tool-call-parser <parser>`; the parser
  name depends on what this vLLM nightly offers (see probe 3).
- mn5llms: a way to pass these flags to `launcher.build_sbatch` (e.g. `extra_args` in the
  endpoint config or a `--tool-parser` option on `up`); report the parser in `status`.
- Optional: an `agentic` experiment mode in `experiment.py` that sends `tools`, executes them
  against a local tool registry (aimip `--json`), and records full transcripts — then the
  existing graders can score tool use (name correct? arguments valid? plan acceptable?) and
  `report` compares candidate models on tool-use quality.
- Two-node job template: extend `launcher` with a 2-node template (node A `vllm serve`, node B
  agent server; srun per node like the multinode Ray template already does), or keep two jobs if
  probe 2 shows cross-job reachability.

### E. Skills, rules, docs
- mn5-gateway: new skill `llm-tools` (or extend `llm-tunnel`): how to point an agent at the
  tunnel, how to run the agent server on MN5, what the grant must say before tool calls can act.
- `scripts/hpc/RULES.md` (skills4mn5): scope an exception to "no agents on MN5" for an approved
  agent server inside an allocated job, with a recorded grant; keep the rule for coding agents and
  unattended loops elsewhere.
- mn5-gateway RULES.md: reword "endpoints stay local-only" to cover binding to the job-internal
  node address (still not public; token at the API edge).

### F. Evaluation (ties into CKB)
A small agentic battery served through the same API: prompts like "plan a 1-year ace2-era5 run
from 1979", "which model for an SST-forced 1-year experiment", "set up a 10-member ensemble from
1979 with seed 0"; graded on tool-call validity (valid date/forcing/model), plan acceptance, and
the final answer. mn5llms `graders.py` + `report` produce the per-model table; this is the
"tool-calling surface" phase 2 the gateway README asks for.

## Milestones

| # | What | Done when | Rough size |
|---|---|---|---|
| M0 | Probes (this branch): in-job TCP, cross-job TCP, `sbatch` from a compute node, vLLM tool calls on Qwen4 | results written in `docs/plans/` and below | done with this branch |
| M1 | Zero-code demo: tunnel + a local agent (Hermes) with `aimip mcp` (docker) and the tunneled endpoint | model calls `aimip models/plan`, human approves, run submits | 0.5 day |
| M2 | Grant mechanism in aimip + tests | `aimip grant start/end`, gate in `McpToolset`/`submit`, audit log, pytest | 1–2 days |
| M3 | Agent server `aimip agent-serve` inside the container | `curl /v1/chat` → tool loop with Qwen4 answered; tool calls audited; caps enforced | 2 days |
| M4 | vLLM tool-calling launch flags + mn5llms agentic experiment mode | tool-use run in YAML, graded report for ≥2 models | 1–2 days |
| M5 | 2-node job template + pack skill + RULES/docs updates | one sbatch starts node A + node B; a tunnel + curl completes an end-to-end experiment plan | 1 day |

**Status (2026-12-23).** M0 and M1 are done (see the probe results and the end-to-end demo
above). The container tool contract (slice 1 of M3) is on branch `feat/container-tool`: the MCP
SDK validation fix, `aimip.mcp_check`, the contract test, `docs/container-tool.md`. M2 (grants) is
done on branch `feat/tool-grants`: `aimip grant start|status|end` records a time-limited
budget in `$AIMIP_STATE/grants/`, `submit_approved` spends it for matching plans, uses go to
`$AIMIP_STATE/audit.jsonl`; `cancel` still needs the tty approval. M3's agent server is added on
branch `feat/agent-serve`: `aimip agent-serve` serves `POST /v1/chat` and `GET /v1/health`
(stdlib HTTP, bearer token, Host check, step/time/body caps, tool calls audited) and drives the
same ten tools over an OpenAI-compatible model endpoint. Probed on MN5 with Qwen4 in one
allocation (job 50536141): `aimip agent-serve` came up with `tools=10`, the model called `plan`
twice through `POST /v1/chat`, audit recorded `agent_chat` + 2 `agent_tool_call`, status ok; the
`plan` tool itself refused the probe run-root (needed `site init --trusted-group-parent
/gpfs/projects/bsc32`, fixed in `tools/probes/agentic-mn5/agent_serve_qwen4.sbatch`). A venv for
aimip on MN5 lives at `/gpfs/projects/bsc32/$USER/venvs/aimip-serve` (editable install of the
remote repo copy + `container/requirements-agent.txt`). Still to do: HTTP/SSE transport for
`aimip mcp`, an HPC job wrapper that runs Qwen4 + `agent-serve` in one allocation, M4 mn5llms
tool-calling launch flags and agentic experiments, M5 two-node job template + pack skill + RULES
carve-out.

## Risks / open points

- **Tool parser support for Qwen4/Inkling** on the nightly rootfs is unknown; and Inkling emits
  thinking prose that can break parsers (probe 3).
- **Node-to-node networking** across jobs vs inside one job decides the deployment shape (probe 1/2).
- **`sbatch` from compute nodes** decides whether the tool node can submit climate runs itself (probe 4).
- **Billing**: a 2-node job bills 2 nodes per hour; Qwen4 needs all 4 GPUs of node A; keep the
  tool node's GPUs busy (local-mode runs) or use 1 node.
- **Runaway agent**: grants are the cap; also cap steps/tokens per request and audit every call.
- **Secrets**: `.secrets` and user.yaml never leave the laptop; model weights stay on GPFS;
  no literals in committed files.
- **Three Slurm front doors** (`hpc`, `mn5llms`, `aimip submit`): each role keeps one owner —
  node B submits climate runs through aimip, node A's endpoint through the mn5llms template.

## Probe results (M0, 2026-12-22)

All on MN5 ACC H100 nodes, account `ehpc1164`, qos `acc_ehpc`, under a 5-job waiver
(`w-20261222-134559`); scripts in `tools/probes/agentic-mn5/`, logs on GPFS under
`/gpfs/projects/bsc32/$USER/aimip-claima-probes/logs/`.

1. **Two nodes in one job: TCP works** (job 50397318, 2 nodes, 22 s). Nodes `as02r4b03` and
   `as02r4b05` (10.2.102.x); node A connected to a listener on node B by hostname
   (`CONNECT_OK hostname as02r4b05 b'PONG PING'`; the listener saw the connection from
   10.2.102.99). Node names can be read with `srun --ntasks-per-node=1 hostname` (no `scontrol`
   permission needed). The second (IP) connect attempt got a connection reset only because the
   single-shot listener had already closed — it shows the host is reachable on that IP, not a
   block. → Node A ⇄ node B inside a job is a normal TCP network.
2. **Two separate jobs: only same-node verified** (jobs 50397341 listen / 50397343 connect).
   The scheduler co-located both 1-GPU jobs on the same node (`as02r1b19`), so the connection
   succeeded trivially; different nodes across jobs were **not** tested. → keep the 2-node
   single-job design as the default; cross-job reachability is still an open question.
3. **`sbatch` from a compute node works** (job 50397350, Slurm 25.05.9). It submitted a nested
   job (50397703, `SBATCH_RC=0`) which ran on another node (`as01r3b06`) and completed
   (`NESTED_JOB_OK`). → an aimip tool server on a compute node can submit climate runs itself.
4. **vLLM tool calling for Qwen4: confirmed with `--tool-call-parser qwen4`** (job 50397352 with
   `hermes`: model emitted a correct call in Qwen's XML syntax but vLLM returned it as text;
   job 50446163 on `acc_debug` with `qwen4`: **`tool_calls` populated** — `aimip_plan` with
   `{"model": "ace2-era5", "start": "1979-01-01", "length": "1y", "name": "my-first-year"}`,
   valid JSON; a second turn with the tool result came back as a proper final answer; ready in
   ~345 s). vLLM `0.1.dev26393+gf247de72b`, rootfs `vllm-rootfs`.
5. **vLLM MCP tool server: plumbing works, Qwen4 does not drive it yet** (job 50447605):
   vLLM accepts `--tool-server 127.0.0.1:45700`, connects to an MCP server over SSE
   (`MCPServer("aimip_probe")` from the rootfs's mcp 2.x), logs
   `MCPToolServer initialized with tools: ['aimip_probe']`, and `/v1/responses` with
   `tools: [{"type": "mcp", "server_label": "aimip_probe"}]` returns 200. But the answer was
   plain reasoning text that ran to `max_output_tokens` (1024) with **no `mcp_call`**, and
   `usage.input_tokens` was only 50 — the model never saw the tool schema in its prompt (the
   namespace-tool injection is harmony/gpt-oss oriented). → not usable with Qwen4 out of the
   box; the custom agent loop remains the path, or a prompt-level injection layer would be
   needed.

**Assessment.** In-job TCP and `sbatch` from a compute node both work, so the two-node single-job
topology is sound and node B can submit climate runs (submit mode). Tool calling works with
`--tool-call-parser qwen4` (valid `tool_calls`, correct arguments, working second turn). vLLM's
own MCP tool server registers the server but does not surface its tools to Qwen4 in this
nightly, so the custom agent loop (M3) stays the plan; the vLLM-native MCP route needs a
different model or a prompt-injection layer before it is an option. The grant gate (section C)
is needed either way because the agent calls tools without a human in the loop.

6. **End-to-end demo works** (job 50471329 on `acc_debug`, 2026-12-23): Qwen4 served on MN5
   (4×H100, `--tool-call-parser qwen4`, SSH tunnel to the laptop) driven by the local agent loop
   `agent_loop_demo.py` with the tools taken from `aimip mcp`'s `list_tools` (10 tools). The
   model called `plan {"model": "ace2-era5", "start": "1979-01-01", "length": "1y",
   "name": "demo"}`; the real `aimip plan` tool returned `ok=true`, digest `5e00d32a998d` and the
   plan card (1460 steps, forcing amip-hist, 39 inputs / ~20.5 GiB to fetch); the model's final
   answer summarised the card correctly. The same session on the host MCP client (no model)
   gave `models`/`show`/`plan` ok=true and a structured `ok=false` error for an unknown model —
   the MCP tool contract holds with the real `mcp==1.29.0` SDK after the `_wrap_mcp_call` fix.
