from __future__ import annotations

import json
import random
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from chadai.events import ProfileContext
from chadai.policy.profile_parser import fill_template

DEFAULT_TEMPLATES = [
    "Okay but {bio_detail} is actually unfair to the rest of your profile",
    "Serious question about {interest} — I'm very invested in the answer",
    "You give {vibe} energy and I'm not mad about it",
    "Is it weird that {bio_detail} made me stop scrolling?",
    "{name}, coffee or cocktails? This determines everything",
    "I feel like we'd argue about {interest} in the best way",
    "Your bio said {bio_detail} and now I have follow-up questions",
    "Quick poll: team {interest} or team chaos?",
    "Not to be forward but {bio_detail} is a green flag",
    "If {interest} is your thing, I already like your taste",
    "You look like someone who has strong opinions on {interest}",
    "I'm getting {vibe} vibes from this profile and I'm leaning in",
    "Real talk: {bio_detail}? Same.",
    "{name} — what's the most underrated {interest} take?",
    "This profile has {vibe} written all over it",
    "I was going to swipe left until I saw {bio_detail}",
    "Hot take: {interest} people are the most fun on dates",
    "Your profile screams {vibe} and I'm here for it",
    "Okay {name}, convince me you're not just here for {interest} pics",
    "The way you mentioned {bio_detail} — elite taste",
]


@dataclass
class LineStats:
    line_id: str
    template: str
    attempts: int = 0
    total_reward: float = 0.0
    matches: int = 0

    @property
    def avg_reward(self) -> float:
        return self.total_reward / self.attempts if self.attempts else 0.0


@dataclass
class LinePolicy:
    templates: list[str] = field(default_factory=lambda: list(DEFAULT_TEMPLATES))
    alpha: float = 1.0
    beta: float = 1.0
    exploration_rate: float = 0.25
    _stats: dict[str, LineStats] = field(default_factory=dict)
    _state_path: Path = field(default_factory=lambda: Path("line_policy.json"))

    def __post_init__(self) -> None:
        self._load()

    def _ensure_stats(self, line_id: str, template: str) -> LineStats:
        if line_id not in self._stats:
            self._stats[line_id] = LineStats(line_id=line_id, template=template)
        return self._stats[line_id]

    def sample(self, profile: ProfileContext) -> tuple[str, str, str]:
        if random.random() < self.exploration_rate:
            template = random.choice(self.templates)
            line_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, template))
        else:
            best_score = -1.0
            template = self.templates[0]
            line_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, template))
            for t in self.templates:
                lid = str(uuid.uuid5(uuid.NAMESPACE_DNS, t))
                stats = self._ensure_stats(lid, t)
                score = stats.avg_reward if stats.attempts else 0.5
                if score > best_score:
                    best_score = score
                    template = t
                    line_id = lid

        filled = fill_template(template, profile)
        return line_id, template, filled

    def update(self, line_id: str, template: str, reward: float, matched: bool = False) -> None:
        stats = self._ensure_stats(line_id, template)
        stats.attempts += 1
        stats.total_reward += reward
        if matched:
            stats.matches += 1
        self._save()

    def get_leaderboard(self) -> list[LineStats]:
        return sorted(self._stats.values(), key=lambda s: s.avg_reward, reverse=True)

    def _save(self) -> None:
        data = {
            lid: {
                "line_id": s.line_id,
                "template": s.template,
                "attempts": s.attempts,
                "total_reward": s.total_reward,
                "matches": s.matches,
            }
            for lid, s in self._stats.items()
        }
        self._state_path.write_text(json.dumps(data, indent=2))

    def _load(self) -> None:
        if not self._state_path.exists():
            return
        try:
            data = json.loads(self._state_path.read_text())
            for lid, raw in data.items():
                self._stats[lid] = LineStats(**raw)
        except (json.JSONDecodeError, TypeError):
            pass


policy = LinePolicy()
