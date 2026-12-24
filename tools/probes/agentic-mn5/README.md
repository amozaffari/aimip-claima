# M0 probes: agentic LLM on MN5 + aimip-claima

Small Slurm jobs on MN5 ACC that answer the open questions in
[`docs/plans/mn5-agentic-tool.md`](../../../docs/plans/mn5-agentic-tool.md):

| script | question | result (2026-12-22, ehpc1164 / acc_ehpc) |
|---|---|---|
| `two_node_probe.sbatch` | TCP between the two nodes of ONE job | **works** by hostname (job 50397318, as02r4b03 → as02r4b05) |
| `cross_job_probe.sbatch listen` + `connect` | TCP between TWO separate jobs | only same-node verified (both landed on as02r1b19); different nodes untested |
| `sbatch_from_compute_probe.sbatch` | can a compute node call `sbatch` | **works** (Slurm 25.05.9; nested job ran on another node) |
| `vllm_toolcall_probe.sbatch` | vLLM tool calling for Qwen4 on the rootfs | **works with `--tool-call-parser qwen4`**: valid `tool_calls`, correct arguments, second turn answers (job 50446163; `hermes` did not parse: 50397352) |
| `vllm_mcp_probe.sbatch` | vLLM MCP tool server (Responses API, `--tool-server`) with Qwen4 | vLLM connects to the SSE MCP stub (`MCPToolServer initialized with tools: ['aimip_probe']`); `/v1/responses` 200 but no `mcp_call` — tool schema not in the prompt (job 50447605) |
| `vllm_agent_demo_serve.sbatch` + `agent_loop_demo.py` | end-to-end: Qwen4 on MN5 drives the aimip MCP tools through a local agent loop | **works** (job 50471329): model called `plan {"model": "ace2-era5", "start": "1979-01-01", "length": "1y", "name": "demo"}`, got digest `5e00d32a998d`, and answered with the plan card |
| `agent_serve_qwen4.sbatch` | `aimip agent-serve` + Qwen4 (vLLM) in one MN5 allocation; `curl POST /v1/chat` | **loop works** (job 50536141): health `tools=10`, Qwen4 called `plan` twice (`length: "1Y"` then `"1y"`), audit had `agent_chat` + 2 `agent_tool_call`, status ok; `plan` itself was rejected because the probe's `site init --preset local` run-root under `/gpfs/projects/bsc32` needs `--trusted-group-parent /gpfs/projects/bsc32` (fixed in the sbatch) |
| `offline_parser_check.py` | run vLLM tool parsers over a captured answer without a GPU | usability test for `qwen4`/`qwen3_coder`/`qwen3_xml`/`hermes` |

Logs and responses from the run are on GPFS under
`/gpfs/projects/bsc32/$USER/aimip-claima-probes/` (job logs in `logs/`).

## Notes from running them

- `#SBATCH --cpus-per-task` must be at least `nodes * gpus_per_node * 20` (MN5 policy):
  a 1-GPU job needs 20 CPUs, 2 nodes with `--gres=gpu:1` per node would need 40.
- `scontrol show hostnames` needs privileges this account lacks; node names are read with
  `srun --nodes=2 --ntasks=2 --ntasks-per-node=1 hostname` instead.
- The probe listeners accept ONE connection and exit, so a second attempt (by IP) gets a
  connection reset — that is the probe design, not a network block.
- Submit with `scripts/hpc/hpc submit -A <account> -q long <script>` after
  `scripts/hpc/hpc push tools/probes/agentic-mn5`; logs are under `%u/aimip-claima-probes/logs`.
- vLLM rootfs: `/gpfs/projects/bsc32/llms/images/vllm-rootfs`; model
  `/gpfs/projects/bsc32/llms/models/Qwen/Qwen4-35B-A3B`; flags `--gdn-prefill-backend triton`,
  `--max-model-len 65536`, `--tensor-parallel-size 4` (load ~420-560 s).
