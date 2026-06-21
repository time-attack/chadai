from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from chadai.config import settings


class Base(DeclarativeBase):
    pass


class Attempt(Base):
    __tablename__ = "attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[str] = mapped_column(String(64))
    profile_name: Mapped[str] = mapped_column(String(128), default="")
    age: Mapped[str] = mapped_column(String(16), default="")
    app: Mapped[str] = mapped_column(String(32), default="tinder")
    bio: Mapped[str] = mapped_column(Text, default="")
    line_id: Mapped[str] = mapped_column(String(64))
    template: Mapped[str] = mapped_column(Text)
    filled_line: Mapped[str] = mapped_column(Text)
    reward: Mapped[float] = mapped_column(Float, default=0.0)
    matched: Mapped[bool] = mapped_column(Boolean, default=False)
    message_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    got_reply: Mapped[bool] = mapped_column(Boolean, default=False)
    screenshot_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    photo_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    mode: Mapped[str] = mapped_column(String(16), default="live")
    gen_settings: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )


class ReplyTurn(Base):
    """One conversation reply attempt + its (delayed) outcome.

    Tracks the messaging RL loop: what she last said, the reply we generated/sent,
    her interest before/after, and whether she replied or ghosted.
    """

    __tablename__ = "reply_turns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    handle: Mapped[str] = mapped_column(String(128), default="")
    her_msgs_before: Mapped[int] = mapped_column(Integer, default=0)
    my_msgs_before: Mapped[int] = mapped_column(Integer, default=0)
    last_inbound_text: Mapped[str] = mapped_column(Text, default="")
    reply_text: Mapped[str] = mapped_column(Text, default="")
    reply_settings_id: Mapped[str] = mapped_column(String(64), default="")
    reply_settings: Mapped[str | None] = mapped_column(Text, nullable=True)
    interest_before: Mapped[float] = mapped_column(Float, default=0.0)
    interest_after: Mapped[float] = mapped_column(Float, default=0.0)
    status_before: Mapped[str] = mapped_column(String(24), default="")
    sent: Mapped[bool] = mapped_column(Boolean, default=False)
    got_reply: Mapped[bool] = mapped_column(Boolean, default=False)
    ghosted: Mapped[bool] = mapped_column(Boolean, default=False)
    reward: Mapped[float] = mapped_column(Float, default=0.0)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


engine = create_engine(settings.database_url, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine)


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    with engine.connect() as conn:
        cols = {r[1] for r in conn.execute(text("PRAGMA table_info(attempts)")).fetchall()}
        if "gen_settings" not in cols:
            conn.execute(text("ALTER TABLE attempts ADD COLUMN gen_settings TEXT"))
            conn.commit()
        if "age" not in cols:
            conn.execute(text("ALTER TABLE attempts ADD COLUMN age VARCHAR(16) DEFAULT ''"))
            conn.commit()
        if "photo_url" not in cols:
            conn.execute(text("ALTER TABLE attempts ADD COLUMN photo_url VARCHAR(512)"))
            conn.commit()


def save_attempt(**kwargs) -> Attempt:
    init_db()
    session = SessionLocal()
    try:
        row = Attempt(**kwargs)
        session.add(row)
        session.commit()
        session.refresh(row)
        return row
    finally:
        session.close()


def list_attempts(limit: int = 30) -> list[Attempt]:
    init_db()
    session = SessionLocal()
    try:
        return session.query(Attempt).order_by(Attempt.created_at.desc()).limit(limit).all()
    finally:
        session.close()


def get_last_attempt(*, message_sent: bool | None = None) -> Attempt | None:
    init_db()
    session = SessionLocal()
    try:
        q = session.query(Attempt).order_by(Attempt.created_at.desc())
        if message_sent is not None:
            q = q.filter(Attempt.message_sent == message_sent)
        return q.first()
    finally:
        session.close()


def get_stats() -> dict:
    init_db()
    session = SessionLocal()
    try:
        rows = session.query(Attempt).all()
        total = len(rows)
        matches = sum(1 for r in rows if r.matched)
        sent = sum(1 for r in rows if r.message_sent)
        return {
            "total_attempts": total,
            "total_matches": matches,
            "total_sent": sent,
            "match_rate": matches / total if total else 0.0,
            "avg_reward": sum(r.reward for r in rows) / total if total else 0.0,
        }
    finally:
        session.close()


