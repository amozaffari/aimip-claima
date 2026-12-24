"""Recorded, time-limited grants that let an MCP client submit matching runs without the tty prompt.

A grant is created by a person in their terminal, for example:

    aimip grant start --models ace2-era5,ace2s-shield-plus --max-runs 2 --max-members 1 \
        --max-walltime 02:00:00 --until 2026-12-31 [--allow-download] [--reason "..."]
    aimip grant status [--json]
    aimip grant end <grant-id|prefix|all>

The grant is stored as `$AIMIP_STATE/grants/<grant_id>.json` (`0600`) and lives until `--until`,
until its run budget is used, or until it is ended. `McpToolset.submit_approved` may then mint
a single-use `Authorization` for a plan that fits the grant (model listed in `models`, ensemble
`members` and estimated walltime within the limits, a run left in the budget). Every use is
counted in the grant file and appended to `$AIMIP_STATE/audit.jsonl` (`0600`). Without a grant
nothing changes: `aimip approve <digest prefix>` on `/dev/tty` is still the approval. `cancel`
still requires the tty approval; grants cover submissions only.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time
from typing import Any, Iterator, Sequence

from ..errors import ApprovalError, ValidationError
from .approval import (
    _open_readonly_verified_private_subdir,
    _open_verified_private_subdir,
    _read_and_verify_regular_0600,
    _write_private_json_in_dir,
    current_user,
    resolve_state_dir,
)

AUDIT_FILE = "audit.jsonl"
_HMS_RE = re.compile(r"\A(\d+):([0-5]\d):([0-5]\d)\Z")
_GRANT_ID_RE = re.compile(r"\A[0-9a-f]{12}\Z")


def hms_to_seconds(text: str) -> int:
    """Parse `HH:MM:SS` into seconds (hours may exceed 24)."""
    match = _HMS_RE.match(str(text).strip())
    if not match:
        raise ValidationError(f"Expected HH:MM:SS, got {text!r}.", field="max_walltime")
    hours, minutes, seconds = (int(g) for g in match.groups())
    total = hours * 3600 + minutes * 60 + seconds
    if total <= 0:
        raise ValidationError("Walltime must be greater than zero.", field="max_walltime")
    return total


def seconds_to_hms(total: int) -> str:
    """Format seconds as `HH:MM:SS`."""
    total = int(total)
    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"


def parse_until(text: str, *, now_fn: Any = time.time) -> float:
    """Parse `YYYY-MM-DD` (end of day, local time) or an ISO datetime into an epoch timestamp."""
    raw = str(text).strip()
    try:
        if re.match(r"\A\d{4}-\d{2}-\d{2}\Z", raw):
            dt = datetime.strptime(raw, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        else:
            dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValidationError(
            f"Expected YYYY-MM-DD or an ISO datetime for --until, got {text!r}.", field="until"
        ) from exc
    ts = float(dt.timestamp())
    if ts <= float(now_fn()):
        raise ValidationError(f"--until {raw!r} must be in the future.", field="until")
    return ts


def _audit(state_dir: str | None, event: dict[str, Any], *, now_fn: Any = time.time) -> None:
    """Append one JSON line to `$AIMIP_STATE/audit.jsonl` (`0600`, owned by the user)."""
    base = resolve_state_dir(state_dir)
    path = Path(base) / AUDIT_FILE
    if path.is_symlink():
        raise ApprovalError(f"Refusing symlinked audit log: {path}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise ApprovalError(f"Audit log {path} is not a regular file owned by the current user")
        if stat.S_IMODE(info.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        payload = {"ts": float(now_fn()), **event}
        os.write(fd, (json.dumps(payload, sort_keys=True) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


@contextmanager
def _grants_lock(dfd: int) -> Iterator[None]:
    """Exclusive lock around read-modify-write of the grant files in a grants directory."""
    fd = os.open(
        ".lock",
        os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
        0o600,
        dir_fd=dfd,
    )
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise ApprovalError("Untrusted grants lock file")
        if stat.S_IMODE(info.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def record_audit_event(
    state_dir: str | None, event: dict[str, Any], *, now_fn: Any = time.time
) -> None:
    """Append one JSON line to `$AIMIP_STATE/audit.jsonl` (`0600`, owned by the user).

    Public entry point for other services (the agent server records tool calls and chats).
    """
    _audit(state_dir, event, now_fn=now_fn)


def _iter_docs(dfd: int) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for name in sorted(os.listdir(dfd)):
        if not name.endswith(".json"):
            continue
        grant_id = name[:-5]
        if not _GRANT_ID_RE.match(grant_id):
            continue
        doc = _read_and_verify_regular_0600(dfd, name)
        doc.setdefault("grant_id", grant_id)
        docs.append(doc)
    return docs


def _decorate(doc: dict[str, Any], *, now_ts: float) -> dict[str, Any]:
    out = dict(doc)
    until = float(doc.get("until") or 0)
    max_runs = int(doc.get("max_runs") or 0)
    used = int(doc.get("runs_used") or 0)
    expired = now_ts > until
    ended = doc.get("state") != "active"
    out.update(
        {
            "active": (not ended) and (not expired) and used < max_runs,
            "expired": expired,
            "ended": ended,
            "runs_remaining": max(0, max_runs - used),
        }
    )
    return out


def start_grant(
    *,
    models: str | Sequence[str],
    max_runs: int,
    max_members: int = 1,
    max_walltime: str,
    until: str,
    allow_download: bool = False,
    reason: str = "",
    state_dir: str | None = None,
    now_fn: Any = time.time,
) -> dict[str, Any]:
    """Record a new grant in `$AIMIP_STATE/grants/<grant_id>.json` and return it."""
    if isinstance(models, str):
        model_list = [m.strip() for m in models.split(",")]
    else:
        model_list = [str(m).strip() for m in models]
    model_list = [m for m in model_list if m]
    if not model_list:
        raise ValidationError("At least one model id is required.", field="models")
    if int(max_runs) < 1:
        raise ValidationError("--max-runs must be at least 1.", field="max_runs")
    if int(max_members) < 1:
        raise ValidationError("--max-members must be at least 1.", field="max_members")
    walltime_seconds = hms_to_seconds(max_walltime)
    until_ts = parse_until(until, now_fn=now_fn)
    now_ts = float(now_fn())

    base = resolve_state_dir(state_dir)
    _, dfd = _open_verified_private_subdir(base, "grants")
    try:
        with _grants_lock(dfd):
            doc: dict[str, Any] = {
                "grant_id": secrets.token_hex(6),
                "user": current_user(),
                "created_at": now_ts,
                "until": until_ts,
                "until_iso": datetime.fromtimestamp(until_ts).isoformat(timespec="seconds"),
                "models": model_list,
                "max_runs": int(max_runs),
                "max_members": int(max_members),
                "max_walltime": seconds_to_hms(walltime_seconds),
                "max_walltime_seconds": walltime_seconds,
                "allow_download": bool(allow_download),
                "reason": str(reason or ""),
                "runs_used": 0,
                "state": "active",
            }
            _write_private_json_in_dir(dfd, f"{doc['grant_id']}.json", doc)
            _audit(
                state_dir,
                {
                    "event": "grant_started",
                    "grant_id": doc["grant_id"],
                    "models": model_list,
                    "max_runs": int(max_runs),
                    "max_members": int(max_members),
                    "max_walltime": doc["max_walltime"],
                    "until": until_ts,
                    "allow_download": bool(allow_download),
                    "reason": str(reason or ""),
                },
                now_fn=now_fn,
            )
            return _decorate(doc, now_ts=now_ts)
    finally:
        os.close(dfd)


def list_grants(state_dir: str | None = None, *, now_fn: Any = time.time) -> list[dict[str, Any]]:
    """Return every grant in `$AIMIP_STATE/grants/` with computed status fields."""
    base = resolve_state_dir(state_dir)
    opened = _open_readonly_verified_private_subdir(base, "grants")
    if opened is None:
        return []
    _, dfd = opened
    try:
        now_ts = float(now_fn())
        docs = _iter_docs(dfd)
        docs.sort(key=lambda d: (float(d.get("created_at") or 0), str(d.get("grant_id"))))
        return [_decorate(doc, now_ts=now_ts) for doc in docs]
    finally:
        os.close(dfd)


def end_grant(
    grant_ref: str,
    *,
    state_dir: str | None = None,
    now_fn: Any = time.time,
) -> list[dict[str, Any]]:
    """End one grant (id or unique prefix) or `all`; returns the grants that were ended."""
    ref = str(grant_ref or "").strip().lower()
    if not ref:
        raise ValidationError("A grant id, an id prefix or 'all' is required.", field="grant")
    base = resolve_state_dir(state_dir)
    _, dfd = _open_verified_private_subdir(base, "grants")
    ended: list[dict[str, Any]] = []
    try:
        with _grants_lock(dfd):
            now_ts = float(now_fn())
            for doc in _iter_docs(dfd):
                if doc.get("state") != "active":
                    continue
                gid = str(doc.get("grant_id"))
                if ref != "all" and gid != ref and not gid.startswith(ref):
                    continue
                doc["state"] = "ended"
                doc["ended_at"] = now_ts
                _write_private_json_in_dir(dfd, f"{gid}.json", doc)
                _audit(
                    state_dir,
                    {"event": "grant_ended", "grant_id": gid},
                    now_fn=now_fn,
                )
                ended.append(_decorate(doc, now_ts=now_ts))
    finally:
        os.close(dfd)
    if not ended:
        raise ValidationError(f"No active grant matches {grant_ref!r}.", field="grant")
    return ended


def consume_grant_for_action(
    *,
    action: str,
    digest: str,
    model: str,
    members: int | None = None,
    walltime_seconds: int | None = None,
    run_name: str | None = None,
    state_dir: str | None = None,
    now_fn: Any = time.time,
) -> dict[str, Any] | None:
    """Spend one run from a live grant that covers this action and plan, or return None.

    `action == "prepare"` only needs an active grant that lists the model and has a run left
    (staging does not consume budget); `action == "submit"` also checks `members` and
    `walltime_seconds` against the grant limits and increments `runs_used`.
    """
    if action not in ("prepare", "submit"):
        raise ValueError(f"action must be 'prepare' or 'submit', got {action!r}")
    base = resolve_state_dir(state_dir)
    _, dfd = _open_verified_private_subdir(base, "grants")
    try:
        with _grants_lock(dfd):
            now_ts = float(now_fn())
            user = current_user()
            chosen: dict[str, Any] | None = None
            docs = sorted(
                _iter_docs(dfd),
                key=lambda d: (float(d.get("created_at") or 0), str(d.get("grant_id"))),
            )
            for doc in docs:
                if doc.get("state") != "active" or str(doc.get("user")) != user:
                    continue
                if now_ts > float(doc.get("until") or 0):
                    continue
                if model not in [str(m) for m in (doc.get("models") or [])]:
                    continue
                if int(doc.get("runs_used") or 0) >= int(doc.get("max_runs") or 0):
                    continue
                if action == "submit":
                    if members is None or walltime_seconds is None:
                        continue
                    if int(members) > int(doc.get("max_members") or 1):
                        continue
                    if int(walltime_seconds) > int(doc.get("max_walltime_seconds") or 0):
                        continue
                chosen = doc
                break
            if chosen is None:
                return None
            if action == "submit":
                chosen["runs_used"] = int(chosen.get("runs_used") or 0) + 1
                _write_private_json_in_dir(dfd, f"{chosen['grant_id']}.json", chosen)
            _audit(
                state_dir,
                {
                    "event": "grant_used",
                    "grant_id": chosen.get("grant_id"),
                    "tool": "submit_approved",
                    "action": action,
                    "digest": digest,
                    "model": model,
                    "members": members,
                    "walltime_seconds": walltime_seconds,
                    "run_name": run_name,
                    "runs_used": chosen.get("runs_used"),
                    "max_runs": chosen.get("max_runs"),
                },
                now_fn=now_fn,
            )
            return _decorate(chosen, now_ts=now_ts)
    finally:
        os.close(dfd)
