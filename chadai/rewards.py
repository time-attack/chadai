from __future__ import annotations

from chadai.events import MatchOutcome


def compute_reward(outcome: MatchOutcome) -> float:
    if outcome.error:
        return 0.0

    reward = (
        0.5 * float(outcome.matched)
        + 0.2 * float(outcome.message_sent)
        + 0.2 * float(outcome.got_reply)
        + 0.1 * float(outcome.like_completed)
    )
    return min(1.0, max(0.0, reward))
