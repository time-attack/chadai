"""Reward for a reply turn.

A reply's reward is mostly *delayed*: we only know if it worked on a later pass,
when we re-read the thread and see whether she replied, whether her interest rose,
or whether she ghosted. `resolve_reply_reward` computes that outcome reward.
"""

from __future__ import annotations

from chadai.conversation.analyzer import InterestSignal


def send_reward() -> float:
    """Tiny immediate credit just for successfully sending a real reply."""
    return 0.1


def resolve_reply_reward(
    *,
    interest_before: float,
    her_msgs_before: int,
    new_sig: InterestSignal,
) -> tuple[float, bool, bool]:
    """Outcome reward once the thread has advanced. Returns (reward, got_reply, ghosted).

    reward in [0, 1]:
      - she replied               -> strong positive, plus interest delta
      - interest rose w/o reply   -> mild positive
      - she ghosted (read, stale) -> 0
    """
    got_reply = new_sig.her_msgs > her_msgs_before
    ghosted = new_sig.status in ("ghosted", "dead")
    delta = new_sig.interest - interest_before

    if got_reply:
        reward = 0.6 + 0.4 * max(0.0, min(1.0, delta + 0.25))
    elif ghosted:
        reward = 0.0
    else:
        # No reply yet, not ghosted: lean on interest movement.
        reward = max(0.0, 0.3 + 0.5 * delta)

    return max(0.0, min(1.0, reward)), got_reply, ghosted
