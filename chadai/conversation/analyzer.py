"""Score a conversation: how interested is she, and are we being ghosted?

All signals come from the real thread (`fetch_conversation`) + the match-list
metadata (`MutualInboxMatches`). No simulation — interest and ghosting are
derived from actual messages, timing, and read receipts.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

# Time since our last (unanswered, read) message before we call it ghosting.
GHOST_HOURS = 24.0
# Time a thread can sit on "her turn" before it is effectively dead.
STALE_HOURS = 72.0


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    v = str(value).strip()
    # ISO 8601 (e.g. 2026-06-21T10:26:24Z or with offset).
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        pass
    # RFC 1123 GMT (e.g. "Sun, 21 Jun 2026 10:26:24 GMT").
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S GMT"):
        try:
            return datetime.strptime(v, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _hours_since(value: str | None) -> float | None:
    dt = _parse_dt(value)
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0


@dataclass
class InterestSignal:
    user_id: str
    handle: str
    her_msgs: int = 0
    my_msgs: int = 0
    last_from_her: bool = False
    my_turn: bool = False  # she spoke last -> we should reply
    awaiting_her: bool = False  # we spoke last -> waiting on her
    read_last: bool = False  # she read our last message
    hours_since_last: float | None = None
    avg_her_len: float = 0.0
    her_questions: int = 0
    interest: float = 0.0  # 0..1
    status: str = "no_messages"  # no_messages|my_turn|fresh|awaiting_her|ghosted|dead|blocked
    last_inbound_text: str = ""
    summary: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["interest"] = round(self.interest, 3)
        if self.hours_since_last is not None:
            d["hours_since_last"] = round(self.hours_since_last, 1)
        return d


def analyze(conversation: dict, match_meta: dict | None = None) -> InterestSignal:
    meta = match_meta or {}
    messages = conversation.get("messages") or []
    inbound = [m for m in messages if not m.get("outbound")]
    outbound = [m for m in messages if m.get("outbound")]

    sig = InterestSignal(
        user_id=conversation.get("userId") or str(meta.get("userId") or ""),
        handle=conversation.get("handle") or meta.get("handle") or "",
        her_msgs=len(inbound),
        my_msgs=len(outbound),
    )

    if conversation.get("isContactBlocked") or conversation.get("isProfileHidden"):
        sig.status = "blocked"
        sig.summary = "Contact blocked or profile hidden."
        return sig

    if not messages:
        sig.status = "no_messages"
        sig.summary = "No messages yet."
        return sig

    last = messages[-1]
    sig.last_from_her = not last.get("outbound")
    last_inbound = inbound[-1] if inbound else None
    sig.last_inbound_text = (last_inbound or {}).get("text", "") if last_inbound else ""

    sig.hours_since_last = _hours_since(last.get("sent_date"))
    sig.avg_her_len = (sum(len(m.get("text", "")) for m in inbound) / len(inbound)) if inbound else 0.0
    sig.her_questions = sum(m.get("text", "").count("?") for m in inbound)

    # Whose turn is it?  Prefer Match's own flag, else derive from last sender.
    if "isYourTurn" in meta:
        sig.my_turn = bool(meta.get("isYourTurn"))
    else:
        sig.my_turn = sig.last_from_her
    sig.awaiting_her = not sig.my_turn

    # Did she read our last (outbound) message?
    if outbound:
        sig.read_last = bool(outbound[-1].get("read"))

    # ---- interest score (0..1) -------------------------------------------- #
    score = 0.0
    if sig.her_msgs:
        ratio = sig.her_msgs / max(1, sig.my_msgs)
        score += 0.30 * min(1.0, ratio)  # she keeps up / out-talks us
        score += 0.20 * min(1.0, sig.avg_her_len / 80.0)  # effortful replies
        score += 0.20 * min(1.0, sig.her_questions / 2.0)  # she asks back
        score += 0.15 * min(1.0, sig.her_msgs / 5.0)  # sustained thread
    if sig.last_from_her:
        score += 0.15  # she has the latest word -> engaged

    # Recency / ghosting penalties.
    h = sig.hours_since_last
    if h is not None:
        if h < 2:
            score += 0.10
        elif h > STALE_HOURS:
            score -= 0.25
        elif h > GHOST_HOURS:
            score -= 0.12
    sig.interest = max(0.0, min(1.0, score))

    # ---- status ----------------------------------------------------------- #
    if sig.my_turn:
        sig.status = "my_turn" if sig.her_msgs else "fresh"
    else:  # we spoke last, waiting on her
        if h is not None and h > STALE_HOURS:
            sig.status = "dead"
        elif sig.read_last and h is not None and h > GHOST_HOURS:
            sig.status = "ghosted"
        elif h is not None and h > GHOST_HOURS:
            sig.status = "ghosted"
        else:
            sig.status = "awaiting_her"

    sig.summary = (
        f"{sig.handle or 'match'}: interest {sig.interest:.2f}, {sig.status}, "
        f"her {sig.her_msgs}/me {sig.my_msgs}"
        + (f", {sig.hours_since_last:.0f}h since last" if sig.hours_since_last is not None else "")
    )
    return sig
