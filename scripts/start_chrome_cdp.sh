#!/usr/bin/env bash
# Launch Chrome with remote debugging so ChadAI connects via CDP (your real login + recording).
# Quit all Chrome windows first, then run this script.
set -euo pipefail
PORT="${CHADAI_CDP_PORT:-9222}"
PROFILE="${CHADAI_CHROME_PROFILE_DIR:-Profile 2}"
CHROME="${CHROME_BIN:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
# Chrome silently drops --remote-debugging-port when the user-data-dir is the
# default ~/Library/Application Support/Google/Chrome ("DevTools remote
# debugging requires a non-default data directory"). Use a dedicated dir and
# populate it with a one-time copy of your real Profile 2 if needed.
DEFAULT_USER_DATA="${CHADAI_CHROME_USER_DATA:-$HOME/.chadai/chrome-cdp}"

if [[ "${DEFAULT_USER_DATA}" == "${HOME}/Library/Application Support/Google/Chrome"* ]]; then
  echo "ERROR: CHADAI_CHROME_USER_DATA points at the default Chrome data dir." >&2
  echo "       Chrome blocks --remote-debugging-port in that directory." >&2
  echo "       Use \$HOME/.chadai/chrome-cdp (or any non-default path) instead." >&2
  exit 1
fi

mkdir -p "${DEFAULT_USER_DATA}"

if [[ ! -d "${DEFAULT_USER_DATA}/${PROFILE}" ]]; then
  SRC="${HOME}/Library/Application Support/Google/Chrome/${PROFILE}"
  if [[ -d "${SRC}" ]]; then
    echo "Seeding ${DEFAULT_USER_DATA}/${PROFILE} from ${SRC}"
    rsync -a --exclude='SingletonLock' --exclude='SingletonSocket' --exclude='lockfile' \
      "${SRC}/" "${DEFAULT_USER_DATA}/${PROFILE}/"
  else
    echo "WARNING: source profile ${SRC} not found; Chrome will create a fresh profile at ${DEFAULT_USER_DATA}/${PROFILE}"
  fi
fi

echo "Starting Chrome debug port ${PORT} profile \"${PROFILE}\""
echo "user-data-dir=${DEFAULT_USER_DATA}"
echo "Then open https://www.match.com/home and start ChadAI API"

exec "$CHROME" \
  --remote-debugging-port="${PORT}" \
  --user-data-dir="${DEFAULT_USER_DATA}" \
  --profile-directory="${PROFILE}" \
  --no-first-run \
  --no-default-browser-check \
  "https://www.match.com/home"
