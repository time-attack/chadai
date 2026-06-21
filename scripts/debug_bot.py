#!/usr/bin/env python3
"""One-shot debug entry: open the Chrome (CDP) session + run the ChadAI bot loop.

Used by the VS Code "ChadAI: Debug Bot" launch config so a single F5:
  1. launches Chrome with remote debugging (your logged-in Match.com session), then
  2. immediately runs the self-improving attempt loop.

Breakpoints set anywhere in `chadai/` work, because the bot loop runs in *this*
process. Chrome is launched detached, so the browser session survives across runs.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))


def _load_login_shell_env() -> None:
    """VS Code's debugpy subprocess doesn't inherit zshrc. Pull env from a
    login shell so OPENAI_API_KEY etc. from .zshrc are visible to the bot."""
    shell = os.environ.get("SHELL", "/bin/zsh")
    for candidate in (f"{shell} -lc env", f"{shell} -c env", "bash -lc env"):
        try:
            import subprocess

            out = subprocess.run(
                candidate.split(), capture_output=True, text=True, timeout=5
            )
            if out.returncode == 0 and out.stdout:
                for line in out.stdout.splitlines():
                    if "=" in line and not line.startswith("_="):
                        k, _, v = line.partition("=")
                        os.environ.setdefault(k, v)
                print(f"[debug_bot] loaded login-shell env via: {candidate}")
                return
        except Exception as e:
            print(f"[debug_bot] could not load env via {candidate}: {e}")


_load_login_shell_env()


def _cdp_ready(port: int) -> bool:
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/json/version", headers={"Host": "localhost"}
        )
        urllib.request.urlopen(req, timeout=2).read()
        return True
    except Exception:
        return False


def ensure_chrome(port: int) -> None:
    if _cdp_ready(port):
        print(f"[debug_bot] Chrome already running on :{port}")
        return
    script = ROOT / "scripts" / "start_chrome_cdp.sh"
    print(f"[debug_bot] opening browser session: {script}")
    # Detached so the logged-in browser survives when the debug session ends.
    subprocess.Popen(
        ["bash", str(script)],
        cwd=str(ROOT),
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(60):
        if _cdp_ready(port):
            print(f"[debug_bot] Chrome ready on :{port}")
            return
        time.sleep(0.5)
    print(f"[debug_bot] WARNING: Chrome not reachable on :{port}; continuing anyway")


def _port_from_cdp_url(default: int = 9222) -> int:
    url = os.environ.get("CHADAI_CDP_URL", "")
    if not url:
        return default
    try:
        return int(url.rsplit(":", 1)[1].split("/")[0])
    except Exception:
        return default


def main() -> None:
    ensure_chrome(_port_from_cdp_url())

    from chadai.config import settings
    from chadai.selfplay import run

    attempts_env = os.environ.get("CHADAI_DEBUG_ATTEMPTS", "").strip()
    attempts = int(attempts_env) if attempts_env else None
    print(
        f"[debug_bot] starting bot loop | attempts={attempts or 'infinite'} "
        f"interval={settings.chadai_attempt_interval}s"
    )
    try:
        asyncio.run(run(attempts, settings.chadai_attempt_interval))
    except KeyboardInterrupt:
        print("[debug_bot] stopped — progress saved (chadai.db + gen_policy.json)")


if __name__ == "__main__":
    main()
