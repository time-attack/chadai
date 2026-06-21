"""The conversation (messaging) RL loop.

One pass:
  1. Read all real matches (MutualInboxMatches) + their thread metadata.
  2. Resolve prior sent replies: re-read the thread, see if she replied or ghosted,
     compute the (delayed) reward, update the reply bandit + memory.
  3. For matches where it's our turn (or she has gone quiet), read the thread,
     score her interest, generate a reply with the bandit, send it (or preview
     it when autosend is off), and persist the turn.

Every step emits a live event so the web UI can show the bot reading messages,
scoring interest, replying, and learning from ghosting in real time.
"""

from __future__ import annotations

import asyncio
import json
import logging

from chadai.browser import messaging as platform
from chadai.config import app_feed_url, settings
from chadai.conversation.analyzer import analyze
from chadai.conversation.reply_generator import generate_reply
from chadai.conversation.reply_settings import ReplySettings, reply_policy
from chadai.conversation.rewards import resolve_reply_reward, send_reward
from chadai.db import (
    latest_turn_for_user,
    resolve_reply_turn,
    save_reply_turn,
    unresolved_reply_turns,
)
from chadai.events import emit
from chadai.memory.wins import memory

logger = logging.getLogger(__name__)


def _match_id(m: dict) -> str:
    return str(m.get("userId") or m.get("userIdHash") or m.get("id") or m.get("handle") or "")


# Last conversation pass snapshot (for the web UI to read between passes).
_LAST: dict = {"analyzed": [], "summary": {}, "ts": None}


def last_state() -> dict:
    return _LAST


async def _resolve_pending() -> int:
    """Re-check threads where we already replied; settle reward once she
    replies or ghosts. Returns the number resolved this pass."""
    resolved = 0
    for turn in unresolved_reply_turns():
        try:
            convo = await platform.fetch_conversation(turn.user_id)
        except Exception as e:
            logger.warning("resolve fetch failed for %s: %s", turn.user_id, e)
            continue
        sig = analyze(convo)
        reward, got_reply, ghosted = resolve_reply_reward(
            interest_before=turn.interest_before,
            her_msgs_before=turn.her_msgs_before,
            new_sig=sig,
        )
        # Leave it pending if she hasn't replied and hasn't ghosted yet.
        if not got_reply and not ghosted:
            continue

        rs = ReplySettings.from_dict(json.loads(turn.reply_settings or "{}"))
        reply_policy.update(turn.reply_settings_id, rs, reward, got_reply)
        lesson = memory.record_reply_lesson(
            handle=turn.handle,
            got_reply=got_reply,
            ghosted=ghosted,
            reply_settings=rs.to_dict(),
            reply_text=turn.reply_text,
        )
        resolve_reply_turn(
            turn.id,
            got_reply=got_reply,
            ghosted=ghosted,
            interest_after=sig.interest,
            reward=reward,
        )
        resolved += 1
        await emit(
            "reply_resolved",
            handle=turn.handle,
            got_reply=got_reply,
            ghosted=ghosted,
            reward=round(reward, 3),
            interest_before=round(turn.interest_before, 3),
            interest_after=round(sig.interest, 3),
            reply_settings=rs.to_dict(),
            lesson=lesson.lesson,
        )
        logger.info(
            "resolved %s: got_reply=%s ghosted=%s reward=%.2f", turn.handle, got_reply, ghosted, reward
        )
    return resolved


async def _has_pending_outbound(user_id: str) -> bool:
    return bool(unresolved_reply_turns(user_id))


