"""Self-improving bandit over REPLY generation settings.

Analogous to chadai.generation.settings.settings_policy, but for ongoing
conversation replies. Reinforced when a reply earns a response / raises her
interest; explored/penalized when it gets ghosted. Persists to reply_policy.json.
"""

from __future__ import annotations

import json
import random
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

TONES = ("playful", "flirty", "curious", "confident", "warm", "teasing")
LENGTHS = ("short", "medium")
TACTICS = ("ask_question", "callback", "tease", "make_plans", "share_then_ask", "compliment")


@dataclass
class ReplySettings:
    tone: str = "playful"
    length: str = "short"
    tactic: str = "ask_question"
    temperature: float = 0.9
    max_chars: int = 160
    use_emoji: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ReplySettings":
        return cls(**{k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__})

    def mutate(self, explore: bool = False) -> "ReplySettings":
        if explore or random.random() < 0.35:
            return ReplySettings(
                tone=random.choice(TONES),
                length=random.choice(LENGTHS),
                tactic=random.choice(TACTICS),
                temperature=round(random.uniform(0.7, 1.1), 2),
                max_chars=random.choice([120, 160, 200]),
                use_emoji=random.choice([True, False]),
            )
        return ReplySettings(**self.to_dict())


@dataclass
class ReplyStats:
    settings_id: str
    settings: ReplySettings
    attempts: int = 0
    total_reward: float = 0.0
    replies: int = 0  # times she replied back

    @property
    def avg_reward(self) -> float:
        return self.total_reward / self.attempts if self.attempts else 0.0


@dataclass
class ReplyPolicy:
    _stats: dict[str, ReplyStats] = field(default_factory=dict)
    _best: ReplySettings = field(default_factory=ReplySettings)
    _state_path: Path = field(default_factory=lambda: Path("reply_policy.json"))

    def sample(self) -> tuple[str, ReplySettings]:
        if not self._stats or random.random() < 0.3:
            s = self._best.mutate(explore=True)
        else:
            ranked = sorted(self._stats.values(), key=lambda x: x.avg_reward, reverse=True)
            base = ranked[0].settings if ranked[0].attempts else self._best
            s = base.mutate(explore=random.random() < 0.25)
        sid = str(uuid.uuid5(uuid.NAMESPACE_DNS, json.dumps(s.to_dict(), sort_keys=True)))
        self._stats.setdefault(sid, ReplyStats(settings_id=sid, settings=s))
        return sid, s

    def update(self, settings_id: str, s: ReplySettings, reward: float, got_reply: bool) -> None:
        st = self._stats.setdefault(settings_id, ReplyStats(settings_id=settings_id, settings=s))
        st.attempts += 1
        st.total_reward += reward
        if got_reply:
            st.replies += 1
            if reward >= self._best_reward():
                self._best = s
        self._save()

    def _best_reward(self) -> float:
        best = max((x.avg_reward for x in self._stats.values()), default=0.0)
        return best

    def stats(self, limit: int = 5) -> list[dict]:
        ranked = sorted(self._stats.values(), key=lambda x: x.avg_reward, reverse=True)
        return [
            {
                "settings": x.settings.to_dict(),
                "attempts": x.attempts,
                "replies": x.replies,
                "avg_reward": round(x.avg_reward, 3),
            }
            for x in ranked[:limit]
        ]

    def _save(self) -> None:
        data = {
            sid: {
                "settings_id": x.settings_id,
                "settings": x.settings.to_dict(),
                "attempts": x.attempts,
                "total_reward": x.total_reward,
                "replies": x.replies,
            }
            for sid, x in self._stats.items()
        }
        self._state_path.write_text(json.dumps({"best": self._best.to_dict(), "stats": data}, indent=2))

    def _load(self) -> None:
        if not self._state_path.exists():
            return
        try:
            raw = json.loads(self._state_path.read_text())
            if raw.get("best"):
                self._best = ReplySettings.from_dict(raw["best"])
            for sid, item in raw.get("stats", {}).items():
                self._stats[sid] = ReplyStats(
                    settings_id=item["settings_id"],
                    settings=ReplySettings.from_dict(item["settings"]),
                    attempts=item.get("attempts", 0),
                    total_reward=item.get("total_reward", 0.0),
                    replies=item.get("replies", 0),
                )
        except (json.JSONDecodeError, TypeError, KeyError):
            pass

    def __post_init__(self) -> None:
        self._load()


reply_policy = ReplyPolicy()
