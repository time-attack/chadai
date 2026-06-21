from __future__ import annotations

import asyncio
import json
import random

from chadai.browser.driver import close as close_browser_session
from chadai.browser.driver import get_session, screenshot_b64
from chadai.config import app_feed_url, settings
from chadai.db import get_last_attempt, save_attempt
from chadai.events import MatchOutcome, emit, pending_attempt
from chadai.generation.line_generator import generate_pickup_line
from chadai.generation.settings import settings_policy
from chadai.hud.rl_logger import log_live_trace, log_match_win
from chadai.memory.wins import memory
from chadai.rewards import compute_reward

if settings.chadai_driver.lower() == "cdp" or (
    settings.chadai_app.lower() == "match" and settings.chadai_driver.lower() != "browser-use"
):
    from chadai.browser import recording_runner as platform
elif settings.chadai_app.lower() == "match":
    from chadai.browser import match_com as platform
else:
    from chadai.browser import tinder as platform


def _reset_pending() -> None:
    pending_attempt.profile_id = ""
    pending_attempt.profile_name = ""
    pending_attempt.age = ""
    pending_attempt.bio = ""
    pending_attempt.line = ""
    pending_attempt.gen_settings = {}
    pending_attempt.settings_id = ""


def _hydrate_pending_from_db() -> bool:
    if pending_attempt.line:
        return True
    row = get_last_attempt(message_sent=True)
    if not row or not row.filled_line:
        return False
    pending_attempt.profile_id = row.profile_id
    pending_attempt.profile_name = row.profile_name
    pending_attempt.age = ""
    pending_attempt.bio = row.bio or ""
    pending_attempt.line = row.filled_line
    pending_attempt.settings_id = row.line_id
    try:
        pending_attempt.gen_settings = json.loads(row.gen_settings or row.template or "{}")
    except json.JSONDecodeError:
        pending_attempt.gen_settings = {}
    return True


async def human_delay() -> None:
    from chadai.config import scale_pause

    if settings.chadai_attempt_interval > 0:
        await asyncio.sleep(scale_pause(settings.chadai_attempt_interval))


async def _capture_screenshot() -> str | None:
    """Screenshot from the active platform (CDP) to avoid launching a 2nd browser."""
    if hasattr(platform, "screenshot_b64"):
        try:
            return await platform.screenshot_b64()
        except Exception:
            return None
    try:
        return await screenshot_b64()
    except Exception:
        return None


def _persist_shot(shot_b64: str | None, profile_id: str) -> str | None:
    """Save a per-attempt screenshot (unique filename => full history is kept)."""
    if not shot_b64:
        return None
    import base64
    import time
    from pathlib import Path

    try:
        safe = "".join(c for c in (profile_id or "x") if c.isalnum() or c in "-_") or "x"
        name = f"{int(time.time() * 1000)}_{safe}.jpg"
        d = Path("screenshots")
        d.mkdir(exist_ok=True)
        (d / name).write_bytes(base64.b64decode(shot_b64))
        return name
    except Exception:
        return None


async def _learn_from_match(
    outcome: MatchOutcome,
    profile_id: str,
    profile_name: str,
    age: str,
    bio: str,
    line: str,
    gen: dict,
    settings_id: str,
    update_policy: bool = True,
) -> None:
    from chadai.generation.settings import GenSettings

    gen_obj = GenSettings.from_dict(gen)
    if update_policy:
        settings_policy.reinforce_win(settings_id, gen_obj)

    win = memory.record_win(
        match_name=outcome.match_name or profile_name,
        profile_id=profile_id,
        profile_name=profile_name,
        age=age,
        bio=bio,
        pickup_line=line,
        gen_settings=gen,
    )
    log_match_win(win)
    log_live_trace(
        profile_id=profile_id,
        profile_name=profile_name,
        bio=bio,
        line=line,
        gen_settings=gen,
        reward=1.0,
        matched=True,
        message_sent=True,
        match_name=outcome.match_name or profile_name,
        lesson=win.lesson,
    )
    await emit(
        "match_learned",
        match_name=outcome.match_name or profile_name,
        line=line,
        gen_settings=gen,
        lesson=win.lesson,
        total_wins=memory.summary()["total_wins"],
    )
    _reset_pending()


