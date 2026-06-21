"""The Hinge RL loop.

Hinge works differently from Match.com / Tinder: there's no separate "send a
chat message" step. You start every conversation by *liking a profile with a
comment* — that comment is the first message. So one Hinge pass is:

  1. Pull the recommendation feed (real profiles: name, age, prompts, photos).
  2. For each rec, sample generation settings from the self-improving bandit and
     write a tailored opening comment with the LLM (same flirty-man voice as the
     rest of the app).
  3. Like the rec with that comment (or preview it when autosend is off).
  4. Persist the attempt + reinforce the bandit, and re-read connections to see
     which past openers turned into matches (the delayed reward).

Every step emits a live event AND appends to an in-memory activity log so the web
UI shows, in plain language, exactly what the bot is doing: which profile it's
reading, the line it wrote, whether it liked, and which connections became
matches.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from chadai.browser import hinge_api
from chadai.config import scale_pause, settings
from chadai.db import mark_attempt_matched, save_attempt
from chadai.events import ProfileContext, emit
from chadai.generation.line_generator import generate_pickup_line
from chadai.generation.settings import GenSettings, settings_policy

logger = logging.getLogger(__name__)

# In-memory activity log (newest last). Served at /api/hinge/log so the dashboard
# can render a clear, human-readable feed of what the bot is doing.
_LOG: deque[dict] = deque(maxlen=200)
# Subject ids we've already liked this process — don't double-like across passes.
_SEEN_LIKED: set[str] = set()
_LAST: dict = {"recs": [], "summary": {}, "ts": None, "matches": []}

# Persistent match memory so we can detect *new* matches across restarts and not
# re-announce the same one every pass. {userId: {"name", "first_seen", "credited"}}
_STATE_PATH = Path(__file__).resolve().parents[1] / ".hinge_state.json"


def _load_state() -> dict:
    try:
        return json.loads(_STATE_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        return {"known_matches": {}}


def _save_state(state: dict) -> None:
    try:
        _STATE_PATH.write_text(json.dumps(state, indent=2))
    except OSError as e:
        logger.warning("could not persist hinge state: %s", e)


def activity_log() -> list[dict]:
    return list(_LOG)


def last_state() -> dict:
    return _LAST


async def _log(kind: str, message: str, **extra) -> None:
    """Append to the activity log and push a live event in one shot."""
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "kind": kind,  # status | profile | opener | like | match | error
        "message": message,
        **extra,
    }
    _LOG.append(entry)
    await emit("hinge_log", **entry)


def _to_profile_context(rec: dict) -> ProfileContext:
    p = rec.get("profile") or {}
    return ProfileContext(
        profile_id=str(rec.get("subjectId") or p.get("userId") or ""),
        name=p.get("name") or "",
        age=str(p.get("age") or ""),
        bio=p.get("bio") or "",
        app="hinge",
        prompts=p.get("prompts") or [],
        raw_text=p.get("raw_text") or "",
    )


async def _resolve_matches() -> dict:
    """Detect *new* matches by diffing the live connection set against what we've
    seen before, credit any opener that won a match (reward + bandit), and persist
    the known set so a match is announced once — not every pass.

    Returns {"active": int, "new": int, "pending": int, "credited": int,
    "unavailable": bool, "matches": [..for the UI..]}.
    """
    try:
        conns = await hinge_api.fetch_connections()
    except hinge_api.HingeUnavailable as e:
        # A throttle/auth error is NOT "zero matches" — say so and keep prior state.
        await _log("error", f"couldn't read matches ({e}); keeping last known")
        prior = _load_state().get("known_matches", {})
        return {"active": len(prior), "new": 0, "pending": 0, "credited": 0,
                "unavailable": True, "matches": list(prior.values())}

    # A real match = a non-hidden connection; hidden ones are outstanding sent likes.
    active = [c for c in conns if not c["pending"]]
    pending = [c for c in conns if c["pending"]]
    active_ids = {c["userId"] for c in active if c["userId"]}

    state = _load_state()
    known: dict = state.get("known_matches", {})
    new_ids = [uid for uid in active_ids if uid not in known]

    names = await hinge_api.hydrate_profiles([c["userId"] for c in active]) if active else {}
    credited = 0
    for c in active:
        uid = c["userId"]
        nm = (names.get(uid) or {}).get("name") or c.get("handle") or uid
        is_new = uid not in known
        known[uid] = {"name": nm, "first_seen": known.get(uid, {}).get("first_seen") or datetime.now(timezone.utc).isoformat(),
                      "credited": known.get(uid, {}).get("credited", False)}
        if not is_new:
            continue
        # Brand-new match this pass. Credit the opener we sent them, if any.
        row = mark_attempt_matched(uid, app="hinge", reward=1.0)
        if row is not None:
            known[uid]["credited"] = True
            credited += 1
            try:
                gen = GenSettings.from_dict(json.loads(row.gen_settings or "{}"))
                settings_policy.update(row.line_id, gen, reward=1.0, matched=True)
            except (json.JSONDecodeError, TypeError):
                pass
            await _log("match", f"★ NEW MATCH with {nm} — your opener landed!", handle=nm, user_id=uid, credited=True)
        else:
            await _log("match", f"★ new match: {nm} (not from a bot like)", handle=nm, user_id=uid, credited=False)

    state["known_matches"] = known
    _save_state(state)
    return {
        "active": len(active_ids),
        "new": len(new_ids),
        "pending": len(pending),
        "credited": credited,
        "unavailable": False,
        "matches": [known[uid] for uid in active_ids if uid in known],
    }


async def run_hinge_pass(max_likes: int | None = None, dry_run: bool | None = None) -> dict:
    """Run one Hinge pass. Returns a summary dict."""
    autosend = settings.chadai_reply_autosend
    dry = (not autosend) if dry_run is None else dry_run
    limit = max_likes if max_likes is not None else settings.chadai_reply_max_per_pass

    status = hinge_api.auth_status()
    if not status.get("loaded"):
        await _log("error", f"hinge auth not loaded: {status.get('error')}")
        return {"error": "auth not loaded"}

    await _log("status", "scanning the hinge feed" + (" (preview mode)" if dry else ""))

    mr = await _resolve_matches()
    if mr["unavailable"]:
        await _log("status", f"hinge throttled — showing last known {mr['active']} match(es)")
    else:
        await _log(
            "status",
            f"{mr['active']} match(es) · {mr['pending']} likes still pending"
            + (f" · {mr['new']} new this pass" if mr["new"] else ""),
        )

    try:
        recs = await hinge_api.fetch_recs(limit=limit)
    except Exception as e:
        await _log("error", f"could not fetch recs: {e}")
        recs = []

    def _match_summary(extra: dict) -> dict:
        return {**extra, "matches": mr["active"], "new_matches": mr["new"],
                "pending_likes": mr["pending"], "credited": mr["credited"]}

    if not recs:
        await _log("status", f"no new recs to like right now ({mr['active']} matches tracked)")
        summary = _match_summary({"recs": 0, "liked": 0, "previews": 0, "dry_run": dry})
        _LAST.update(recs=[], summary=summary, ts=datetime.now(timezone.utc).isoformat(), matches=mr["matches"])
        return summary

    liked = 0
    previews = 0
    seen_profiles = []
    for rec in recs:
        sid = rec["subjectId"]
        if sid in _SEEN_LIKED:
            continue
        prof = rec.get("profile") or {}
        name = prof.get("name") or "?"
        bits = ", ".join(filter(None, [prof.get("age"), prof.get("location")]))
        await _log("profile", f"reading {name} ({bits})", handle=name, user_id=sid,
                   prompts=prof.get("prompts", [])[:3])

        sid_set, gen = settings_policy.sample()
        try:
            line = await generate_pickup_line(_to_profile_context(rec), gen)
        except Exception as e:
            await _log("error", f"opener gen failed for {name}: {e}")
            continue
        await _log("opener", f"wrote to {name}: “{line}”", handle=name, user_id=sid,
                   line=line, gen_settings=gen.to_dict(), dry_run=dry)

        ok, detail = (False, "preview")
        if not dry:
            try:
                ok, detail = await hinge_api.like_with_comment(rec, line)
            except Exception as e:
                ok, detail = False, str(e)
            if ok:
                _SEEN_LIKED.add(sid)
                await _log("like", f"liked {name} with the line", handle=name, user_id=sid)
            else:
                await _log("error", f"like failed for {name}: {detail}")

        save_attempt(
            profile_id=sid,
            profile_name=name,
            age=str(prof.get("age") or ""),
            app="hinge",
            bio=prof.get("bio") or "",
            line_id=sid_set,
            template=line,
            filled_line=line,
            reward=0.1 if ok else 0.0,
            matched=False,
            message_sent=ok,
            got_reply=False,
            mode="preview" if dry else "live",
            gen_settings=json.dumps(gen.to_dict()),
        )
        # Tiny immediate credit for a successful like; matches resolve later.
        if ok:
            settings_policy.update(sid_set, gen, reward=0.1, matched=False)
            liked += 1
        elif dry:
            previews += 1

        seen_profiles.append({
            "userId": sid,
            "name": name,
            "age": prof.get("age"),
            "location": prof.get("location"),
            "bio": prof.get("bio"),
            "photos": prof.get("photos", []),
            "prompt_pairs": prof.get("prompt_pairs", []),
            "details": prof.get("details", []),
            "line": line,
            "gen_settings": gen.to_dict(),
            "sent": ok,
            "dry_run": dry,
        })
        if liked + previews >= limit:
            break
        await asyncio.sleep(scale_pause(0.6))

    summary = _match_summary({"recs": len(recs), "liked": liked, "previews": previews, "dry_run": dry})
    credited = f" · {mr['credited']} match credited" if mr["credited"] else ""
    await _log("status", f"pass done: {liked} liked, {previews} previewed · {mr['active']} matches{credited}")
    _LAST.update(recs=seen_profiles, summary=summary, ts=datetime.now(timezone.utc).isoformat(), matches=mr["matches"])
    return summary


class HingeOrchestrator:
    def __init__(self) -> None:
        self.running = False
        self._task: asyncio.Task | None = None

    async def start(self) -> bool:
        from chadai.runtime import SWIPE, agent_state

        if self.running:
            return True
        if not agent_state.try_acquire(SWIPE):
            await _log("error", f"cannot start: the {agent_state.owner} agent is already running")
            return False
        self.running = True
        self._task = asyncio.create_task(self._loop())
        return True

    async def stop(self) -> None:
        from chadai.runtime import SWIPE, agent_state

        self.running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        agent_state.release(SWIPE)
        await _log("status", "stopped")

    async def _loop(self) -> None:
        from chadai.runtime import SWIPE, agent_state

        await _log("status", "hinge loop running" + ("" if settings.chadai_reply_autosend else " (preview mode)"))
        try:
            while self.running:
                agent_state.heartbeat(SWIPE)
                try:
                    await run_hinge_pass()
                except Exception as e:
                    await _log("error", f"pass failed: {e}")
                await asyncio.sleep(max(5.0, settings.chadai_reply_interval))
        finally:
            self.running = False
            agent_state.release(SWIPE)


hinge_orchestrator = HingeOrchestrator()
