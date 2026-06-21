from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from chadai.config import settings
from chadai.memory.wins import MatchWin

logger = logging.getLogger(__name__)

TRACES_DIR = Path("hud_traces")
TRACES_FILE = TRACES_DIR / "live_traces.jsonl"
TASKS_FILE = TRACES_DIR / "tasks.jsonl"
WINS_HUD_FILE = TRACES_DIR / "hud_match_wins.jsonl"


def _ensure_dir() -> None:
    TRACES_DIR.mkdir(exist_ok=True)


def log_live_trace(
    *,
    profile_id: str,
    profile_name: str,
    bio: str,
    line: str,
    gen_settings: dict,
    reward: float,
    matched: bool,
    message_sent: bool,
    match_name: str = "",
    lesson: str = "",
) -> None:
    _ensure_dir()
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "scenario": "live-match-like-message",
        "profile_id": profile_id,
        "profile_name": profile_name,
        "match_name": match_name,
        "bio": bio[:2000],
        "prompt": f"Generate a First Impression for {profile_name}. Bio: {bio[:500]}",
        "action": line,
        "gen_settings": gen_settings,
        "reward": reward,
        "matched": matched,
        "message_sent": message_sent,
        "success": matched,
        "lesson": lesson,
    }
    with TRACES_FILE.open("a") as f:
        f.write(json.dumps(record) + "\n")

    task = {
        "name": f"line-{profile_id}-{datetime.now(timezone.utc).strftime('%H%M%S')}",
        "scenario": "live-match-like-message",
        "args": {
            "profile_name": profile_name,
            "bio": bio[:500],
            "line": line,
            "gen_settings": gen_settings,
        },
        "reward": reward,
    }
    with TASKS_FILE.open("a") as f:
        f.write(json.dumps(task) + "\n")

    if matched:
        with WINS_HUD_FILE.open("a") as f:
            f.write(json.dumps(record) + "\n")

    logger.info("HUD trace reward=%.2f matched=%s name=%s", reward, matched, match_name or profile_name)


def log_match_win(win: MatchWin) -> None:
    """High-signal positive trace for HUD RL training."""
    _ensure_dir()
    record = {
        "timestamp": win.timestamp,
        "type": "match_win",
        "scenario": "live-match-like-message",
        "match_name": win.match_name,
        "profile_id": win.profile_id,
        "profile_name": win.profile_name,
        "bio": win.bio,
        "action": win.pickup_line,
        "gen_settings": win.gen_settings,
        "reward": 1.0,
        "matched": True,
        "success": True,
        "lesson": win.lesson,
    }
    with WINS_HUD_FILE.open("a") as f:
        f.write(json.dumps(record) + "\n")
    with TRACES_FILE.open("a") as f:
        f.write(json.dumps(record) + "\n")
    logger.info("HUD match win logged: %s", win.match_name)


def get_training_stats() -> dict:
    _ensure_dir()
    traces, wins = [], 0
    if TRACES_FILE.exists():
        for line in TRACES_FILE.read_text().splitlines():
            if line.strip():
                t = json.loads(line)
                traces.append(t)
                if t.get("matched"):
                    wins += 1
    avg = sum(t.get("reward", 0) for t in traces) / len(traces) if traces else 0.0
    return {
        "traces": len(traces),
        "matches": wins,
        "avg_reward": avg,
        "hud_api_configured": bool(settings.hud_api_key),
    }


async def submit_for_hud_training() -> str:
    stats = get_training_stats()
    if stats["traces"] < 5:
        return f"Need more traces ({stats['traces']}/5 min). Keep bot running."
    return (
        f"Logged {stats['traces']} traces ({stats['matches']} matches). "
        "Run: hud deploy . && hud sync tasks chadai-taskset && hud rl run chadai-taskset -m <model-id>"
    )
