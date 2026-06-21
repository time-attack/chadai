"""Global agent run-state — a single, CROSS-PROCESS source of truth.

run.sh starts the API (uvicorn), the dashboard, and the self-play bot
(`python -m chadai.selfplay`) as SEPARATE processes. They all drive the same
Chrome tab over CDP. In-memory state can't coordinate across processes, so the
web view (API process) couldn't tell the bot process was already running — it
showed "Start" while the bot was hammering the browser, and clicking it launched
a second agent on the same tab.

This stores ownership in a small JSON file next to the DB, tagged with the
owning process's PID and a heartbeat. Acquisition is exclusive across processes:
while any *live* process owns the driver, no other process (or agent type) can
acquire it. A crashed/killed owner is detected as stale (dead PID or an old
heartbeat) and the lock frees automatically.
"""

from __future__ import annotations

import json
import os
import signal
import time
from pathlib import Path

# Human-readable labels for the possible owners.
SWIPE = "swipe"
REPLY = "reply"

# Shared state file (project root, alongside chadai.db).
_STATE_PATH = Path(__file__).resolve().parents[1] / ".agent_state.json"
# An owner is stale if its process is gone, or its heartbeat is older than this
# (covers a hard-killed process whose PID got reused).
_STALE_SECONDS = 120.0


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists but owned by another user
    except OSError:
        return False
    return True


def _read() -> dict:
    try:
        return json.loads(_STATE_PATH.read_text())
    except (FileNotFoundError, ValueError, OSError):
        return {}


def _is_stale(data: dict) -> bool:
    if not data or not data.get("owner"):
        return True
    if not _pid_alive(int(data.get("pid") or 0)):
        return True
    return (time.time() - float(data.get("heartbeat") or 0)) > _STALE_SECONDS


def _write(owner: str, pid: int) -> None:
    tmp = _STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps({"owner": owner, "pid": pid, "heartbeat": time.time()}))
    os.replace(tmp, _STATE_PATH)  # atomic, avoids torn reads


class AgentState:
    @property
    def owner(self) -> str | None:
        data = _read()
        return None if _is_stale(data) else data.get("owner")

    @property
    def busy(self) -> bool:
        return self.owner is not None

    def try_acquire(self, who: str) -> bool:
        """Claim the global driver for `who`. Succeeds only if it's free/stale,
        or already held by THIS process for the SAME agent (re-entrant). Any live
        owner in another process — or a different agent here — blocks it."""
        data = _read()
        if not _is_stale(data):
            if data.get("owner") != who or int(data.get("pid") or 0) != os.getpid():
                return False
        _write(who, os.getpid())
        return True

    def heartbeat(self, who: str) -> None:
        """Refresh the heartbeat while running (call each loop iteration)."""
        data = _read()
        if data.get("owner") == who and int(data.get("pid") or 0) == os.getpid():
            _write(who, os.getpid())

    def release(self, who: str) -> None:
        """Release if THIS process owns it as `who` (never clobbers another process)."""
        data = _read()
        if data.get("owner") == who and int(data.get("pid") or 0) == os.getpid():
            try:
                _STATE_PATH.unlink()
            except FileNotFoundError:
                pass

    def to_dict(self) -> dict:
        o = self.owner
        return {"active_agent": o, "busy": o is not None}


agent_state = AgentState()


def clear() -> None:
    """Force-clear the state file (used after killing an external owner)."""
    try:
        _STATE_PATH.unlink()
    except FileNotFoundError:
        pass


def stop_owner(who: str | None = None) -> dict:
    """Stop whoever currently owns the driver — even in another process.

    If a *different* live process owns it (e.g. the run.sh self-play bot), send it
    SIGTERM so it shuts down. Returns details incl. the PID and whether it's THIS
    process (in which case the caller should stop its own in-memory loop instead).
    Pass `who` to only act when that specific agent owns it.
    """
    data = _read()
    owner = data.get("owner")
    pid = int(data.get("pid") or 0)
    info = {"owner": owner, "pid": pid, "was_me": False, "signaled": False}

    if not owner or _is_stale(data):
        clear()
        return info
    if who is not None and owner != who:
        return info  # a different agent owns it; leave it alone
    if pid == os.getpid():
        info["was_me"] = True  # caller stops its own loop + releases
        return info
    try:
        os.kill(pid, signal.SIGTERM)
        info["signaled"] = True
    except OSError:
        pass
    return info


def force_kill(pid: int) -> None:
    """SIGKILL escalation if a SIGTERM'd owner refused to die."""
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