async def run_reply_pass(max_convos: int | None = None, dry_run: bool | None = None) -> dict:
    """Run one full conversation pass. Returns a summary dict."""
    autosend = settings.chadai_reply_autosend
    dry = (not autosend) if dry_run is None else dry_run
    limit = max_convos if max_convos is not None else settings.chadai_reply_max_per_pass

    await platform.ensure_recs_page(app_feed_url())
    await emit("conv_status", status="SCANNING", dry_run=dry)

    try:
        matches = await platform.get_all_matches()
    except Exception as e:
        await emit("error", message=f"could not read matches: {e}")
        return {"error": str(e)}

    resolved = await _resolve_pending()

    # Threads where she spoke last (our turn) first, then quiet/ghosted ones.
    convos = [m for m in matches if _match_id(m)]
    await emit("conv_scan", total=len(convos), resolved=resolved)

    sent = 0
    previews = 0
    analyzed: list[dict] = []
    for m in convos:
        if sent + previews >= limit:
            break
        uid = _match_id(m)
        handle = m.get("handle") or ""
        try:
            convo = await platform.fetch_conversation(uid)
        except Exception as e:
            logger.warning("thread fetch failed for %s: %s", handle, e)
            continue
        sig = analyze(convo, m)
        analyzed.append(sig.to_dict())
        await emit("conv_analyzed", **sig.to_dict())

        # Don't double-text: skip if we already have an unanswered reply out.
        if await _has_pending_outbound(uid):
            continue

        want_reply = sig.status in ("my_turn", "fresh")
        want_reengage = settings.chadai_reengage_ghosted and sig.status in ("ghosted",)
        if not (want_reply or want_reengage):
            continue
        if not convo.get("canSendMessage", True):
            continue
        # Re-engage a ghost only once (after the prior turn was settled as ghosted).
        if want_reengage:
            last = latest_turn_for_user(uid)
            if last and (not last.resolved or not last.ghosted):
                continue

        sid, rs = reply_policy.sample()
        await emit("conv_status", status="THINKING", handle=handle, interest=round(sig.interest, 3))
        try:
            reply = await generate_reply(sig, convo["messages"], rs, memory.top_reply_lessons())
        except Exception as e:
            await emit("error", message=f"reply gen failed for {handle}: {e}")
            continue

        await emit(
            "reply_generated",
            handle=handle,
            user_id=uid,
            reply=reply,
            interest=round(sig.interest, 3),
            status=sig.status,
            reengage=want_reengage,
            reply_settings=rs.to_dict(),
            last_inbound=sig.last_inbound_text[:200],
            dry_run=dry,
        )

        ok, detail = (False, "dry_run")
        if not dry:
            try:
                ok, detail = await platform.send_message(uid, reply)
            except Exception as e:
                ok, detail = False, str(e)
            if not ok:
                await emit("error", message=f"send failed to {handle}: {detail}")

        save_reply_turn(
            user_id=uid,
            handle=handle,
            her_msgs_before=sig.her_msgs,
            my_msgs_before=sig.my_msgs,
            last_inbound_text=sig.last_inbound_text[:1000],
            reply_text=reply,
            reply_settings_id=sid,
            reply_settings=json.dumps(rs.to_dict()),
            interest_before=sig.interest,
            status_before=sig.status,
            sent=ok,
            reward=send_reward() if ok else 0.0,
            dry_run=dry,
        )
        if dry:
            previews += 1
        elif ok:
            sent += 1
        await emit(
            "reply_sent",
            handle=handle,
            reply=reply,
            sent=ok,
            dry_run=dry,
            reengage=want_reengage,
            interest=round(sig.interest, 3),
        )

    summary = {
        "matches": len(convos),
        "resolved": resolved,
        "sent": sent,
        "previews": previews,
        "dry_run": dry,
    }
    import datetime as _dt

    _LAST["analyzed"] = sorted(analyzed, key=lambda x: x.get("interest", 0), reverse=True)
    _LAST["summary"] = summary
    _LAST["ts"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
    await emit("conv_status", status="IDLE", **summary)
    return summary


class ConversationOrchestrator:
    def __init__(self) -> None:
        self.running = False
        self._task: asyncio.Task | None = None

    async def start(self) -> bool:
        from chadai.runtime import REPLY, agent_state

        if self.running:
            return True
        # Single global owner: refuse to start if the swipe agent is running.
        if not agent_state.try_acquire(REPLY):
            await emit("error", message=f"Cannot start replying: the {agent_state.owner} agent is already running. Stop it first.")
            return False
        self.running = True
        self._task = asyncio.create_task(self._loop())
        return True

    async def stop(self) -> None:
        from chadai.runtime import REPLY, agent_state

        self.running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        agent_state.release(REPLY)
        await emit("conv_status", status="STOPPED")

    async def _loop(self) -> None:
        from chadai.runtime import REPLY, agent_state

        await emit("conv_status", status="RUNNING", autosend=settings.chadai_reply_autosend)
        try:
            while self.running:
                try:
                    await run_reply_pass()
                except Exception as e:
                    await emit("error", message=f"reply pass failed: {e}")
                await asyncio.sleep(max(5.0, settings.chadai_reply_interval))
        finally:
            self.running = False
            agent_state.release(REPLY)


conversation_orchestrator = ConversationOrchestrator()
