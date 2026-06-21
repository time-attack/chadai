#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
source .venv/bin/activate
set -a && source .env && set +a

echo "ChadAI — LIVE Tinder only"
echo "Close other Chrome windows if using Default profile."
echo ""
echo "Option A: Uses your Chrome Default profile (Tinder must be logged in)"
echo "Option B: Set CHADAI_CDP_URL=http://localhost:9222 and run start_chrome_debug.sh"
echo ""

uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload &
API_PID=$!

(cd dashboard && npm run dev) &
UI_PID=$!

echo "API:  http://localhost:8000"
echo "UI:   http://localhost:3000"
trap "kill $API_PID $UI_PID 2>/dev/null" EXIT
wait
