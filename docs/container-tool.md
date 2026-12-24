# Running the container as an agent tool

The published image (`ghcr.io/claima-eu/aimip-claima:<version>`) is the easiest way to give an
AI agent aimip-claima as a tool. Its entry point is the `aimip` command itself
(`ENTRYPOINT ["python", "-B", "-m", "aimip"]`), and it already contains the optional packages
the tool surfaces need (`mcp` for the MCP server, the `chat` assistant's packages, matplotlib
for the web UI) plus the model environments.

There are two tool surfaces:

| Surface | Use | Gate |
|---|---|---|
| `aimip mcp` | MCP server over stdio for an MCP host (10 allow-listed tools, see below) | state-changing calls need `aimip approve <digest>` |
| `aimip --json …` | every CLI command with one JSON object on stdout and fixed exit codes ([console.md](console.md)) | `run --approve` asks on the terminal |

The MCP tools are exactly: `models`, `show`, `plan`, `propose_run`, `submit_approved`, `status`,
`logs`, `ls`, `cancel`, `summary`. `models`, `show`, `plan`, `status`, `logs`, `ls` and
`summary` are read-only; `propose_run` prepares a run and a digest; `submit_approved` and
`cancel` change state on the cluster and need an approval made out of band.

## Run it as an MCP tool (stdio)

The server reads JSON-RPC on stdin and writes it on stdout, so run the container with `-i`
(keep stdin open), no network for the tool session, and the three directories the tool needs:

| Mount / variable | What it holds | Notes |
|---|---|---|
| `AIMIP_DATA` (e.g. `/data`) | `aimip.lock`, downloaded model weights and inputs, code snapshots | `:ro` is fine for `models`/`show`/`plan`/`status`/`logs`/`ls`/`summary`; writable only for the `setup …` commands that download |
| `AIMIP_STATE` (e.g. `/state`) | proposals and approvals (`$AIMIP_STATE/proposals/`, `$AIMIP_STATE/approvals/`) | create it `chmod 700`, owned by the user; default is `<run_root>/.aimip-state` |
| `AIMIP_SITE_CONFIG` (or `$AIMIP_HOME/site.json`) | `site.json`: run root, scheduler, partitions, account | from your installation (`install-container.sh` writes it); it names where runs go |
| run root | the directory `site.json` `run_root` points at | mount it at the same path inside the container |

```bash
docker run --rm -i --network none \
  -v /path/to/aimip-data:/data:ro \
  -v /path/to/aimip-site.json:/config/site.json:ro \
  -v /path/to/aimip-runs:/runs \
  -v /path/to/aimip-state:/state \
  -e AIMIP_DATA=/data \
  -e AIMIP_SITE_CONFIG=/config/site.json \
  -e AIMIP_STATE=/state \
  ghcr.io/claima-eu/aimip-claima:1.4.0 mcp
```

An MCP host configuration with these arguments is in
[`container/mcp-client.example.json`](../container/mcp-client.example.json) — replace the
`/path/to/...` entries (and `docker` with `podman` if that is your runtime). The host launches
the container itself, so `--network none` only stops the tool session from reaching the
network; the MCP host still talks to the server over the container's stdin/stdout.

The steps for a run are the same as in the console:

1. the agent calls `plan` (or `propose_run`) and shows the plan card with its digest;
2. a person approves `propose_run`'s digest from a terminal that sees the **same**
   `AIMIP_STATE`: `aimip approve <8 hex of the digest>` (`aimip approve --state-dir …` works
   too, and in a container installation the installer's `aimip` wrapper is the same command);
3. the agent calls `submit_approved` with the digest, then `status`, `logs` and `summary`.

An approval is one-use, expires after 10 minutes, and is refused if the plan changed. In a
container installation the submit command is shown for you to run on the host, because Slurm
commands run outside the container ([console.md](console.md)).

Instead of approving every digest at a terminal, a person can record a time-limited budget once
(`aimip grant start --models ace2-era5 --max-runs 2 --max-members 1 --max-walltime 02:00:00
--until 2026-12-31`; see
[console.md](console.md#grants-for-unattended-submissions)). The agent's `submit_approved` then
spends one run of the grant for a matching plan, and every use is written to
`$AIMIP_STATE/audit.jsonl` — give the container the same `AIMIP_STATE` directory as the person
who records the grant. `cancel` still needs the terminal approval.

## Agent server inside the container

The same image also carries `aimip agent-serve`, the HTTP chat API where an OpenAI-compatible
model drives the tools (see [console.md](console.md#agent-server-aimip-agent-serve)):

```bash
ssh -N -L 45125:<mn5-compute-node>:45125 <login-host>          # reach the vLLM server
docker run --rm -p 127.0.0.1:8080:8080 \
  -v aimip-data:/data -v aimip-state:/state -v aimip-runs:/run-root \
  -e AIMIP_SITE_CONFIG=/etc/aimip/site.json \
  aimip-claima agent-serve --host 0.0.0.0 \
  --model-endpoint http://host.docker.internal:45125/v1 --model Qwen/Qwen4-35B-A3B
```

`--host 0.0.0.0` is inside the container (publish the port on `127.0.0.1` only); pass
`--allow-remote` there and keep the printed bearer token private. Submissions still go through
`aimip approve` or a recorded `aimip grant`.

## Check the contract

`aimip.mcp_check` speaks MCP to a freshly started `aimip mcp` over stdio with the standard
library only: it runs `initialize`, requires the exact ten tools in `tools/list`, and calls the
read-only `models` tool. It works on a host install and inside the image, and is run by the
pytest suite wherever the `mcp` package is installed (CI and the image build do).

```bash
python -m aimip.mcp_check        # on the host, in the installation's environment
docker run --rm --network none --entrypoint python \
  -v /path/to/aimip-data:/data:ro -e AIMIP_DATA=/data \
  ghcr.io/claima-eu/aimip-claima:1.4.0 -B -m aimip.mcp_check
# MCP_CHECK=OK server=aimip version=1.29.0 tools=10 models=22
```

Exit codes: 0 the contract holds, 1 the contract is broken, 2 the server could not start
(usually the `mcp` package is missing from the environment).

## Notes

- Keep the image tag pinned to a released version; `:latest` and dev tags change under you.
- Do not bake secrets, tokens or `site.json` credentials into the image; pass directories by
  mount and secrets as environment variables at run time only.
- The image runs as root; pass `--user "$(id -u):$(id -g)"` if you want files written with your
  own uid, and create the state directory `chmod 700` first (the server refuses a
  group/world-accessible state directory).
- For a full installation managed by the installer (image plus wrapper scripts),
  `install/install-container.sh` is still the recommended path; this page is about handing the
  image to an agent.
