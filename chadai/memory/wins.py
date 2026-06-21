from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

MEMORY_DIR = Path("hud_traces")
WINS_FILE = MEMORY_DIR / "match_wins.jsonl"
LESSONS_FILE = MEMORY_DIR / "lessons.json"
REPLY_LESSONS_FILE = MEMORY_DIR / "reply_lessons.jsonl"


@dataclass
class MatchWin:
    timestamp: str
    match_name: str
    profile_id: str
    profile_name: str
    age: str
    bio: str
    pickup_line: str
    gen_settings: dict
    lesson: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ReplyLesson:
    timestamp: str
    handle: str
    got_reply: bool
    ghosted: bool
    reply_settings: dict
    reply_text: str
    lesson: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ChadMemory:
    wins: list[MatchWin] = field(default_factory=list)
    reply_lessons: list[ReplyLesson] = field(default_factory=list)
    _path: Path = field(default_factory=lambda: LESSONS_FILE)

    def __post_init__(self) -> None:
        self._load()
        self._load_reply_lessons()

    def record_reply_lesson(
        self,
        *,
        handle: str,
        got_reply: bool,
        ghosted: bool,
        reply_settings: dict,
        reply_text: str,
    ) -> ReplyLesson:
        MEMORY_DIR.mkdir(exist_ok=True)
        tone = reply_settings.get("tone")
        tactic = reply_settings.get("tactic")
        if got_reply:
            lesson = f"WORKED: {tone}/{tactic} reply got {handle} to write back. e.g. \"{reply_text[:90]}\""
        elif ghosted:
            lesson = f"GHOSTED: {tone}/{tactic} reply to {handle} got no response — try a different angle."
        else:
            lesson = f"PENDING: {tone}/{tactic} reply to {handle} sent, awaiting response."
        ls = ReplyLesson(
            timestamp=datetime.now(timezone.utc).isoformat(),
            handle=handle,
            got_reply=got_reply,
            ghosted=ghosted,
            reply_settings=reply_settings,
            reply_text=reply_text,
            lesson=lesson,
        )
        self.reply_lessons.append(ls)
        with REPLY_LESSONS_FILE.open("a") as f:
            f.write(json.dumps(ls.to_dict()) + "\n")
        return ls

    def top_reply_lessons(self, limit: int = 4) -> list[str]:
        worked = [l.lesson for l in self.reply_lessons if l.got_reply]
        ghosted = [l.lesson for l in self.reply_lessons if l.ghosted]
        return (worked[-limit:] + ghosted[-2:])[: limit + 2]

    def _load_reply_lessons(self) -> None:
        if not REPLY_LESSONS_FILE.exists():
            return
        for line in REPLY_LESSONS_FILE.read_text().splitlines():
            if not line.strip():
                continue
            try:
                self.reply_lessons.append(ReplyLesson(**json.loads(line)))
            except (json.JSONDecodeError, TypeError):
                pass

    def record_win(
        self,
        *,
        match_name: str,
        profile_id: str,
        profile_name: str,
        age: str,
        bio: str,
        pickup_line: str,
        gen_settings: dict,
    ) -> MatchWin:
        MEMORY_DIR.mkdir(exist_ok=True)
        lesson = (
            f"Matched {match_name or profile_name} using {gen_settings.get('style')} "
            f"{gen_settings.get('opener_type')} line referencing bio. "
            f"Winning line: \"{pickup_line[:120]}\""
        )
        win = MatchWin(
            timestamp=datetime.now(timezone.utc).isoformat(),
            match_name=match_name or profile_name,
            profile_id=profile_id,
            profile_name=profile_name,
            age=age,
            bio=bio[:2000],
            pickup_line=pickup_line,
            gen_settings=gen_settings,
            lesson=lesson,
        )
        self.wins.append(win)
        with WINS_FILE.open("a") as f:
            f.write(json.dumps(win.to_dict()) + "\n")
        self._save()
        logger.info("Memory: recorded win with %s", win.match_name)
        return win

    def top_lines(self, limit: int = 5) -> list[str]:
        return [w.pickup_line for w in self.wins[-limit:]]

    def best_gen_settings(self) -> dict | None:
        if not self.wins:
            return None
        return self.wins[-1].gen_settings

    def summary(self) -> dict:
        return {
            "total_wins": len(self.wins),
            "recent": [w.to_dict() for w in self.wins[-5:]],
        }

    def _save(self) -> None:
        self._path.write_text(
            json.dumps(
                {
                    "total_wins": len(self.wins),
                    "wins": [w.to_dict() for w in self.wins[-100:]],
                },
                indent=2,
            )
        )

    def _load(self) -> None:
        if WINS_FILE.exists():
            for line in WINS_FILE.read_text().splitlines():
                if not line.strip():
                    continue
                try:
                    raw = json.loads(line)
                    self.wins.append(MatchWin(**raw))
                except (json.JSONDecodeError, TypeError):
                    pass
        elif self._path.exists():
            try:
                raw = json.loads(self._path.read_text())
                for item in raw.get("wins", []):
                    self.wins.append(MatchWin(**item))
            except (json.JSONDecodeError, TypeError):
                pass


memory = ChadMemory()
