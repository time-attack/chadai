# ChadAI 🗿

Dating in SF sucks, no one wants to talk about it though. The competition is immense, the gender 
ratio does not favor men, and on top of that most of us are juggling internships and 
startups. ChadAI automates dating apps for you, but not just by swiping yes on everyone.
It automatically generates clever pickup lines based on the recipient's profile and 
tracks if that pickup line theme was a match or not. The quality of the pickup line
gets logged (match or no match) to train a model using RL to make the perfect pickup lines.

I HIGHLY RECOMMEND watching the demo video at 
https://www.youtube.com/watch?v=1qN_2TeXIIE



> ⚠️ **Disclaimer.** This is a research/hackathon project. Automating dating
> apps violates their Terms of Service, and messaging people without disclosure
> raises real consent and privacy concerns. Don't point it at real people you
> haven't been authorized to contact. No real user data is included in this repo.

MODEL IS LIVE AT https://www.hud.ai/models/2b41661e-ba47-4d5e-8c30-b23029d2d654?tab=overview

---

## How it works

```
recs ─▶ scrape profile ─▶ LLM opener ─▶ send like+msg ─▶ detect real match ─▶ reward
   ▲                                                                            │
   └────────────── bandit updates which style/opener_type wins ◀───────────────┘
```

- **Three platforms, one loop.** Match.com (GraphQL over a logged-in Chrome via
  CDP), Tinder (`api.gotinder.com`, `X-Auth-Token`), Hinge (`prod-api.hingeaws.net`,
  bearer token). A single `messaging` dispatcher routes by `CHADAI_APP`.
- **Real match detection.** Matches come from the platform's own match list /
  GraphQL diff — not page-text guessing.
- **RL.** A multi-armed bandit (`gen_policy.json`) samples generation settings
  (style, opener type, temperature…) and reinforces the ones that convert. A
  second bandit drives conversation replies and learns from replies vs. ghosting.
- **Dashboard.** A Next.js app shows a live activity log and the real DM threads,
  reading the FastAPI backend.

## Stack

- **Backend** — FastAPI + SQLAlchemy (SQLite), Playwright over CDP, async `httpx`.
- **Frontend** — Next.js (App Router), React.
- **LLM** — OpenAI (MiniMax fallback).

## Setup

Requires Python 3.12+, Node 18+, and a Chrome you control.

```bash
# 1. backend
cp .env.example .env        # fill in OPENAI_API_KEY
python -m venv .venv && source .venv/bin/activate
pip install -e .

# 2. start Chrome with remote debugging, logged into your dating app
/Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome \
  --remote-debugging-port=9222 --user-data-dir="$HOME/chadai-chrome"

# 3. run API + dashboard
uvicorn api.main:app --reload                 # http://localhost:8000
cd dashboard && npm install && npm run dev    # http://localhost:3000
```

Open the dashboard and hit **Start the bot**, or run a single pass:

```bash
python -m chadai.selfplay --attempts 1
```

## Layout

```
api/            FastAPI app (state, attempts, dms, conversations, control)
chadai/
  browser/      match_api, tinder_api, hinge_api, recording_runner, messaging
  generation/   opener generation + the settings bandit
  conversation/ reply RL loop (analyzer, reply policy, rewards)
  orchestrator  the swipe→send→detect→reward loop
  db, runtime, config
dashboard/      Next.js landing + live log + real DMs
```

## Config notes

- **Secrets** live in `.env` (gitignored). The Hinge token is read from
  `HINGE_API_TOKEN` only — never committed.
- `CHADAI_REPLY_AUTOSEND=false` keeps replies in preview mode (nothing is sent)
  until you explicitly enable it.
- `chadai.db`, `screenshots/`, and `hud_traces/` hold scraped data and are
  gitignored — they are **not** part of this repo.
