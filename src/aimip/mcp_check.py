"""Smoke-check the `aimip mcp` tool contract (stdlib only, no MCP client library needed).

Spawns `python -m aimip mcp` in a subprocess and speaks MCP over stdio directly (JSON-RPC 2.0,
newline-delimited): initialize, tools/list must show exactly the ten allow-listed tools, and a
read-only tools/call (`models`) must return the `{"aimip": "1", "ok": true, ...}` envelope.

    python -m aimip.mcp_check
    docker run --rm --network none --entrypoint python aimip-claima -B -m aimip.mcp_check

Exit codes: 0 the contract holds, 1 the contract is broken, 2 the server could not start
(for example the `mcp` package is not installed in the environment).
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
from typing import Any, Sequence

#: The allow-listed tools of `aimip mcp`, sorted. Keep in sync with `McpToolset`.
EXPECTED_TOOLS = (
    "cancel",
    "logs",
    "ls",
    "models",
    "plan",
    "propose_run",
    "show",
    "status",
    "submit_approved",
    "summary",
)

PROTOCOL_VERSION = "2024-11-05"


class McpCheckError(RuntimeError):
    """The MCP server could not be started or answered outside the protocol."""


class _StdioClient:
    """Minimal MCP stdio client: newline-delimited JSON-RPC 2.0 in one subprocess."""

    def __init__(self, argv: Sequence[str], stderr_file: Any) -> None:
        env = dict(os.environ)
        self._proc = subprocess.Popen(
            list(argv),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr_file,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=env,
        )
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        self._next_id = 0

    def _read(self) -> None:
        assert self._proc.stdout is not None
        for line in self._proc.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _send(self, message: dict[str, Any]) -> None:
        assert self._proc.stdin is not None
        try:
            self._proc.stdin.write(json.dumps(message) + "\n")
            self._proc.stdin.flush()
        except BrokenPipeError as exc:
            raise McpCheckError("server closed its stdin") from exc

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def request(self, method: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        self._next_id += 1
        req_id = self._next_id
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        while True:
            try:
                line = self._lines.get(timeout=timeout)
            except queue.Empty as exc:
                raise McpCheckError(f"timed out after {timeout:.0f}s waiting for {method}") from exc
            if line is None:
                rc = self._proc.poll()
                raise McpCheckError(f"server exited before answering {method} (exit code {rc})")
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                raise McpCheckError(f"server wrote non-JSON on stdout: {line[:200]!r}") from exc
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise McpCheckError(f"{method} failed: {msg['error']}")
                return msg

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=5)


def check(timeout: float = 60.0, argv: Sequence[str] | None = None) -> dict[str, Any]:
    """Run the MCP contract check and return a summary dict; raises `McpCheckError` on failure."""
    server_argv = list(argv) if argv is not None else [sys.executable, "-m", "aimip", "mcp"]
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as err:
        client = _StdioClient(server_argv, err)
        try:
            init = client.request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "aimip-mcp-check", "version": "1"},
                },
                timeout,
            )
            info = (init.get("result") or {}).get("serverInfo") or {}
            client.notify("notifications/initialized", {})
            listed = client.request("tools/list", {}, timeout)
            tools = (listed.get("result") or {}).get("tools") or []
            names = tuple(sorted(str(t.get("name", "")) for t in tools))
            missing = sorted(set(EXPECTED_TOOLS) - set(names))
            extra = sorted(set(names) - set(EXPECTED_TOOLS))
            schemas_ok = all(isinstance(t.get("inputSchema"), dict) for t in tools)
            if missing or extra or not schemas_ok:
                raise McpCheckError(
                    f"tool list mismatch: missing={missing} extra={extra} schemas_ok={schemas_ok}"
                )
            called = client.request("tools/call", {"name": "models", "arguments": {}}, timeout)
            result = called.get("result") or {}
            if result.get("isError"):
                raise McpCheckError(f"tools/call models returned an error: {result}")
            texts = [c.get("text", "") for c in (result.get("content") or []) if c.get("type") == "text"]
            if not texts:
                raise McpCheckError("tools/call models returned no text content")
            payload = json.loads(texts[0])
            if payload.get("aimip") != "1" or payload.get("ok") is not True:
                raise McpCheckError(f"tools/call models returned an unexpected envelope: {texts[0][:200]}")
            result_value = payload.get("result")
            if isinstance(result_value, list):
                models_count = len(result_value)
            elif isinstance(result_value, dict):
                models_count = len(result_value.get("models") or [])
            else:
                models_count = None
            if not models_count:
                raise McpCheckError(f"tools/call models returned no models: {texts[0][:200]}")
            return {
                "server": info.get("name"),
                "version": info.get("version"),
                "tools": list(names),
                "models_count": models_count,
            }
        finally:
            client.close()
            err.seek(0)
            stderr_text = err.read().strip()


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for `python -m aimip.mcp_check`; exit code 0 when the contract holds."""
    args = list(sys.argv[1:] if argv is None else argv)
    timeout = 60.0
    if "--timeout" in args:
        i = args.index("--timeout")
        try:
            timeout = float(args[i + 1])
        except (IndexError, ValueError):
            print("usage: python -m aimip.mcp_check [--timeout SECONDS]", file=sys.stderr)
            return 2
        del args[i : i + 2]
    if args and args[0] in ("-h", "--help"):
        print("usage: python -m aimip.mcp_check [--timeout SECONDS]", file=sys.stderr)
        return 0
    try:
        summary = check(timeout=timeout)
    except McpCheckError as exc:
        message = str(exc)
        print(f"MCP_CHECK=FAIL reason={message}", file=sys.stderr)
        print("MCP_CHECK=FAIL", flush=True)
        # A server that could not start is usually a missing `mcp` package, not a contract break.
        return 2 if "exited before" in message else 1
    print(
        "MCP_CHECK=OK server={server} version={version} tools={n_tools} models={n_models}".format(
            n_tools=len(summary["tools"]), n_models=summary["models_count"], **summary
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
