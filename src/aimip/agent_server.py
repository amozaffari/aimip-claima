"""Stdlib HTTP agent server (`aimip agent-serve`): an OpenAI-compatible model drives the aimip tools.

`aimip agent-serve --model-endpoint http://127.0.0.1:45125/v1 --model Qwen/Qwen4-35B-A3B` starts a
small HTTP API (stdlib `ThreadingHTTPServer`, no extra dependencies) with two routes:

    POST /v1/chat    {"messages": [{"role": "user", "content": "..."}]}   (or {"prompt": "..."})
                     -> {"aimip": "1", "ok": true, "result": {"answer", "status", "steps",
                          "tool_calls": [{"name", "arguments", "content"}]}}
    GET  /v1/health  -> model, endpoint, tool count

The server offers the model exactly the `aimip mcp` tool list (`models`, `show`, `plan`,
`propose_run`, `submit_approved`, `status`, `logs`, `ls`, `cancel`, `summary`) with the MCP input
schemas, executes returned `tool_calls` in-process against `McpToolset` (the same tool wrapper the
MCP server binds, so results are the `{"aimip": "1", "ok": ...}` envelope) and loops until the
model answers, the `--max-steps` cap is hit, or the request times out. Every tool call and chat is
appended to `$AIMIP_STATE/audit.jsonl` (`record_audit_event`). Approval rules are unchanged:
`submit_approved` needs `aimip approve <digest>` or a matching `aimip grant`, `cancel` needs the
tty approval.

Security defaults follow the web UI: binds `127.0.0.1` (any other address needs `--allow-remote`),
requires a bearer token (generated at start unless `--token` is given), strict `Host` check,
bounded request bodies and concurrent chats, and no shell/command tools.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

from . import __version__
from .errors import AimipError, ValidationError
from .mcp_server import MCP_INSTALL_HINT, McpToolset, _wrap_mcp_call, build_fastmcp_server
from .services import record_audit_event

TOOL_NAMES = (
    "models",
    "show",
    "plan",
    "propose_run",
    "submit_approved",
    "status",
    "logs",
    "ls",
    "cancel",
    "summary",
)

DEFAULT_SYSTEM_PROMPT = (
    "You are a climate experiment assistant. You have aimip tools; use the provided tools to do "
    "what the user asks and do not invent parameter values. Runs are only started after a person "
    "approves them (or within a recorded grant); report the digests and paths the tools return."
)

MAX_BODY_BYTES = 256 * 1024
MAX_MESSAGE_CHARS = 32_000
MAX_CONCURRENT_CHATS = 4


@dataclass
class AgentConfig:
    """Settings of the agent server; built by `main()` or directly in tests."""

    model_endpoint: str
    model: str
    token: str = ""
    host: str = "127.0.0.1"
    port: int = 8080
    state_dir: str | None = None
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    max_steps: int = 8
    max_tokens: int = 1024
    temperature: float = 0.2
    timeout: float = 300.0
    api_key_env: str | None = None
    allow_remote: bool = False
    wrapped: dict[str, Any] = field(default_factory=dict, repr=False)
    tools_schema: list[dict[str, Any]] = field(default_factory=list, repr=False)

    def model_api_key(self) -> str:
        env_name = self.api_key_env or "AIMIP_AGENT_MODEL_KEY"
        return os.environ.get(env_name, "").strip()


def _build_tools(cfg: AgentConfig) -> None:
    """Create the McpToolset and the OpenAI tool schemas from the FastMCP tool list."""
    toolset = McpToolset(state_dir=cfg.state_dir)
    cfg.wrapped = {name: _wrap_mcp_call(getattr(toolset, name)) for name in TOOL_NAMES}
    server = build_fastmcp_server(toolset)
    listed = asyncio.run(server.list_tools())
    schemas: list[dict[str, Any]] = []
    for tool in listed:
        if tool.name not in cfg.wrapped:
            continue
        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or tool.name,
                    "parameters": tool.inputSchema or {"type": "object", "properties": {}},
                },
            }
        )
    cfg.tools_schema = schemas


def _chat_completion(cfg: AgentConfig, messages: list[dict[str, Any]]) -> dict[str, Any]:
    """POST one chat completion with the aimip tools to the OpenAI-compatible model endpoint."""
    url = cfg.model_endpoint.rstrip("/") + "/chat/completions"
    body = {
        "model": cfg.model,
        "messages": messages,
        "tools": cfg.tools_schema,
        "tool_choice": "auto",
        "temperature": cfg.temperature,
        "max_tokens": cfg.max_tokens,
    }
    headers = {"Content-Type": "application/json"}
    api_key = cfg.model_api_key()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers)
    with urllib.request.urlopen(req, timeout=cfg.timeout) as resp:
        return json.load(resp)


def _validated_messages(cfg: AgentConfig, body: Any) -> list[dict[str, Any]]:
    """Validate the chat request body and build the message list with the system prompt first."""
    if not isinstance(body, dict):
        raise ValidationError("Request body must be a JSON object.")
    raw = body.get("messages")
    if raw is None and isinstance(body.get("prompt"), str):
        raw = [{"role": "user", "content": body["prompt"]}]
    if not isinstance(raw, list) or not raw:
        raise ValidationError("Provide `messages` (list) or `prompt` (string).")
    system_extra: list[str] = []
    messages: list[dict[str, Any]] = []
    total = 0
    has_user = False
    for item in raw:
        if not isinstance(item, dict):
            raise ValidationError("Each message must be an object with role and content.")
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "system"):
            raise ValidationError("Only 'user' and 'system' messages are accepted.")
        if not isinstance(content, str):
            raise ValidationError("Message content must be a string.")
        total += len(content)
        if role == "system":
            if content.strip():
                system_extra.append(content.strip())
        else:
            has_user = True
            messages.append({"role": "user", "content": content})
    if not has_user:
        raise ValidationError("At least one 'user' message is required.")
    if total > MAX_MESSAGE_CHARS:
        raise ValidationError(f"Messages exceed {MAX_MESSAGE_CHARS} characters.")
    system = "\n".join([cfg.system_prompt.strip(), *system_extra]).strip()
    return [{"role": "system", "content": system}, *messages]


def _execute_tool(cfg: AgentConfig, session_id: str, name: str, raw_args: Any) -> str:
    """Execute one model tool call in-process and return the JSON envelope text for the model."""
    args: Any = {}
    result: dict[str, Any] | None = None
    if name not in cfg.wrapped:
        result = {"aimip": "1", "ok": False,
                  "error": {"code": "unknown_tool", "message": f"Unknown tool {name!r}."}}
    elif isinstance(raw_args, str):
        try:
            args = json.loads(raw_args) if raw_args.strip() else {}
        except json.JSONDecodeError as exc:
            result = {"aimip": "1", "ok": False,
                      "error": {"code": "invalid_arguments",
                                "message": f"Invalid JSON arguments: {exc}"}}
    elif isinstance(raw_args, dict):
        args = raw_args
    else:
        result = {"aimip": "1", "ok": False,
                  "error": {"code": "invalid_arguments",
                            "message": "Tool arguments must be a JSON object."}}
    if result is None:
        if not isinstance(args, dict):
            result = {"aimip": "1", "ok": False,
                      "error": {"code": "invalid_arguments",
                                "message": "Tool arguments must be a JSON object."}}
        else:
            try:
                result = cfg.wrapped[name](**args)
            except TypeError as exc:
                result = {"aimip": "1", "ok": False,
                          "error": {"code": "invalid_arguments", "message": str(exc)}}
            except AimipError as exc:
                result = {"aimip": "1", "ok": False, "error": exc.to_dict()}
            except Exception as exc:  # keep the loop alive; the model sees the error
                result = {"aimip": "1", "ok": False,
                          "error": {"code": "tool_error",
                                    "message": f"{type(exc).__name__}: {exc}"}}
    content = json.dumps(result)
    ok = bool(result.get("ok")) if isinstance(result, dict) else False
    record_audit_event(
        cfg.state_dir,
        {
            "event": "agent_tool_call",
            "session_id": session_id,
            "tool": name,
            "arguments": str(raw_args)[:1000],
            "ok": ok,
        },
    )
    return content


def run_chat(cfg: AgentConfig, body: Any, session_id: str | None = None) -> dict[str, Any]:
    """Run one conversation turn: model call -> tool calls -> ... -> final answer."""
    messages = _validated_messages(cfg, body)
    session = session_id or uuid.uuid4().hex[:12]
    started = time.time()
    transcript: list[dict[str, Any]] = []
    steps = 0
    for step_no in range(1, cfg.max_steps + 1):
        if time.time() - started > cfg.timeout:
            record_audit_event(
                cfg.state_dir,
                {"event": "agent_chat", "session_id": session, "status": "timeout",
                 "steps": steps, "tools": [t["name"] for t in transcript]},
            )
            return {"answer": "", "status": "timeout", "steps": steps, "session_id": session,
                    "tool_calls": transcript}
        reply = _chat_completion(cfg, messages)
        choice = (reply.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            answer = msg.get("content") or ""
            record_audit_event(
                cfg.state_dir,
                {"event": "agent_chat", "session_id": session, "status": "ok", "steps": steps,
                 "tools": [t["name"] for t in transcript], "answer_chars": len(answer)},
            )
            return {"answer": answer, "status": "ok", "steps": steps, "session_id": session,
                    "tool_calls": transcript}
        steps = step_no
        messages.append(
            {"role": "assistant", "content": msg.get("content") or "", "tool_calls": tool_calls}
        )
        for tc in tool_calls:
            fn = tc.get("function") or {}
            name = str(fn.get("name") or "")
            raw_args = fn.get("arguments")
            content = _execute_tool(cfg, session, name, raw_args)
            transcript.append({"name": name, "arguments": raw_args, "content": content})
            messages.append(
                {"role": "tool", "tool_call_id": tc.get("id") or "call_0", "content": content}
            )
    record_audit_event(
        cfg.state_dir,
        {"event": "agent_chat", "session_id": session, "status": "step_limit", "steps": steps,
         "tools": [t["name"] for t in transcript]},
    )
    return {"answer": "", "status": "step_limit", "steps": steps, "session_id": session,
            "tool_calls": transcript}


class AgentHandler(BaseHTTPRequestHandler):
    """`/v1/health` and `/v1/chat` routes for the agent server."""

    server_version = f"aimip-agent/{__version__}"

    @property
    def cfg(self) -> AgentConfig:
        return self.server.agent_cfg  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(f"[agent-serve] {self.address_string()} {fmt % args}\n")

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        allowed = {
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            f"[::1]:{port}",
            f"{self.cfg.host.lower()}:{port}",
        }
        return host in allowed

    def _auth_ok(self) -> bool:
        token = self.cfg.token
        if not token:
            return False
        header = self.headers.get("Authorization") or ""
        if header.lower().startswith("bearer "):
            supplied = header[7:].strip()
        else:
            supplied = (self.headers.get("X-AIMIP-Token") or "").strip()
        return hmac.compare_digest(supplied.encode("utf-8"), token.encode("utf-8"))

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass

    def _error(self, status: int, code: str, message: str) -> None:
        self._send_json(status, {"aimip": "1", "ok": False,
                                 "error": {"code": code, "message": message}})

    def _guard(self) -> bool:
        if not self._host_ok():
            self._error(HTTPStatus.FORBIDDEN, "forbidden_host", "Host header is not allowed.")
            return False
        if not self._auth_ok():
            self._error(HTTPStatus.UNAUTHORIZED, "unauthorized", "Missing or wrong bearer token.")
            return False
        return True

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path not in ("/v1/health", "/health"):
            self._error(HTTPStatus.NOT_FOUND, "not_found", "Unknown route.")
            return
        if not self._guard():
            return
        cfg = self.cfg
        self._send_json(
            HTTPStatus.OK,
            {"aimip": "1", "ok": True,
             "result": {"status": "ok", "model": cfg.model, "endpoint": cfg.model_endpoint,
                        "tools": len(cfg.wrapped)}},
        )

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path != "/v1/chat":
            self._error(HTTPStatus.NOT_FOUND, "not_found", "Unknown route.")
            return
        if not self._guard():
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._error(HTTPStatus.BAD_REQUEST, "bad_request", "Invalid Content-Length.")
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "bad_request",
                        f"Body must be 1..{MAX_BODY_BYTES} bytes.")
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._error(HTTPStatus.BAD_REQUEST, "bad_request", f"Invalid JSON body: {exc}")
            return
        sem = self.server.chat_sem  # type: ignore[attr-defined]
        if not sem.acquire(blocking=False):
            self._error(HTTPStatus.TOO_MANY_REQUESTS, "busy", "Too many concurrent chats.")
            return
        try:
            session = None
            if isinstance(body, dict) and isinstance(body.get("session_id"), str):
                session = body["session_id"][:64]
            result = run_chat(self.cfg, body, session_id=session)
        except ValidationError as exc:
            self._error(HTTPStatus.BAD_REQUEST, "validation_error", str(exc))
            return
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            self._error(HTTPStatus.BAD_GATEWAY, "model_error", f"Model request failed: {exc}")
            return
        except AimipError as exc:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, exc.code, str(exc))
            return
        finally:
            sem.release()
        self._send_json(HTTPStatus.OK, {"aimip": "1", "ok": True, "result": result})


def make_server(cfg: AgentConfig) -> ThreadingHTTPServer:
    """Build the HTTP server (binds `cfg.host`:`cfg.port`, port 0 = any free port)."""
    if not cfg.token:
        cfg.token = secrets.token_urlsafe(32)
    _build_tools(cfg)
    server = ThreadingHTTPServer((cfg.host, cfg.port), AgentHandler)
    server.daemon_threads = True
    server.agent_cfg = cfg  # type: ignore[attr-defined]
    server.chat_sem = threading.BoundedSemaphore(MAX_CONCURRENT_CHATS)  # type: ignore[attr-defined]
    return server


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aimip agent-serve",
        description="Serve an HTTP chat API where an OpenAI-compatible model drives the aimip tools.",
    )
    parser.add_argument("--model-endpoint", required=True,
                        help="OpenAI-compatible base URL, e.g. http://127.0.0.1:45125/v1.")
    parser.add_argument("--model", required=True,
                        help="Model name to request, e.g. Qwen/Qwen4-35B-A3B.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8080, help="Bind port (default 8080).")
    parser.add_argument("--token", default=None, help="Bearer token (generated if omitted).")
    parser.add_argument("--allow-remote", action="store_true",
                        help="Allow a non-loopback bind address.")
    parser.add_argument("--state-dir", default=None, help="Override $AIMIP_STATE directory.")
    parser.add_argument("--system-prompt", default=DEFAULT_SYSTEM_PROMPT)
    parser.add_argument("--max-steps", type=int, default=8,
                        help="Maximum model turns (tool rounds) per chat request (default 8).")
    parser.add_argument("--max-tokens", type=int, default=1024)
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--timeout", type=float, default=300.0,
                        help="Per chat request wall-clock limit in seconds (default 300).")
    parser.add_argument("--api-key-env", default=None,
                        help="Env var with a bearer key for the model endpoint "
                             "(default AIMIP_AGENT_MODEL_KEY; empty = no auth header).")
    args = parser.parse_args(argv)
    if not _is_loopback(args.host) and not args.allow_remote:
        print("refusing a non-loopback --host without --allow-remote", file=sys.stderr)
        return 2
    if args.max_steps < 1 or args.max_tokens < 1 or args.timeout <= 0:
        print("--max-steps, --max-tokens and --timeout must be positive", file=sys.stderr)
        return 2
    cfg = AgentConfig(
        model_endpoint=args.model_endpoint,
        model=args.model,
        token=args.token or secrets.token_urlsafe(32),
        host=args.host,
        port=args.port,
        state_dir=args.state_dir,
        system_prompt=args.system_prompt,
        max_steps=args.max_steps,
        max_tokens=args.max_tokens,
        temperature=args.temperature,
        timeout=args.timeout,
        api_key_env=args.api_key_env,
        allow_remote=args.allow_remote,
    )
    try:
        server = make_server(cfg)
    except ImportError:
        print(MCP_INSTALL_HINT, file=sys.stderr)
        return 2
    port = server.server_address[1]
    print(f"AGENT_URL=http://{args.host}:{port}", file=sys.stderr)
    print(f"AGENT_TOKEN={cfg.token}", file=sys.stderr)
    print(f"AGENT_MODEL={cfg.model} endpoint={cfg.model_endpoint} tools={len(cfg.wrapped)}",
          file=sys.stderr)
    print('POST /v1/chat with "Authorization: Bearer $AGENT_TOKEN" and {"prompt": "..."}',
          file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
