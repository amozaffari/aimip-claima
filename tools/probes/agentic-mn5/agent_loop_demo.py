"""End-to-end demo: an LLM served on MN5 (Qwen4) uses the aimip-claima MCP tools as its tools.

- The aimip tool server is the local `python -m aimip mcp` (same code the container runs as
  `docker run ... aimip-claima mcp`), driven through the real MCP SDK client.
- The model is the OpenAI-compatible vLLM endpoint reached through an SSH tunnel.
- Tool schemas are exactly what the MCP server advertises (`list_tools`).
"""

import asyncio
import json
import os
import sys
import urllib.request

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:45125/v1"
PYTHON = sys.argv[2] if len(sys.argv) > 2 else sys.executable
MODEL = "Qwen/Qwen4-35B-A3B"
REPO = str(__import__("pathlib").Path(__file__).resolve().parents[3])
ENV = {
    "PATH": os.environ.get("PATH", ""),
    "HOME": os.environ.get("HOME", ""),
    "AIMIP_DATA": os.environ.get("AIMIP_DATA", "/tmp/aimip_tool_demo/data"),
    "AIMIP_STATE": os.environ.get("AIMIP_STATE", "/tmp/aimip_tool_demo/state"),
    "AIMIP_SITE_CONFIG": os.environ.get("AIMIP_SITE_CONFIG", "/tmp/aimip_tool_demo/site.json"),
}


def chat(messages, tools):
    body = {
        "model": MODEL,
        "messages": messages,
        "tools": tools,
        "tool_choice": "auto",
        "temperature": 0.2,
        "max_tokens": 1024,
    }
    req = urllib.request.Request(
        BASE + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.load(resp)


async def main() -> None:
    params = StdioServerParameters(command=PYTHON, args=["-m", "aimip", "mcp"], env=ENV, cwd=REPO)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            mcp_tools = (await session.list_tools()).tools
            tools = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description or t.name,
                        "parameters": t.inputSchema or {"type": "object", "properties": {}},
                    },
                }
                for t in mcp_tools
            ]
            print(f"MCP server={init.serverInfo.name} tools_offered={len(tools)} "
                  f"({','.join(t['function']['name'] for t in tools)})", flush=True)
            messages = [
                {
                    "role": "system",
                    "content": "You are a climate experiment assistant. You have aimip tools; "
                               "use the provided tools to do what the user asks and do not "
                               "invent parameter values.",
                },
                {
                    "role": "user",
                    "content": "Plan a one-year run of ace2-era5 starting 1979-01-01, named demo.",
                },
            ]
            for step in range(2, 8):
                reply = chat(messages, tools)
                msg = reply["choices"][0]["message"]
                tool_calls = msg.get("tool_calls") or []
                if not tool_calls:
                    print("FINAL ANSWER:", (msg.get("content") or "")[:900], flush=True)
                    return
                messages.append(msg)
                for tc in tool_calls:
                    fn = tc.get("function", {})
                    name = fn.get("name")
                    raw = fn.get("arguments")
                    print(f"MODEL -> TOOL {name} {str(raw)[:240]}", flush=True)
                    try:
                        args = json.loads(raw) if isinstance(raw, str) else (raw or {})
                    except Exception as exc:  # invalid JSON arguments: tell the model
                        args = None
                        out = f"invalid JSON arguments: {exc}"
                    if args is not None:
                        res = await session.call_tool(name, args)
                        out = "\n".join(
                            c.text for c in res.content if getattr(c, "type", "") == "text"
                        )
                    print(f"TOOL -> MODEL {name}: {out[:500].replace(chr(10), ' ')}", flush=True)
                    messages.append(
                        {"role": "tool", "tool_call_id": tc.get("id", "call_0"), "content": out}
                    )
            print("STEP LIMIT", flush=True)


asyncio.run(main())
