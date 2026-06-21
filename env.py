"""ChadAI HUD Environment — REAL live Match.com self-improving pickup-line RL.

No mocks. Every scenario drives the user's real, logged-in Match.com session
over CDP (Chrome started with --remote-debugging-port=9222), sends a real
like + opening message, **detects a real match or failure**, persists the exact
pickup line + outcome (SQLite + JSONL traces + win memory), and updates the
self-improving bandit policy over generation settings.

Serve locally (recommended for the live flow, no Docker needed):
    hud serve env:env
Run the self-improving eval loop against it:
    hud eval tasks.py <model>
Run the standalone self-play loop (no HUD harness):
    python -m chadai.selfplay --attempts 25

Note: the live scenario needs the operator's real Chrome + Match.com login, so
it is designed to run locally (`hud serve`). A HUD *cloud* deploy (`hud deploy`)
runs in an isolated container that cannot reach the local browser, so the live
path only produces real rewards when served locally.
"""

from __future__ import annotations

import logging
import sys

from dotenv import load_dotenv
from hud import Environment

from chadai.config import app_feed_url
from chadai.config import settings as chadai_settings
from chadai.db import get_stats
from chadai.generation.settings import settings_policy

load_dotenv()

logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="[%(levelname)s] %(asctime)s | %(name)s | %(message)s",
    force=True,
)
logger = logging.getLogger(__name__)

env = Environment(name="chadai")


# --------------------------------------------------------------------------- #
# Real agent-callable tools (backed by the live CDP Match.com session).
# All imports are lazy so the module imports cleanly without a live browser.
# --------------------------------------------------------------------------- #
async def _platform():
    from chadai.browser import recording_runner as platform

    return platform


@env.tool
async def read_current_profile() -> dict:
    """Read the profile currently shown on the live Match.com card (real DOM)."""
    platform = await _platform()
    await platform.ensure_recs_page(app_feed_url())
    profile = await platform.extract_current_profile()
    return profile.to_dict()


@env.tool
async def send_like_with_message(message: str) -> dict:
    """Send a real Like + opening message to the current Match.com profile."""
    platform = await _platform()
    sent, detail = await platform.send_like_with_message(message)
    return {"sent": sent, "detail": detail}


@env.tool
async def detect_match(timeout_seconds: int = 8) -> dict:
    """Poll the live page for a real match confirmation (no simulation)."""
    platform = await _platform()
    outcome = await platform.wait_for_match(timeout_seconds)
    return outcome.to_dict()


@env.tool
async def skip_profile() -> dict:
    """Skip the current profile on the live card stack."""
    platform = await _platform()
    await platform.skip_profile()
    return {"ok": True}


@env.tool
async def list_all_matches() -> dict:
    """Read ALL current matches from Match.com's live GraphQL API (no scraping).

    Returns each match's handle, age, last interaction, and match text, plus
    Match.com's own match counters.
    """
    platform = await _platform()
    matches = await platform.get_all_matches()
    counts = await platform.match_counts()
    return {
        "count": len(matches),
        "counts": counts,
        "matches": [
            {
                "handle": m.get("handle"),
                "age": m.get("age"),
                "userId": m.get("userId"),
                "isMatchActive": m.get("isMatchActive"),
                "isYourTurn": m.get("isYourTurn"),
                "matchText": m.get("matchText"),
                "lastInteractionDt": m.get("lastInteractionDt"),
                "location": (m.get("location") or {}).get("displayName"),
            }
            for m in matches
        ],
    }


@env.tool
async def list_conversations() -> dict:
    """List current matches' conversation threads with interest + ghosting scores.

    Reads each real thread via MutualInboxConversationHistory and scores how
    interested she is and whether we're being ghosted (no simulation).
    """
    platform = await _platform()
    from chadai.conversation.analyzer import analyze

    matches = await platform.get_all_matches()
    out = []
    for m in matches[:25]:
        uid = str(m.get("userId") or m.get("handle") or "")
        if not uid:
            continue
        try:
            convo = await platform.fetch_conversation(uid)
        except Exception:
            continue
        out.append(analyze(convo, m).to_dict())
    out.sort(key=lambda x: x.get("interest", 0), reverse=True)
    return {"count": len(out), "conversations": out}


@env.tool
async def read_conversation(user_id: str) -> dict:
    """Read one real message thread + its interest/ghosting analysis."""
    platform = await _platform()
    from chadai.conversation.analyzer import analyze

    convo = await platform.fetch_conversation(user_id)
    return {"thread": convo, "analysis": analyze(convo).to_dict()}


@env.tool
async def send_reply(user_id: str, message: str) -> dict:
    """Send a real reply into an existing conversation."""
    platform = await _platform()
    ok, detail = await platform.send_message(user_id, message)
    return {"sent": ok, "detail": detail}


