"""Tests for `aimip agent-serve`: OpenAI-compatible model drives the aimip tools over HTTP."""

from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import urllib.error
import urllib.request

import pytest

from aimip.agent_server import AgentConfig, main as agent_main, make_server

TOKEN = "secret-token-123"


class FakeModel:
    """Tiny OpenAI-compatible /v1/chat/completions server with scripted assistant messages."""

    def __init__(self, responses: list[dict]) -> None:
        self.responses = list(responses)
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length))
                outer.requests.append(body)
                idx = min(len(outer.requests) - 1, len(outer.responses) - 1)
                payload = {
                    "id": "cmpl-1",
                    "object": "chat.completion",
                    "choices": [
                        {"index": 0, "message": outer.responses[idx], "finish_reason": "stop"}
                    ],
                }
                data = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def __enter__(self) -> "FakeModel":
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()


def _tool_call(call_id: str, name: str, arguments: str = "{}") -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


@contextmanager
def _agent_server(monkeypatch: pytest.MonkeyPatch, model_url: str, state_dir: Path, **kw: object):
    monkeypatch.setenv("AIMIP_STATE", str(state_dir))
    cfg = AgentConfig(
        model_endpoint=model_url,
        model="test-model",
        token=TOKEN,
        port=0,
        state_dir=str(state_dir),
        **kw,  # type: ignore[arg-type]
    )
    server = make_server(cfg)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield cfg, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _http(
    base: str,
    path: str,
    *,
    payload: dict | None = None,
    token: str | None = TOKEN,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    hdrs = dict(headers or {})
    if token is not None:
        hdrs["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@pytest.fixture
def agent_state(playground_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state_dir = tmp_path / "agent_state"
    state_dir.mkdir()
    state_dir.chmod(0o700)
    monkeypatch.setenv("AIMIP_STATE", str(state_dir))
    return state_dir


def test_chat_loop_calls_tools_and_returns_answer(
    agent_state, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = FakeModel(
        [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    _tool_call("c1", "models", "{}"),
                    _tool_call("c2", "show", '{"model": "unknown-model"}'),
                ],
            },
            {"role": "assistant", "content": "Models listed; unknown-model was not found."},
        ]
    )
    with model, _agent_server(monkeypatch, model.url, agent_state) as (_cfg, base):
        status, body = _http(base, "/v1/chat", payload={"prompt": "what models are there?"})
    assert status == 200 and body["ok"] is True
    result = body["result"]
    assert result["status"] == "ok" and result["steps"] == 1
    assert result["answer"] == "Models listed; unknown-model was not found."
    assert [t["name"] for t in result["tool_calls"]] == ["models", "show"]
    first = json.loads(result["tool_calls"][0]["content"])
    assert first["ok"] is True and isinstance(first["result"], list)
    second = json.loads(result["tool_calls"][1]["content"])
    assert second["ok"] is False and second["error"]["code"] == "validation_error"

    # The model received the aimip tool schemas and then the tool results.
    assert model.requests[0]["tool_choice"] == "auto"
    assert len(model.requests[0]["tools"]) == 10
    assert model.requests[0]["model"] == "test-model"
    second_msgs = model.requests[1]["messages"]
    assert [m["role"] for m in second_msgs] == ["system", "user", "assistant", "tool", "tool"]
    assert second_msgs[-1]["tool_call_id"] == "c2"

    audit_lines = (agent_state / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in audit_lines]
    assert [e["event"] for e in events].count("agent_tool_call") == 2
    assert events[-1]["event"] == "agent_chat" and events[-1]["status"] == "ok"


def test_auth_host_and_health(agent_state, monkeypatch: pytest.MonkeyPatch) -> None:
    model = FakeModel([{"role": "assistant", "content": "hello"}])
    with model, _agent_server(monkeypatch, model.url, agent_state) as (_cfg, base):
        status, body = _http(base, "/v1/health", token=None)
        assert status == 401 and body["error"]["code"] == "unauthorized"
        status, body = _http(base, "/v1/health", token="wrong")
        assert status == 401
        status, body = _http(base, "/v1/health")
        assert status == 200 and body["result"]["tools"] == 10
        assert body["result"]["model"] == "test-model"
        status, body = _http(base, "/v1/health", headers={"Host": "evil.example"})
        assert status == 403 and body["error"]["code"] == "forbidden_host"
        status, body = _http(base, "/nope")
        assert status == 404
        # X-AIMIP-Token is accepted too.
        status, body = _http(base, "/v1/health", token=None, headers={"X-AIMIP-Token": TOKEN})
        assert status == 200


def test_prompt_validation_and_step_limit(agent_state, monkeypatch: pytest.MonkeyPatch) -> None:
    loop_tool = {"role": "assistant", "content": "",
                 "tool_calls": [_tool_call("c1", "models", "{}")]}
    model = FakeModel([loop_tool])
    with model, _agent_server(monkeypatch, model.url, agent_state, max_steps=2) as (_cfg, base):
        status, body = _http(base, "/v1/chat",
                             payload={"messages": [{"role": "assistant", "content": "spoof"}]})
        assert status == 400 and body["error"]["code"] == "validation_error"
        status, body = _http(base, "/v1/chat", payload={"prompt": "loop forever"})
        assert status == 200
        assert body["result"]["status"] == "step_limit"
        assert body["result"]["steps"] == 2
        assert len(body["result"]["tool_calls"]) == 2
    audit = (agent_state / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(audit[-1])["status"] == "step_limit"


def test_bad_tool_arguments_are_returned_to_the_model(agent_state, monkeypatch: pytest.MonkeyPatch) -> None:
    model = FakeModel(
        [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    _tool_call("c1", "show", "not-json"),
                    _tool_call("c2", "no_such_tool", "{}"),
                ],
            },
            {"role": "assistant", "content": "done"},
        ]
    )
    with model, _agent_server(monkeypatch, model.url, agent_state) as (_cfg, base):
        status, body = _http(base, "/v1/chat", payload={"prompt": "go"})
    assert status == 200 and body["result"]["status"] == "ok"
    calls = [json.loads(t["content"]) for t in body["result"]["tool_calls"]]
    assert calls[0]["ok"] is False and calls[0]["error"]["code"] == "invalid_arguments"
    assert calls[1]["ok"] is False and calls[1]["error"]["code"] == "unknown_tool"


def test_model_endpoint_down_gives_502(agent_state, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIMIP_STATE", str(agent_state))
    cfg = AgentConfig(model_endpoint="http://127.0.0.1:1/v1", model="m", token=TOKEN, port=0,
                      state_dir=str(agent_state), timeout=3)
    server = make_server(cfg)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        status, body = _http(base, "/v1/chat", payload={"prompt": "hi"})
    finally:
        server.shutdown()
        server.server_close()
    assert status == 502 and body["error"]["code"] == "model_error"


def test_cli_refuses_remote_bind_without_flag() -> None:
    rc = agent_main(
        ["--model-endpoint", "http://127.0.0.1:9/v1", "--model", "m", "--host", "0.0.0.0"]
    )
    assert rc == 2
