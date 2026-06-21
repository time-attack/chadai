from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

_subscribers: list[asyncio.Queue[dict[str, Any]]] = []


@dataclass
class ProfileContext:
    profile_id: str
    name: str
    bio: str
    age: str = ""
    app: str = "tinder"
    interests: list[str] = field(default_factory=list)
    vibe_tags: list[str] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    raw_text: str = ""
    photo_url: str = ""  # her real profile photo (from the app's CDN)

    def summary(self) -> str:
        parts = [self.name]
        if self.age:
            parts[0] += f", {self.age}"
        if self.bio:
            parts.append(self.bio)
        return " — ".join(parts)

    def to_dict(self) -> dict:
        return {
            "profile_id": self.profile_id,
            "name": self.name,
            "age": self.age,
            "bio": self.bio,
            "app": self.app,
            "interests": self.interests,
            "prompts": self.prompts,
            "photo_url": self.photo_url,
        }


@dataclass
class MatchOutcome:
    matched: bool = False
    message_sent: bool = False
    got_reply: bool = False
    like_completed: bool = False
    match_name: str = ""
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "matched": self.matched,
            "message_sent": self.message_sent,
            "got_reply": self.got_reply,
            "like_completed": self.like_completed,
            "match_name": self.match_name,
            "error": self.error,
        }


@dataclass
class PendingAttempt:
    """Last sent First Impression — linked when match modal appears."""
    profile_id: str = ""
    profile_name: str = ""
    age: str = ""
    bio: str = ""
    line: str = ""
    gen_settings: dict = field(default_factory=dict)
    settings_id: str = ""

    def to_dict(self) -> dict:
        return {
            "profile_id": self.profile_id,
            "profile_name": self.profile_name,
            "age": self.age,
            "bio": self.bio,
            "line": self.line,
            "gen_settings": self.gen_settings,
            "settings_id": self.settings_id,
        }


pending_attempt = PendingAttempt()


def subscribe() -> asyncio.Queue[dict[str, Any]]:
    q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
    _subscribers.append(q)
    return q


def unsubscribe(q: asyncio.Queue[dict[str, Any]]) -> None:
    if q in _subscribers:
        _subscribers.remove(q)


async def emit(event_type: str, **data: Any) -> None:
    payload = {"type": event_type, "timestamp": datetime.now(timezone.utc).isoformat(), **data}
    dead: list[asyncio.Queue[dict[str, Any]]] = []
    for q in _subscribers:
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            # Slow consumer (e.g. high-speed bursts): drop the OLDEST event and
            # enqueue the newest so the live stream keeps flowing. Previously we
            # dropped the whole subscriber here, which silently froze the UI.
            try:
                q.get_nowait()
                q.put_nowait(payload)
            except Exception:
                dead.append(q)
    for q in dead:
        unsubscribe(q)


async def event_stream() -> AsyncIterator[dict[str, Any]]:
    q = subscribe()
    try:
        while True:
            yield await q.get()
    finally:
        unsubscribe(q)
