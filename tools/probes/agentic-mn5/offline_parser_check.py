"""Try the vLLM tool parsers against a captured model answer (offline, no GPU).

Usage (inside the vLLM rootfs, e.g. on a login node):
    python3 offline_parser_check.py <turn1.json> <tokenizer_model_dir> [parser ...]
<turn1.json> is an OpenAI chat completion response saved by vllm_toolcall_probe.sbatch whose
message content contains Qwen's XML tool-call syntax. Prints, per parser name, the tool calls
that parser extracts from that content.
"""

import json
import sys

path = sys.argv[1]
tok_dir = sys.argv[2] if len(sys.argv) > 2 else None
candidates = sys.argv[3:] or ["qwen4", "qwen3_xml", "qwen3_coder", "hermes"]

data = json.load(open(path))
msg = data["choices"][0]["message"]
content = msg.get("content") or ""
print("content_len", len(content), flush=True)
print("content_head", content[:160].replace("\n", " "), flush=True)

from vllm.tool_parsers import ToolParserManager as M  # noqa: E402
from vllm.entrypoints.openai.chat_completion.protocol import ChatCompletionRequest  # noqa: E402

tools = [{
    "type": "function",
    "function": {
        "name": "aimip_plan",
        "description": "Plan an aimip run",
        "parameters": {"type": "object", "properties": {"model": {"type": "string"}}},
    },
}]
try:
    req = ChatCompletionRequest(model="m", messages=[{"role": "user", "content": "x"}], tools=tools)
except Exception as e:  # protocol differences between vLLM versions
    print("request_build_failed", type(e).__name__, str(e)[:300], flush=True)
    req = None

tokenizer = None
if tok_dir:
    try:
        from transformers import AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(tok_dir, trust_remote_code=True, local_files_only=True)
        print("tokenizer_loaded", type(tokenizer).__name__, flush=True)
    except Exception as e:
        print("tokenizer_load_failed", type(e).__name__, str(e)[:200], flush=True)


class DummyTokenizer:
    """Just enough for a non-streaming parse if the real tokenizer is unavailable."""

    all_special_tokens = []
    eos_token_id = 0

    def encode(self, *a, **k):
        raise RuntimeError("dummy tokenizer")

    def __getattr__(self, name):
        return None


if tokenizer is None:
    tokenizer = DummyTokenizer()


def describe(res):
    out = {"type": type(res).__name__}
    for attr in ("tools_called", "tool_calls"):
        if hasattr(res, attr):
            calls = getattr(res, attr) or []
            parsed = []
            for t in calls:
                fn = getattr(t, "function", None)
                parsed.append({
                    "name": getattr(fn, "name", None),
                    "arguments": getattr(fn, "arguments", None),
                })
            out[attr] = parsed
    for attr in ("content",):
        if hasattr(res, attr):
            out[attr] = (getattr(res, attr) or "")[:120]
    return out


for name in candidates:
    try:
        cls = M.get_tool_parser(name)
        parser = cls(tokenizer)
        if req is None:
            print(name, "skipped (no request object)", flush=True)
            continue
        res = parser.extract_tool_calls(content, req)
        print(name, "=>", json.dumps(describe(res), default=str), flush=True)
    except Exception as e:
        print(name, "ERR", type(e).__name__, str(e)[:300], flush=True)
