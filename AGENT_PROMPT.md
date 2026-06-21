# ChadAI — Agent Prompt (Live, Self-Improving Match.com RL Environment)

Use this as the task prompt for a coding agent (Cursor background agent, cloud
agent, etc.). It is self-contained: it states the goal, the hard constraints,
the file map, the exact work, and the acceptance criteria so the work gets
done end-to-end with **no mocks**.

---

## Mission

Make ChadAI a **real, self-improving HUD environment** for Match.com:

1. The HUD environment must drive the operator's **real, logged-in Match.com**
   session (no mock pages, no simulated outcomes).
2. A **self-improving algorithm** must run attempts automatically and
   **detect real matches and real failures** from the live page.
3. Every attempt must **persist the exact pickup line that was sent** plus the
   full outcome (matched / message_sent / got_reply / like_completed, reward,
   profile, generation settings).
4. The environment must be **served/deployed** and runnable via the HUD CLI.

## Hard constraints (do not violate)

- **No mocks.** Do not use `mock_outcome_from_line`, keyword-simulated matches,
  the `mock/tinder_clone.html` page, or `profile_from_mock_seed` for rewards.
  Rewards come only from the live DOM match detection.
- **Real match detection only:** use `recording_runner.wait_for_match` /
  `DETECT_MATCH_JS` against the live page.
- **Self-improvement must persist** across runs (`gen_policy.json` bandit +
  `chadai.db` history). A match reinforces the winning settings; a failure
  updates/explores.
- **Never** weaken safety: keep "Like" (not "Super Like"), respect
  `chadai_max_swipes_per_hour`, and keep `browser_use_allowed_domains`.
- Cloud reality: a HUD **cloud** deploy runs in an isolated container that
  cannot reach the operator's local Chrome, so the live reward path only works
  when **served locally** (`hud serve`). Keep this honest — do not fake live
  rewards in the cloud.

## Architecture (already wired — verify, don't rebuild)

- `chadai/orchestrator.py::run_live_attempt(force_line=None)` is the canonical
  REAL attempt: read live profile → sample bandit settings → MiniMax line →
  send real Like+message → `wait_for_match` (real detection) → `compute_reward`
  → persist (`save_attempt`, `log_live_trace`, `memory.record_win`) → update
  `settings_policy`. `force_line` is for reproducible eval and must NOT update
  the bandit.
- `chadai/browser/recording_runner.py` — live CDP Match.com adapter
  (`extract_current_profile`, `send_like_with_message`, `wait_for_match`,
  `skip_profile`, `handle_stuck_match_screen`).
- `chadai/generation/settings.py::settings_policy` — the self-improving bandit
  over generation settings (persisted to `gen_policy.json`).
- `chadai/db.py` — SQLite `attempts` table (the per-line outcome log).
- `chadai/hud/rl_logger.py` + `chadai/memory/wins.py` — JSONL traces + win memory.
- `env.py` — HUD `Environment(name="chadai")` exposing:
  - tools: `read_current_profile`, `send_like_with_message`, `detect_match`,
    `skip_profile`, `policy_stats`.
  - scenarios: `live-match-pickup-line(force_line=None)` and
    `live-match-self-improve(attempts=5)`.
- `tasks.py` — real eval taskset (self-improving runs + reproducible probes).
- `chadai/selfplay.py` — standalone continuous self-improving loop CLI.

## Tasks to complete / verify

1. **Imports clean:** `python -c "import env, tasks, chadai.selfplay"` succeeds.
2. **Scenarios real:** confirm `env.py` has no mock reward paths; rewards trace
   back to `wait_for_match`.
3. **Persistence:** after an attempt, a new row exists in `chadai.db` with the
   sent `filled_line`, and a line is appended to `hud_traces/live_traces.jsonl`.
   A match appends to `hud_traces/hud_match_wins.jsonl` and updates
   `gen_policy.json` (`best` changes / `matches` increments).
4. **Self-improvement:** over N attempts the bandit shifts toward higher-reward
   settings; `policy_stats` tool reflects it.
5. **Serve:** `hud serve env:env` boots and lists the scenarios + tools.
6. **Eval:** `hud eval tasks.py <model>` runs and returns real rewards.

## How to run (operator prerequisites)

```bash
# 1. Start Chrome with remote debugging, logged into Match.com:
/Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome \
  --remote-debugging-port=9222 --profile-directory="Profile 2"
# (open https://www.match.com/home and confirm the card stack is visible)

# 2. Ensure .env has MINIMAX_API_KEY (+ HUD_API_KEY for the platform).

# 3a. Continuous self-improving loop (no HUD harness):
.venv/bin/python -m chadai.selfplay --attempts 25

# 3b. Serve as a HUD environment (uses the project venv, not the global hud):
.venv/bin/hud serve env:env
# then, in another shell:
.venv/bin/hud eval tasks.py <model>
```

## Acceptance criteria

- [ ] No mock rewards anywhere in the live path.
- [ ] Real matches AND failures detected from the live DOM.
- [ ] Each sent pickup line + outcome persisted to SQLite + JSONL.
- [ ] Bandit self-improves and persists across runs.
- [ ] `hud serve` boots; `hud eval tasks.py <model>` returns real rewards.
- [ ] Cloud-vs-local reality documented, not faked.
