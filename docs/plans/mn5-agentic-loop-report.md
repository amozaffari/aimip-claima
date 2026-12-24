# Qwen4 on MN5 using aimip-claima as a tool — working end-to-end

2026-12-23 · aimip-claima branch `feat/container-tool` · MN5 account `ehpc1164`, qos `acc_debug`

**Result.** A Qwen4-35B-A3B model served on a MareNostrum 5 compute node (4×H100) was given
aimip-claima's ten MCP tools, asked to plan a climate experiment, and did it: it called the
`plan` tool with valid arguments, received the real plan (digest `5e00d32a998d`), and answered
with a correct summary of the plan card. The tool server was the same `aimip mcp` code the
container image runs as `docker run … aimip-claima mcp`, driven with the real `mcp==1.29.0` SDK
(the version pinned in the image).

## What was put together

| Piece | What ran | Where |
|---|---|---|
| Model | Qwen4-35B-A3B, vLLM `0.1.dev26393` nightly rootfs, `--tensor-parallel-size 4`, `--max-model-len 65536`, `--gdn-prefill-backend triton`, `--enable-auto-tool-choice --tool-call-parser qwen4` | MN5 ACC node, Slurm job `50471329` (`acc_debug`), ready after ~7 min |
| Tool server | `python -m aimip mcp` (stdio MCP, 10 allow-listed tools: `models, show, plan, propose_run, submit_approved, status, logs, ls, cancel, summary`) | host install (same package/code as the image entrypoint) |
| Transport | SSH tunnel `-L 45125:<node>:45125 MN5ACC4` (MN5 compute nodes have no public ingress) | laptop ↔ login node ↔ compute node |
| Agent loop | `tools/probes/agentic-mn5/agent_loop_demo.py`: builds OpenAI tool schemas from MCP `list_tools`, calls the tunneled `/v1/chat/completions`, executes returned `tool_calls` against the MCP session, feeds results back | laptop |
| Demo server job | `tools/probes/agentic-mn5/vllm_agent_demo_serve.sbatch` (vLLM + endpoint file + stop sentinel) | MN5 job `50471329`, 00:08:11 total |

## Findings that made it possible (probed on MN5, same day)

| Probe (job) | Outcome |
|---|---|
| Two nodes of one Slurm job, TCP (`50397318`) | works by hostname (`as02r4b03` → `as02r4b05`) |
| Two separate Slurm jobs, TCP (`50397341/43`) | only same-node verified (scheduler co-located them); keep one 2-node job for the future split |
| `sbatch` from a compute node (`50397350`) | works (Slurm 25.05.9); the nested job ran on another node |
| vLLM tool calling, Qwen4 (`50397352`, `50446163`) | **`--tool-call-parser qwen4` works**: `tool_calls` populated, valid JSON; `hermes` returns the call as text. ~345 s to ready |
| vLLM-native MCP tool server (`--tool-server`, responses API) (`50447605`) | registers the MCP server (`MCPToolServer initialized with tools: ['aimip_probe']`) but Qwen4 never gets a tool schema in the prompt (`input_tokens` 50, no `mcp_call`) — not usable with Qwen4; the loop must stay client-side |
| `aimip mcp` with the **real** `mcp==1.29.0` SDK (host) | after one fix below: `MCP_CHECK=OK server=aimip version=1.29.0 tools=10 models=22`; `models`/`show`/`plan` answer `ok=true`, unknown model returns a structured `ok=false` error |

**Bug fixed on the way.** With the real `mcp` SDK every `aimip mcp` `tools/call` failed: the tool
wrapper kept the method's own return annotation (`list[dict]` for `models`), FastMCP validated the
`{"aimip": "1", "ok": …}` envelope against it and rejected it. The repo's tests used a fake SDK,
so it was invisible. Fixed in `mcp_server._wrap_mcp_call` (wrapper now declares a plain `dict`
return); a contract test (`tests/test_mcp_contract.py`) and `python -m aimip.mcp_check` guard it.

## The loop, as it ran

1. MCP handshake: `MCP server=aimip tools_offered=10 (models,show,plan,propose_run,submit_approved,status,logs,ls,cancel,summary)`.
2. Prompt: “Plan a one-year run of ace2-era5 starting 1979-01-01, named demo.”
3. Model output: `tool_call plan {"model": "ace2-era5", "start": "1979-01-01", "length": "1y", "name": "demo"}`.
4. Tool executed (`aimip plan` with a local site config): `ok=true`, digest
   `5e00d32a998d552453268fa0b23216a019b382cf14310233730c3f2d8932591c`, plan card: 1979-01-01 →
   1980-01-01, 1460 steps (6 h), 1 member, forcing `amip-hist`, 39 inputs / ~20.5 GiB to fetch,
   estimate 0.064 GPU-h, output `<run_root>/demo`.
5. Model final answer summarised the card correctly (digest, model, period, forcing, inputs,
   resources, output path).

## Limits and next steps

- **Only read-only tool use was demonstrated.** `submit_approved`/`cancel` still require
  `aimip approve <digest>` on a terminal. Unattended submission needs the recorded-grant
  mechanism (plan section C, slice 2); the model was not allowed to start a run.
- **The agent loop is a demo script, not the product.** Next step is `aimip agent-serve` (or
  equivalent) inside the container, plus an HTTP/SSE transport for `aimip mcp` (plan M3/B).
- **The container image was not rebuilt.** The identical `aimip mcp` code and the same `mcp`
  pin ran from the host install; the image build (CI, ~3 h CUDA) should run the contract check
  (`--entrypoint python … -B -m aimip.mcp_check`) once rebuilt.
- **One model, one task, no approval-free submit, no queue wait on `acc_ehpc`** (multi-hour);
  `acc_debug` (one job at a time) ran 4×H100 probes within minutes.
- Probe/plan docs: `docs/plans/mn5-agentic-tool.md`, `tools/probes/agentic-mn5/README.md`.
  Demo scripts and the MCP fix are committed on `feat/container-tool` (local, unpushed):
  `bd5f820` (tool contract + fix), `f0b4a08` (demo).
