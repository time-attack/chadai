#!/usr/bin/env bash
# ChadAI — kill old instances and start a fresh stack:
#   Chrome (CDP) + API + dashboard + bot.
# Run it from your normal terminal:  ./scripts/run.sh
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
mkdir -p logs

echo "==> cleaning up old processes"
pkill -f "uvicorn api.main"     2>/dev/null || true
pkill -f "chadai.selfplay"      2>/dev/null || true
pkill -f "scripts/debug_bot.py" 2>/dev/null || true
pkill -f "debugpy.launcher"     2>/dev/null || true
pkill -f "next-server"          2>/dev/null || true
pkill -f "browser_use.skill_cli" 2>/dev/null || true
ps -Ao pid,command | awk '/remote-debugging-port=9222/ && !/awk/ {print $1}' | xargs -r kill 2>/dev/null || true
sleep 2

# --- env -------------------------------------------------------------------
# Load .env first (MINIMAX_API_KEY, CHADAI_* etc.).
set -a
# shellcheck disable=SC1091
[ -f .env ] && source .env
set +a

# OPENAI_API_KEY lives in your ~/.zshrc, not .env. If this script was launched
# from a context that didn't load it, pull it from a login shell.
if [ -z "${OPENAI_API_KEY:-}" ]; then
  OPENAI_API_KEY="$(/bin/zsh -lc 'printf %s "${OPENAI_API_KEY:-}"' 2>/dev/null || true)"
  export OPENAI_API_KEY
fi

if [ -n "${OPENAI_API_KEY:-}" ]; then
  echo "==> using OpenAI (key found)"
elif [ -n "${MINIMAX_API_KEY:-}" ]; then
  echo "==> using MiniMax (no OPENAI_API_KEY found)"
else
  echo "!! no OPENAI_API_KEY or MINIMAX_API_KEY found — the bot will error" >&2
fi

# shellcheck disable=SC1091
source .venv/bin/activate

# --- Chrome (CDP) ----------------------------------------------------------
echo "==> starting Chrome (CDP) on :9222"
nohup bash scripts/start_chrome_cdp.sh > logs/chrome.log 2>&1 &
for _ in $(seq 1 40); do
  curl -s --max-time 1 -H "Host: localhost" http://127.0.0.1:9222/json/version >/dev/null 2>&1 && break
  sleep 0.5
done

# --- API (FastAPI) ---------------------------------------------------------
echo "==> starting API on :8000"
nohup uvicorn api.main:app --host 127.0.0.1 --port 8000 > logs/api.log 2>&1 &
for _ in $(seq 1 40); do
  curl -s --max-time 1 http://127.0.0.1:8000/api/state >/dev/null 2>&1 && break
  sleep 0.25
done

# --- Dashboard (Next.js) ---------------------------------------------------
echo "==> starting dashboard on :3000"
( cd dashboard && nohup npm run dev > "$ROOT/logs/dashboard.log" 2>&1 & )

# --- Bot (self-improving loop) ---------------------------------------------
echo "==> starting bot"
nohup .venv/bin/python -m chadai.selfplay > logs/bot.log 2>&1 &
sleep 2

echo
echo "============================================"
echo " dashboard : http://localhost:3000"
echo " api       : http://localhost:8000"
echo " bot log   : tail -f logs/bot.log"
echo "============================================"
echo "first bot output:"
sleep 3
tail -n 4 logs/bot.log
