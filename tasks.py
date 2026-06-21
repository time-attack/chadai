"""ChadAI task definitions for HUD eval / RL — REAL live Match.com, no mocks.

Each task runs a genuine attempt on the operator's logged-in Match.com session,
detects a real match/failure, persists the pickup line + outcome, and updates
the self-improving bandit. Serve locally first:

    hud serve env:env
    hud eval tasks.py <model>
"""

from env import env

# Self-improving tasks: force_line=None => ChadAI generates via MiniMax and the
# bandit policy, learning from real matches/failures across runs.
tasks = [env("live-match-pickup-line", force_line=None) for _ in range(20)]

# A short self-improvement batch (visible learning curve in one task).
tasks.append(env("live-match-self-improve", attempts=10))

# Reproducible probe lines (do NOT update the bandit) — useful as A/B baselines
# for what a real match looks like vs. a low-effort opener.
tasks += [
    env("live-match-pickup-line", force_line="Okay your profile actually made me stop scrolling"),
    env("live-match-pickup-line", force_line="hey"),
]

if __name__ == "__main__":
    print(f"ChadAI tasks: {len(tasks)}")
    for t in tasks[:3]:
        print(" -", t)
