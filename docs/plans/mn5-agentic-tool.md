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

Filled in after the run; scripts are in `tools/probes/agentic-mn5/`.
