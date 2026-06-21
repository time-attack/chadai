"""ChadAI self-improving loop — real Match.com, real match/failure detection.

Runs attempts back-to-back against the operator's logged-in Match.com session
(over CDP). Every attempt:
  1. reads the real profile on the current card,
  2. samples generation settings from the self-improving bandit,
  3. generates an opening line with MiniMax,
  4. sends a real Like + message,
  5. detects a REAL match or failure on the live page,
  6. persists the exact pickup line + outcome (SQLite + JSONL traces + win memory),
  7. reinforces the bandit on a match, penalizes/explores on a failure.

Prerequisites:
  - Chrome running with: --remote-debugging-port=9222 and logged into Match.com
    (CHADAI_CDP_URL, default http://127.0.0.1:9222)
  - MINIMAX_API_KEY set (in .env)

Usage:
    python -m chadai.selfplay --attempts 25
    python -m chadai.selfplay            # runs until interrupted (Ctrl-C)
"""

from __future__ import annotations

import argparse
import asyncio
import logging

from chadai.config import settings
from chadai.db import get_stats
from chadai.generation.settings import settings_policy
from chadai.orchestrator import resolve_stuck_match, run_live_attempt

logging.basicConfig(
    level=logging.INFO,
    format="[%(levelname)s] %(asctime)s | %(name)s | %(message)s",
)
logger = logging.getLogger("chadai.selfplay")


def _print_progress(i: int, reward: float, matched: bool, line: str) -> None:
    stats = get_stats()
    best = settings_policy._best.to_dict()
    flag = "MATCH " if matched else "sent  "
    logger.info(
        "#%d %s reward=%.2f | match_rate=%.0f%% (%d/%d) | best=%s/%s | line=%r",
        i,
        flag,
        reward,
        100 * stats["match_rate"],
        stats["total_matches"],
        stats["total_attempts"],
        best.get("style"),
        best.get("opener_type"),
        line[:70],
    )


async def run(attempts: int | None, interval: float) -> None:
    from chadai.runtime import SWIPE, agent_state

    logger.info(
        "ChadAI self-play | app=%s driver=%s cdp=%s | attempts=%s",
        settings.chadai_app,
        settings.chadai_driver,
        settings.chadai_cdp_url,
        attempts if attempts is not None else "infinite",
    )

    # Register as the global driver owner so the dashboard/API see this bot
    # running and can't start a second agent on the same tab. Refuse to start
    # if something already owns it.
    if not agent_state.try_acquire(SWIPE):
        logger.error(
            "Another agent (%s) is already running — refusing to start a second. "
            "Stop it from the dashboard first.",
            agent_state.owner,
        )
        return

    try:
        # Clear any leftover match modal so the card stack is interactive.
        try:
            await resolve_stuck_match()
        except Exception as e:
            logger.warning("stuck-match check failed (continuing): %s", e)

        i = 0
        while attempts is None or i < attempts:
            i += 1
            agent_state.heartbeat(SWIPE)  # keep the global lock fresh
            try:
                reward, outcome, line, _gen = await run_live_attempt()
                _print_progress(i, reward, outcome.matched, line)
            except Exception as e:
                logger.error("attempt #%d failed: %s", i, e)
                try:
                    await resolve_stuck_match()
                except Exception:
                    pass
            await asyncio.sleep(interval)
    finally:
        agent_state.release(SWIPE)

    final = get_stats()
    logger.info(
        "Done. attempts=%d matches=%d match_rate=%.0f%% avg_reward=%.3f",
        final["total_attempts"],
        final["total_matches"],
        100 * final["match_rate"],
        final["avg_reward"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="ChadAI self-improving Match.com loop")
    parser.add_argument(
        "--attempts",
        type=int,
        default=None,
        help="Number of attempts to run (default: run until Ctrl-C).",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=settings.chadai_attempt_interval,
        help="Seconds to wait between attempts.",
    )
    args = parser.parse_args()

    # Translate SIGTERM (what the dashboard Stop button sends) into a clean
    # shutdown so the global lock is released and progress is saved.
    import signal

    def _on_term(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _on_term)

    try:
        asyncio.run(run(args.attempts, args.interval))
    except KeyboardInterrupt:
        logger.info("Interrupted — progress saved (gen_policy.json + chadai.db).")


if __name__ == "__main__":
    main()