async def _clear_stuck_match() -> bool:
    _hydrate_pending_from_db()
    stuck = await platform.handle_stuck_match_screen(pending_attempt.profile_name)
    if not stuck or not stuck.matched:
        return False

    if pending_attempt.line:
        pid = pending_attempt.profile_id
        pname = pending_attempt.profile_name
        page = pending_attempt.age
        pbio = pending_attempt.bio
        pline = pending_attempt.line
        pgen = pending_attempt.gen_settings
        psid = pending_attempt.settings_id
        await _learn_from_match(stuck, pid, pname, page, pbio, pline, pgen, psid)
        save_attempt(
            profile_id=pid or "unknown",
            profile_name=stuck.match_name or pname,
            bio=pbio,
            line_id=psid or "stuck-recovery",
            template=json.dumps(pgen),
            filled_line=pline,
            reward=1.0,
            matched=True,
            message_sent=True,
            mode="live",
            gen_settings=json.dumps(pgen),
        )
    else:
        await platform.dismiss_match_and_continue()

    await platform.ensure_recs_page(app_feed_url())
    await emit("status", status="RESUMED_AFTER_MATCH", match_name=stuck.match_name)
    return True


async def resolve_stuck_match() -> dict:
    modal = {}
    if hasattr(platform, "detect_match_modal"):
        modal = await platform.detect_match_modal()
    cleared = await _clear_stuck_match()
    return {"cleared": cleared, "modal": modal, "memory": memory.summary(), "pending": pending_attempt.to_dict()}


async def _profile_ready() -> bool:
    if hasattr(platform, "profile_available"):
        return await platform.profile_available()
    if hasattr(platform, "first_impression_available"):
        return await platform.first_impression_available()
    return True


async def _send_line(line: str) -> tuple[bool, str]:
    if hasattr(platform, "send_like_with_message"):
        return await platform.send_like_with_message(line)
    return await platform.send_first_impression(line)


