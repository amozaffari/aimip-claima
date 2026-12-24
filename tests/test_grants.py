"""Tests for recorded, time-limited grants that let `aimip mcp` submit matching runs without tty approval.

Covers: CLI start/status/end, 0600 storage, matching by model/members/walltime, run budget,
expiry, grant end, tampered permissions, audit log, and that a plan without a matching grant
still needs `aimip approve` as before.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import stat
import time

import pytest

from aimip.cli import main
from aimip.errors import ApprovalError
from aimip.mcp_server import McpToolset
from aimip.services import end_grant, list_grants, start_grant
from conftest import parse_cli_json


@pytest.fixture
def grant_env(playground_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    fbin = tmp_path / "grant_slurm_bin"
    fbin.mkdir()
    for name, body in (
        ("sbatch", "#!/bin/bash\necho 909090\n"),
        ("squeue", "#!/bin/bash\nexit 0\n"),
        ("sacct", "#!/bin/bash\necho '909090|RUNNING|00:00:30|0:0'\n"),
        ("scancel", "#!/bin/bash\nexit 0\n"),
    ):
        path = fbin / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
    state_dir = tmp_path / "aimip_state"
    state_dir.mkdir()
    state_dir.chmod(0o700)
    monkeypatch.setenv("PATH", f"{fbin}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("AIMIP_STATE", str(state_dir))
    return {"state_dir": state_dir}


def _until(days: int = 30) -> str:
    return (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")


def _start_cli(capsys: pytest.CaptureFixture[str], *extra: str) -> dict:
    args = [
        "grant",
        "start",
        "--models",
        "ace2-era5",
        "--max-runs",
        "2",
        "--max-members",
        "1",
        "--max-walltime",
        "01:00:00",
        "--until",
        _until(),
        "--json",
        *extra,
    ]
    assert main(args) == 0
    return parse_cli_json(capsys.readouterr().out)


def _proposal(ts: McpToolset, name: str, *, model: str = "ace2-era5", **kwargs) -> str:
    opts = {"steps": 4, "name": name}
    opts.update(kwargs)
    return ts.propose_run(model, "1979-01-01T00:00:00", **opts)["digest"]


def test_grant_cli_start_status_end(grant_env, capsys: pytest.CaptureFixture[str]) -> None:
    doc = _start_cli(capsys, "--reason", "demo budget")
    assert doc["active"] is True and doc["runs_used"] == 0 and doc["runs_remaining"] == 2
    assert doc["models"] == ["ace2-era5"] and doc["max_members"] == 1
    assert doc["max_walltime"] == "01:00:00" and doc["max_walltime_seconds"] == 3600
    assert doc["reason"] == "demo budget"
    grant_file = grant_env["state_dir"] / "grants" / f"{doc['grant_id']}.json"
    assert stat.S_IMODE(grant_file.stat().st_mode) == 0o600

    assert main(["grant", "status", "--json"]) == 0
    listed = parse_cli_json(capsys.readouterr().out)["grants"]
    assert [g["grant_id"] for g in listed] == [doc["grant_id"]]

    assert main(["grant", "end", doc["grant_id"][:6], "--json"]) == 0
    ended = parse_cli_json(capsys.readouterr().out)["grants"]
    assert ended[0]["ended"] is True and ended[0]["active"] is False

    # Ending an already ended grant is refused, not a silent success.
    assert main(["grant", "end", doc["grant_id"]]) != 0


def test_grant_lets_mcp_submit_without_tty_approval(
    grant_env, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = _start_cli(capsys)
    ts = McpToolset()
    digest = _proposal(ts, "grant-job")
    attempt = ts.submit_approved(digest)
    assert attempt["attempt_id"] == "909090"

    grants = list_grants()
    assert grants[0]["runs_used"] == 1 and grants[0]["runs_remaining"] == 1
    audit = grant_env["state_dir"] / "audit.jsonl"
    assert stat.S_IMODE(audit.stat().st_mode) == 0o600
    events = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    kinds = [e["event"] for e in events]
    assert "grant_started" in kinds and "grant_used" in kinds
    used = next(e for e in events if e["event"] == "grant_used")
    assert used["grant_id"] == doc["grant_id"] and used["digest"] == digest
    assert used["model"] == "ace2-era5" and used["runs_used"] == 1


def test_grant_budget_is_enforced(grant_env, capsys: pytest.CaptureFixture[str]) -> None:
    _start_cli(capsys, "--max-runs", "1")
    ts = McpToolset()
    first = _proposal(ts, "grant-job-1")
    assert ts.submit_approved(first)["attempt_id"] == "909090"

    second = _proposal(ts, "grant-job-2")
    with pytest.raises(ApprovalError, match="No human approval found"):
        ts.submit_approved(second)
    assert list_grants()[0]["runs_used"] == 1


def test_grant_only_matches_listed_models(grant_env) -> None:
    start_grant(models="ace2s-shield-plus", max_runs=1, max_members=1, max_walltime="01:00:00", until=_until())
    ts = McpToolset()
    digest = ts.propose_run("ace2-era5", "1979-01-01T00:00:00", steps=4, name="wrong-model")["digest"]
    with pytest.raises(ApprovalError, match="No human approval found"):
        ts.submit_approved(digest)


def test_grant_member_limit(grant_env) -> None:
    start_grant(models="ace2s-shield-plus", max_runs=5, max_members=1, max_walltime="24:00:00", until=_until())
    ts = McpToolset()
    too_big = _proposal(ts, "two-members", model="ace2s-shield-plus", members=2)
    with pytest.raises(ApprovalError, match="No human approval found"):
        ts.submit_approved(too_big)
    assert list_grants()[0]["runs_used"] == 0

    # Raising the member limit lets the same plan through.
    start_grant(models="ace2s-shield-plus", max_runs=1, max_members=2, max_walltime="24:00:00", until=_until())
    assert ts.submit_approved(too_big)["attempt_id"] == "909090"


def test_grant_walltime_limit(grant_env) -> None:
    start_grant(models="ace2-era5", max_runs=5, max_members=1, max_walltime="00:00:01", until=_until())
    ts = McpToolset()
    digest = _proposal(ts, "too-long")
    with pytest.raises(ApprovalError, match="No human approval found"):
        ts.submit_approved(digest)
    # A generous grant then lets the same plan through.
    start_grant(models="ace2-era5", max_runs=1, max_members=1, max_walltime="24:00:00", until=_until())
    assert ts.submit_approved(digest)["attempt_id"] == "909090"


def test_expired_and_ended_grants_do_not_match(grant_env) -> None:
    now = time.time()
    ts = McpToolset()
    start_grant(
        models="ace2-era5",
        max_runs=1,
        max_members=1,
        max_walltime="01:00:00",
        until=datetime.fromtimestamp(now + 60).isoformat(),
        now_fn=lambda: now,
    )
    late = McpToolset(now_fn=lambda: now + 3600)
    digest = late.propose_run("ace2-era5", "1979-01-01T00:00:00", steps=4, name="late-job")["digest"]
    with pytest.raises(ApprovalError, match="No human approval found"):
        late.submit_approved(digest)

    # A fresh grant that is ended before use no longer matches either.
    end_grant("all")
    doc = start_grant(models="ace2-era5", max_runs=1, max_members=1, max_walltime="01:00:00", until=_until())
    end_grant(doc["grant_id"])
    fresh = _proposal(ts, "after-end")
    with pytest.raises(ApprovalError, match="No human approval found"):
        ts.submit_approved(fresh)


def test_insecure_grant_file_is_refused(grant_env, capsys: pytest.CaptureFixture[str]) -> None:
    doc = _start_cli(capsys)
    grant_file = grant_env["state_dir"] / "grants" / f"{doc['grant_id']}.json"
    grant_file.chmod(0o644)
    ts = McpToolset()
    digest = _proposal(ts, "tampered")
    with pytest.raises(ApprovalError, match="insecure mode"):
        ts.submit_approved(digest)