def latest_attempt_for_profile(profile_id: str, app: str | None = None) -> Attempt | None:
    init_db()
    session = SessionLocal()
    try:
        q = session.query(Attempt).filter(Attempt.profile_id == str(profile_id))
        if app:
            q = q.filter(Attempt.app == app)
        return q.order_by(Attempt.created_at.desc()).first()
    finally:
        session.close()


def mark_attempt_matched(profile_id: str, app: str | None = None, reward: float = 1.0) -> Attempt | None:
    """Credit a confirmed match to the most recent attempt for that profile.

    Returns the updated row (detached) so the caller can reinforce the bandit
    with the gen settings that won the match. Idempotent: a row already matched
    is returned unchanged.
    """
    init_db()
    session = SessionLocal()
    try:
        q = session.query(Attempt).filter(Attempt.profile_id == str(profile_id))
        if app:
            q = q.filter(Attempt.app == app)
        row = q.order_by(Attempt.created_at.desc()).first()
        if not row:
            return None
        if not row.matched:
            row.matched = True
            row.got_reply = True
            row.reward = max(row.reward or 0.0, reward)
            session.commit()
            session.refresh(row)
        session.expunge(row)
        return row
    finally:
        session.close()


# --------------------------------------------------------------------------- #
# Reply / conversation turns (the messaging RL loop).
# --------------------------------------------------------------------------- #
def save_reply_turn(**kwargs) -> ReplyTurn:
    init_db()
    session = SessionLocal()
    try:
        row = ReplyTurn(**kwargs)
        session.add(row)
        session.commit()
        session.refresh(row)
        return row
    finally:
        session.close()


def resolve_reply_turn(turn_id: int, **kwargs) -> None:
    init_db()
    session = SessionLocal()
    try:
        row = session.get(ReplyTurn, turn_id)
        if not row:
            return
        for k, v in kwargs.items():
            setattr(row, k, v)
        row.resolved = True
        row.resolved_at = datetime.now(timezone.utc)
        session.commit()
    finally:
        session.close()


def list_reply_turns(limit: int = 200) -> list[ReplyTurn]:
    init_db()
    session = SessionLocal()
    try:
        return session.query(ReplyTurn).order_by(ReplyTurn.created_at.desc()).limit(limit).all()
    finally:
        session.close()


def unresolved_reply_turns(user_id: str | None = None) -> list[ReplyTurn]:
    init_db()
    session = SessionLocal()
    try:
        q = session.query(ReplyTurn).filter(ReplyTurn.resolved == False, ReplyTurn.sent == True)  # noqa: E712
        if user_id:
            q = q.filter(ReplyTurn.user_id == user_id)
        return q.order_by(ReplyTurn.created_at.asc()).all()
    finally:
        session.close()


def latest_turn_for_user(user_id: str) -> ReplyTurn | None:
    init_db()
    session = SessionLocal()
    try:
        return (
            session.query(ReplyTurn)
            .filter(ReplyTurn.user_id == user_id)
            .order_by(ReplyTurn.created_at.desc())
            .first()
        )
    finally:
        session.close()


def get_conversation_stats() -> dict:
    init_db()
    session = SessionLocal()
    try:
        rows = session.query(ReplyTurn).all()
        total = len(rows)
        sent = sum(1 for r in rows if r.sent)
        replies = sum(1 for r in rows if r.got_reply)
        ghosted = sum(1 for r in rows if r.ghosted)
        resolved = sum(1 for r in rows if r.resolved)
        return {
            "total_replies": total,
            "sent": sent,
            "got_reply": replies,
            "ghosted": ghosted,
            "resolved": resolved,
            "reply_rate": replies / resolved if resolved else 0.0,
            "ghost_rate": ghosted / resolved if resolved else 0.0,
            "avg_reward": sum(r.reward for r in rows if r.resolved) / resolved if resolved else 0.0,
        }
    finally:
        session.close()
