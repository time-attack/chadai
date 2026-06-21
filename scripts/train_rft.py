"""ChadAI RL post-training — policy-gradient (importance sampling / GRPO) on REAL
Match.com/Tinder reward-labeled trajectories.

Pulls every real attempt (mode='live') with its sent opener and real reward from
chadai.db, formats each as a chat example with the trainable model's own
tokenizer, and runs real forward_backward + optim_step calls through the HUD
training service. Advantages are normalized within GRPO groups, so within each
group the openers that matched get a positive advantage and the ones that failed
get a negative one — the policy is pushed toward what actually earned matches.

Honest scope: this is OFFLINE policy gradient on data we already collected. The
behavior logprobs (q) are proxied with a constant, which makes the importance
ratio fold into the learning rate — i.e. this is reward-weighted policy gradient
(REINFORCE with a group-mean baseline), the offline form of GRPO. It is NOT
on-policy rollout GRPO against the live app (that needs the operator's local
Chrome and is rate-limited, so rollouts can't be generated at training scale).

Run:
    .venv/bin/python scripts/train_rft.py
"""

from __future__ import annotations

import asyncio
import os
import sqlite3

from dotenv import load_dotenv
from transformers import AutoTokenizer

from hud.train import TrainingClient, TrajectoryPayload, TrajectorySample

load_dotenv()

MODEL = os.environ.get("CHADAI_TRAIN_MODEL", "2b41661e-ba47-4d5e-8c30-b23029d2d654")
BASE_TOKENIZER = os.environ.get("CHADAI_BASE_TOKENIZER", "Qwen/Qwen3-8B")
GROUP = int(os.environ.get("CHADAI_RFT_GROUP", "8"))      # GRPO group size
GROUPS_PER_STEP = int(os.environ.get("CHADAI_RFT_GPS", "2"))  # groups per optim step
EPOCHS = int(os.environ.get("CHADAI_RFT_EPOCHS", "1"))
LR = float(os.environ.get("CHADAI_RFT_LR", "1e-5"))
LOSS = os.environ.get("CHADAI_RFT_LOSS", "importance_sampling")
MAX_ROWS = int(os.environ.get("CHADAI_RFT_MAX_ROWS", "256"))
PROXY_LOGPROB = float(os.environ.get("CHADAI_RFT_Q", "-0.5"))

SYSTEM = (
    "You are ChadAI, an expert at writing dating-app opening messages that earn "
    "real matches. Given a profile, write ONE short, specific opener that "
    "references their bio. No greetings-only, no generic lines."
)


def load_dataset() -> list[dict]:
    c = sqlite3.connect("chadai.db")
    rows = c.execute(
        "select app, profile_name, bio, filled_line, reward from attempts "
        "where mode='live' and filled_line is not null and trim(filled_line)!='' "
        "and reward is not null order by created_at desc limit ?",
        (MAX_ROWS,),
    ).fetchall()
    c.close()
    data = [
        {
            "app": app or "the app",
            "name": name or "",
            "bio": (bio or "").strip(),
            "line": line.strip(),
            "reward": float(reward),
        }
        for app, name, bio, line, reward in rows
    ]
    # Interleave by reward so every contiguous GRPO group has advantage variance
    # (a mix of matched winners and failures), not a block of identical rewards.
    data.sort(key=lambda d: d["reward"], reverse=True)
    n = len(data)
    half = (n + 1) // 2
    hi, lo = data[:half], data[half:][::-1]
    interleaved: list[dict] = []
    for i in range(half):
        interleaved.append(hi[i])
        if i < len(lo):
            interleaved.append(lo[i])
    return interleaved


def build_payload(tok, w: dict) -> TrajectoryPayload | None:
    user = f"App: {w['app']}\nName: {w['name']}\nProfile / bio:\n{w['bio'] or '(no bio text)'}"
    msgs_prompt = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
    msgs_full = msgs_prompt + [{"role": "assistant", "content": w["line"]}]

    def render(msgs, add_gen):
        kw = dict(tokenize=False, add_generation_prompt=add_gen)
        try:
            return tok.apply_chat_template(msgs, enable_thinking=False, **kw)
        except TypeError:
            return tok.apply_chat_template(msgs, **kw)

    prompt_str = render(msgs_prompt, True)
    full_str = render(msgs_full, False)
    if not full_str.startswith(prompt_str):
        return None
    output_str = full_str[len(prompt_str):]
    prompt_ids = tok(prompt_str, add_special_tokens=False).input_ids
    output_ids = tok(output_str, add_special_tokens=False).input_ids
    if not output_ids:
        return None
    sample = TrajectorySample(
        prompt_token_ids=prompt_ids,
        output_token_ids=output_ids,
        output_logprobs=[PROXY_LOGPROB] * len(output_ids),  # proxy behavior q
    )
    return TrajectoryPayload(samples=[sample], reward=w["reward"])


async def main() -> None:
    data = load_dataset()
    rewards = [d["reward"] for d in data]
    matched = sum(r >= 0.8 for r in rewards)
    print(
        f"[data] {len(data)} real live attempts | matched(reward>=0.8)={matched} "
        f"| mean_reward={sum(rewards)/len(rewards):.3f}"
    )

    print(f"[tok ] loading tokenizer {BASE_TOKENIZER} ...")
    tok = AutoTokenizer.from_pretrained(BASE_TOKENIZER)
    payloads = [p for d in data if (p := build_payload(tok, d))]
    # drop the tail so the count is a whole number of groups
    usable = (len(payloads) // GROUP) * GROUP
    payloads = payloads[:usable]
    print(f"[data] {len(payloads)} trajectories -> {len(payloads)//GROUP} GRPO groups of {GROUP}")
    if not payloads:
        raise SystemExit("no usable trajectories")

    client = TrainingClient(MODEL)
    print(f"[svc ] loss={LOSS} lr={LR} group_size={GROUP} groups/step={GROUPS_PER_STEP} epochs={EPOCHS}")

    batch_traj = GROUP * GROUPS_PER_STEP
    step = 0
    for epoch in range(EPOCHS):
        for i in range(0, len(payloads), batch_traj):
            batch = payloads[i : i + batch_traj]
            if len(batch) % GROUP != 0:
                break  # keep groups whole
            res = await client.step(
                batch, learning_rate=LR, loss_fn=LOSS, group_size=GROUP
            )
            step += 1
            print(f"[step {step:02d}] epoch={epoch} trajs={len(batch)} checkpoint={res.checkpoint_id}")

    print("\n[done] RL post-training complete. Checkpoint tree:")
    for cp in await client.checkpoints():
        head = "*" if cp.is_active else " "
        print(
            f"  {head} {cp.id}  datums={cp.num_datums}  mean_reward={cp.mean_reward}  "
            f"loss={cp.metrics.get('loss:sum', cp.metrics.get('loss','?'))}"
        )
    print(f"\nServe / sample the trained model via gateway slug: chadai-rizz-rl")
    print("Inspect tree:  .venv/bin/hud models checkpoints chadai-rizz-rl")


if __name__ == "__main__":
    asyncio.run(main())