@env.tool
async def run_reply_pass(dry_run: bool = True) -> dict:
    """Run one conversation pass: read threads, score interest, reply to whoever
    it's our turn with (and re-engage ghosts), learn from resolved outcomes.
    dry_run=True generates + logs replies without sending."""
    from chadai.conversation.runner import run_reply_pass as _pass

    return await _pass(dry_run=dry_run)


@env.tool
async def policy_stats() -> dict:
    """Self-improvement snapshot: DB match stats + current best generation settings."""
    ranked = sorted(settings_policy._stats.values(), key=lambda s: s.avg_reward, reverse=True)
    return {
        "db": get_stats(),
        "best_settings": settings_policy._best.to_dict(),
        "top_settings": [
            {
                "settings": s.settings.to_dict(),
                "attempts": s.attempts,
                "matches": s.matches,
                "avg_reward": round(s.avg_reward, 3),
            }
            for s in ranked[:5]
        ],
    }


# --------------------------------------------------------------------------- #
# Scenarios — the RL signal. A scenario yields a prompt, the attempt runs, then
# it yields the real reward (0..1). Self-improvement persists across runs via
# gen_policy.json (the bandit) and the SQLite attempt history.
# --------------------------------------------------------------------------- #
@env.template(id="live-match-pickup-line")
async def live_match_pickup_line(force_line: str | None = None):
    """One REAL Match.com attempt: read profile -> generate/send line -> detect
    match or failure -> persist line+outcome -> update self-improving policy.

    Reward = 0.5*matched + 0.2*message_sent + 0.2*got_reply + 0.1*like_completed.
    Pass `force_line` to evaluate a specific line reproducibly (does not update
    the bandit); omit it to let ChadAI self-improve (MiniMax + bandit policy).
    """
    from chadai.orchestrator import run_live_attempt

    mode = "forced line" if (force_line and force_line.strip()) else "self-improving (MiniMax + bandit)"
    prompt = (
        "ChadAI live Match.com attempt.\n"
        f"Mode: {mode}.\n"
        "Goal: send a real Like + opening message to the current profile and earn a real match.\n"
        "The environment reads the live profile, sends the line, then polls the page for a "
        "genuine match/failure. Reward reflects the real outcome."
    )
    _ = yield prompt

    try:
        reward, outcome, line, gen = await run_live_attempt(force_line=force_line)
        logger.info(
            "live-match attempt: reward=%.2f matched=%s line=%r", reward, outcome.matched, line[:80]
        )
    except Exception as e:  # surface failures as zero reward, never crash the harness
        logger.exception("live-match attempt failed")
        reward = 0.0

    yield float(reward)


@env.template(id="live-match-self-improve")
async def live_match_self_improve(attempts: int = 5):
    """Run several real attempts back-to-back so the bandit visibly self-improves.

    Reward = mean real reward across the batch (also the live match rate signal).
    """
    from chadai.orchestrator import run_live_attempt

    prompt = (
        f"ChadAI self-improvement batch: run {attempts} real Match.com attempts. "
        "Each attempt detects a real match/failure, saves the pickup line + outcome, "
        "and reinforces the generation-settings bandit toward higher match rates."
    )
    _ = yield prompt

    rewards: list[float] = []
    for i in range(max(1, attempts)):
        try:
            reward, outcome, line, _gen = await run_live_attempt()
            rewards.append(float(reward))
            logger.info("[%d/%d] reward=%.2f matched=%s", i + 1, attempts, reward, outcome.matched)
        except Exception:
            logger.exception("attempt %d failed", i + 1)
            rewards.append(0.0)

    yield sum(rewards) / len(rewards) if rewards else 0.0


@env.template(id="live-match-reply")
async def live_match_reply(dry_run: bool = True):
    """One REAL conversation pass: read every match's thread, score interest +
    ghosting, reply where it's our turn, re-engage ghosts, and resolve prior
    replies (she replied / ghosted) to reinforce the reply bandit.

    Reward = fraction of touched conversations that got a reply this pass plus
    settled outcomes (real signal from the live threads). dry_run=True previews
    replies without sending.
    """
    from chadai.conversation.runner import run_reply_pass
    from chadai.db import get_conversation_stats

    prompt = (
        "ChadAI conversation pass: read live Match.com threads, score how interested "
        "each match is, text back whoever it's our turn with, re-engage ghosts, and "
        "learn from who replies vs ghosts."
    )
    _ = yield prompt

    try:
        summary = await run_reply_pass(dry_run=dry_run)
        stats = get_conversation_stats()
        touched = max(1, (summary.get("sent", 0) + summary.get("previews", 0) + summary.get("resolved", 0)))
        reward = min(1.0, (summary.get("resolved", 0) * stats.get("reply_rate", 0.0) + summary.get("sent", 0) * 0.2) / touched)
        logger.info("live-match-reply: %s reply_rate=%.2f reward=%.2f", summary, stats.get("reply_rate", 0.0), reward)
    except Exception:
        logger.exception("live-match-reply failed")
        reward = 0.0

    yield float(reward)


if __name__ == "__main__":
    env.run(transport="stdio")
