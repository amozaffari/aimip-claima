"""Contract test for `aimip mcp` with the real MCP SDK.

`tests/test_phase2_mcp.py` drives the tools behind a fake `mcp` package. This test runs the
real `python -m aimip mcp` server in a subprocess and speaks MCP to it over stdio through
`aimip.mcp_check`: the ten tools must be listed and a read-only `tools/call models` must
return the `{"aimip": "1", "ok": true, ...}` envelope. It is skipped where the optional `mcp`
package is not installed (plain development venvs) and runs in CI and in the container image,
where `container/requirements-agent.txt` pins `mcp==1.29.0`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from aimip.mcp_check import EXPECTED_TOOLS


def test_mcp_contract_with_the_real_sdk(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    repo = Path(__file__).resolve().parents[1]
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    state.chmod(0o700)
    env = dict(os.environ)
    env["AIMIP_DATA"] = str(tmp_path / "data")
    env["AIMIP_STATE"] = str(state)
    src = str(repo / "src")
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "aimip.mcp_check"],
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
        cwd=str(repo),
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "MCP_CHECK=OK" in proc.stdout
    assert "tools=10" in proc.stdout
    assert len(EXPECTED_TOOLS) == 10
