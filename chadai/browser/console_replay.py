"""Parse ChadAI console recordings for Match.com automation + RL."""

from __future__ import annotations

import json
from pathlib import Path

RECORDINGS_DIR = Path(__file__).resolve().parents[2] / "scripts" / "recordings"


def load_recording(name: str = "match_flow") -> dict | None:
    for path in [RECORDINGS_DIR / f"{name}.json", RECORDINGS_DIR / "match_flow.json"]:
        if path.exists() and path.stat().st_size > 0:
            return json.loads(path.read_text())
    return None


def latest_profile_snapshot(payload: dict) -> dict | None:
    for snap in reversed(payload.get("snapshots") or []):
        profile = snap.get("profile") or {}
        if profile.get("name"):
            return snap
    return None


def training_rows(payload: dict) -> list[dict]:
    """Build HUD-friendly rows linking profile bio → message input steps."""
    rows = []
    inputs = [s for s in payload.get("steps", []) if s.get("type") == "input"]
    snap = latest_profile_snapshot(payload) or {}
    profile = snap.get("profile") or {}
    for inp in inputs:
        rows.append(
            {
                "profile_name": profile.get("name", ""),
                "age": profile.get("age", ""),
                "bio": profile.get("bio", ""),
                "location": profile.get("location", ""),
                "message": inp.get("value", ""),
                "images": snap.get("images", [])[:5],
            }
        )
    return rows


def summary(payload: dict) -> dict:
    return {
        "name": payload.get("name"),
        "steps": len(payload.get("steps", [])),
        "snapshots": len(payload.get("snapshots", [])),
        "profile": (latest_profile_snapshot(payload) or {}).get("profile"),
        "training_rows": len(training_rows(payload)),
    }
