#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source .venv/bin/activate
export $(grep -v '^#' .env | xargs)
echo "ChadAI Chrome debug — close other Chrome windows first"
/Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome \
  --remote-debugging-port=9222 \
  --user-data-dir="${HOME}/Library/Application Support/Google/Chrome" \
  --no-first-run \
  --no-default-browser-check
