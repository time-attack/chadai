from __future__ import annotations

import json
import random
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

STYLES = ("playful", "witty", "direct", "curious", "bold")
ENERGIES = ("chill", "confident", "warm")
OPENER_TYPES = ("question", "observation", "tease", "compliment", "callback")


@dataclass
class GenSettings:
    style: str = "witty"
    energy: str = "confident"
    opener_type: str = "observation"
    temperature: float = 0.95
    max_chars: int = 140
    use_emoji: bool = False
    reference_bio: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> GenSettings:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def mutate(self, explore: bool = False) -> GenSettings:
        if explore or random.random() < 0.35:
            return GenSettings(
                style=random.choice(STYLES),
                energy=random.choice(ENERGIES),
                opener_type=random.choice(OPENER_TYPES),
                temperature=round(random.uniform(0.7, 1.15), 2),
                max_chars=random.choice([100, 120, 140]),
                use_emoji=random.choice([True, False]),
                reference_bio=random.choice([True, True, False]),
            )
        return GenSettings(
            style=self.style,
            energy=self.energy,
            opener_type=self.opener_type,
            temperature=self.temperature,
            max_chars=self.max_chars,
            use_emoji=self.use_emoji,
            reference_bio=self.reference_bio,
        )


@dataclass
class SettingsStats:
    settings_id: str
    settings: GenSettings
    attempts: int = 0
    total_reward: float = 0.0
    matches: int = 0

    @property
    def avg_reward(self) -> float:
        return self.total_reward / self.attempts if self.attempts else 0.0


@dataclass
class SettingsPolicy:
    _stats: dict[str, SettingsStats] = field(default_factory=dict)
    _best: GenSettings = field(default_factory=GenSettings)
    _state_path: Path = field(default_factory=lambda: Path("gen_policy.json"))

    def sample(self) -> tuple[str, GenSettings]:
        if not self._stats or random.random() < 0.3:
            settings = self._best.mutate(explore=True)
        else:
            ranked = sorted(self._stats.values(), key=lambda s: s.avg_reward, reverse=True)
            base = ranked[0].settings if ranked[0].attempts else self._best
            settings = base.mutate(explore=random.random() < 0.25)

        settings_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, json.dumps(settings.to_dict(), sort_keys=True)))
        if settings_id not in self._stats:
            self._stats[settings_id] = SettingsStats(settings_id=settings_id, settings=settings)
        return settings_id, settings

    def update(self, settings_id: str, settings: GenSettings, reward: float, matched: bool) -> None:
        if settings_id not in self._stats:
            self._stats[settings_id] = SettingsStats(settings_id=settings_id, settings=settings)
        s = self._stats[settings_id]
        s.attempts += 1
        s.total_reward += reward
        if matched:
            s.matches += 1
            self._best = settings
        self._save()

    def reinforce_win(self, settings_id: str, settings: GenSettings) -> None:
        """Strong update when we get a confirmed match."""
        self.update(settings_id, settings, reward=1.0, matched=True)
        self._best = settings
        self._save()

    def _save(self) -> None:
        data = {
            sid: {
                "settings_id": s.settings_id,
                "settings": s.settings.to_dict(),
                "attempts": s.attempts,
                "total_reward": s.total_reward,
                "matches": s.matches,
            }
            for sid, s in self._stats.items()
        }
        self._state_path.write_text(json.dumps({"best": self._best.to_dict(), "stats": data}, indent=2))

    def _load(self) -> None:
        if not self._state_path.exists():
            return
        try:
            raw = json.loads(self._state_path.read_text())
            if raw.get("best"):
                self._best = GenSettings.from_dict(raw["best"])
            for sid, item in raw.get("stats", {}).items():
                self._stats[sid] = SettingsStats(
                    settings_id=item["settings_id"],
                    settings=GenSettings.from_dict(item["settings"]),
                    attempts=item.get("attempts", 0),
                    total_reward=item.get("total_reward", 0.0),
                    matches=item.get("matches", 0),
                )
        except (json.JSONDecodeError, TypeError, KeyError):
            pass

    def __post_init__(self) -> None:
        self._load()


settings_policy = SettingsPolicy()