async def run_live_attempt(force_line: str | None = None) -> tuple[float, MatchOutcome, str, dict]:
    from chadai.generation.settings import GenSettings

    feed = app_feed_url()
    if hasattr(platform, "get_match_page"):
        pass  # CDP — page handled inside platform
    else:
        await get_session()
    await platform.ensure_recs_page(feed)

    if await _clear_stuck_match():
        await human_delay()
        return 1.0, MatchOutcome(matched=True, message_sent=True), "", {}

    from chadai.config import scale_pause

    await asyncio.sleep(scale_pause(0.3))

    if not await _profile_ready():
        await emit("status", status="SKIP_NO_PROFILE")
        await platform.skip_profile()
        return 0.0, MatchOutcome(error="No profile on recommendations"), "", {}

    profile = await platform.extract_current_profile()
    bad_names = {"BOOST", "EXPLORE", "MATCHES", "MESSAGES", "UNKNOWN", "SUPER LIKE", "SKIP"}
    if profile.name.upper() in bad_names:
        await emit("status", status="SKIP_BAD_CARD")
        await platform.skip_profile()
        return 0.0, MatchOutcome(error=f"Could not read profile card (got {profile.name})"), "", {}

    forced = bool(force_line and force_line.strip())
    if forced:
        settings_id, gen = "forced", GenSettings()
        gen_dict = {"forced": True}
    else:
        settings_id, gen = settings_policy.sample()
        gen_dict = gen.to_dict()

    await emit("status", status="GENERATING")
    await emit("attempt_start", profile=profile.to_dict(), gen_settings=gen_dict)

    shot = await _capture_screenshot()
    shot_name = _persist_shot(shot, profile.profile_id)
    if shot:
        await emit("screenshot", data=shot)

    line = force_line.strip() if forced else await generate_pickup_line(profile, gen)

    pending_attempt.profile_id = profile.profile_id
    pending_attempt.profile_name = profile.name
    pending_attempt.age = profile.age
    pending_attempt.bio = profile.bio
    pending_attempt.line = line
    pending_attempt.gen_settings = gen_dict
    pending_attempt.settings_id = settings_id

    await emit("line_generated", line=line, gen_settings=gen_dict)

    # Snapshot current matches BEFORE the like so a new entry == a real match.
    match_baseline: set[str] = set()
    if hasattr(platform, "snapshot_match_ids"):
        try:
            match_baseline = await platform.snapshot_match_ids()
        except Exception as e:
            await emit("error", message=f"match baseline failed: {e}")

    await emit("status", status="SENDING")

    sent, detail = await _send_line(line)
    if not sent:
        await emit("error", message=detail)
        await platform.skip_profile()
        save_attempt(
            profile_id=profile.profile_id,
            profile_name=profile.name,
            age=profile.age,
            bio=profile.bio,
            line_id=settings_id,
            template=json.dumps(gen_dict),
            filled_line=line,
            reward=0.0,
            matched=False,
            message_sent=False,
            screenshot_path=shot_name,
            photo_url=getattr(profile, "photo_url", "") or None,
            mode="live",
            gen_settings=json.dumps(gen_dict),
        )
        _reset_pending()
        return 0.0, MatchOutcome(error=detail), line, gen_dict

    if hasattr(platform, "wait_for_new_match"):
        outcome = await platform.wait_for_new_match(
            match_baseline, settings.chadai_match_timeout, profile_name=profile.name
        )
    else:
        outcome = await platform.wait_for_match(settings.chadai_match_timeout, profile_name=profile.name)
    reward = compute_reward(outcome)

    if outcome.matched:
        await _learn_from_match(
            outcome, profile.profile_id, profile.name, profile.age, profile.bio, line, gen_dict, settings_id,
            update_policy=not forced,
        )
    else:
        if not forced:
            settings_policy.update(settings_id, gen, reward, False)
        log_live_trace(
            profile_id=profile.profile_id,
            profile_name=profile.name,
            bio=profile.bio,
            line=line,
            gen_settings=gen_dict,
            reward=reward,
            matched=False,
            message_sent=True,
        )
        _reset_pending()

    save_attempt(
        profile_id=profile.profile_id,
        profile_name=profile.name,
        age=profile.age,
        bio=profile.bio,
        line_id=settings_id,
        template=json.dumps(gen_dict),
        filled_line=line,
        reward=reward,
        matched=outcome.matched,
        message_sent=True,
        got_reply=False,
        screenshot_path=shot_name,
        photo_url=getattr(profile, "photo_url", "") or None,
        mode="live",
        gen_settings=json.dumps(gen_dict),
    )

    await emit(
        "attempt_complete",
        reward=reward,
        matched=outcome.matched,
        match_name=outcome.match_name,
        line=line,
        gen_settings=gen_dict,
    )
    await emit("status", status="MATCHED" if outcome.matched else "SENT")
    await platform.ensure_recs_page(feed)
    await human_delay()
    return reward, outcome, line, gen_dict


class Orchestrator:
    def __init__(self) -> None:
        self.running = False
        self._task: asyncio.Task | None = None

    async def start(self) -> bool:
        from chadai.runtime import SWIPE, agent_state

        if self.running:
            return True
        # Single global owner: refuse to start if the reply agent is running.
        if not agent_state.try_acquire(SWIPE):
            await emit("error", message=f"Cannot start: the {agent_state.owner} agent is already running. Stop it first.")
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
        if hasattr(platform, "close_browser"):
            await platform.close_browser()
        else:
            await close_browser_session()
        agent_state.release(SWIPE)
        await emit("status", status="STOPPED")

    async def _loop(self) -> None:
        from chadai.runtime import SWIPE, agent_state

        feed = app_feed_url()
        try:
            try:
                if hasattr(platform, "ensure_recording"):
                    await platform.ensure_recording()
                await platform.ensure_recs_page(feed)
                await _clear_stuck_match()
                await emit("status", status="RUNNING", app=settings.chadai_app, driver=settings.chadai_driver)
            except FileNotFoundError as e:
                await emit("error", message=str(e))
                self.running = False
                return
            except Exception as e:
                await emit("error", message=str(e))
                self.running = False
                return

            while self.running:
                try:
                    await run_live_attempt()
                except Exception as e:
                    await emit("error", message=str(e))
                    await _clear_stuck_match()
                    await asyncio.sleep(settings.chadai_attempt_interval)
        finally:
            # Always relinquish global ownership when the loop ends (error,
            # stop, or cancellation) so the other agent can run.
            self.running = False
            agent_state.release(SWIPE)


orchestrator = Orchestrator()
