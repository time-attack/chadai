from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path

from chadai.browser import match_api
from chadai.browser.cdp_client import close as close_cdp
from chadai.browser.cdp_client import evaluate, get_match_page
from chadai.browser.console_replay import load_recording, summary
from chadai.config import settings
from chadai.events import MatchOutcome, ProfileContext

logger = logging.getLogger(__name__)

RECORDINGS_DIR = Path(__file__).resolve().parents[2] / "scripts" / "recordings"
RECORDER_PATH = Path(__file__).resolve().parents[2] / "scripts" / "match_console_recorder.js"

CAPTURE_PROFILE_JS = """
() => {
  const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
  const body = document.body.innerText || '';
  let name = '';
  const handle = document.querySelector("[data-testid='profile-card-handle']");
  if (handle) name = norm(handle.textContent);
  if (!name) {
    const userEl = [...document.querySelectorAll('[aria-label]')]
      .find(e => /^User:\\s*/i.test(e.getAttribute('aria-label') || ''));
    if (userEl) name = userEl.getAttribute('aria-label').replace(/^User:\\s*/i, '').trim().split(',')[0].trim();
  }
  if (!name) {
    const m = body.match(/Send a like to ([^!\\n]+)!/i);
    if (m) name = m[1].trim();
  }
  let age = '', location = '';
  const ageLoc = body.match(/(\\d{1,2})\\s*•\\s*([^\\n]+)/);
  if (ageLoc) { age = ageLoc[1]; location = ageLoc[2].trim(); }
  const lines = body.split('\\n').map(l => l.trim()).filter(Boolean);
  const sendIdx = lines.findIndex(l => /Send a like to/i.test(l));
  const nameIdx = lines.findIndex(l => l === name);
  const start = nameIdx >= 0 ? nameIdx + 1 : 0;
  const end = sendIdx > 0 ? sendIdx : start + 15;
  const skip = new Set(['Like','Super Like','Skip','Recently Active','Go to my preferences']);
  // Match.com injects UI hints (e.g. the Rewind/undo tooltip) into the profile
  // column; drop them so they never reach the bio or the model.
  const isUiNoise = l => /rewind is unavailable|^rewind\b|pass on a profile/i.test(l);
  const bioLines = lines.slice(start, end).filter(l => !skip.has(l) && !isUiNoise(l) && l.length > 2 && l !== name);
  const cleanBody = body.split('\\n').filter(l => !isUiNoise(l.trim())).join('\\n');
  // Her real profile photo: Match serves these off its photo CDN (czno.com /
  // mtch.com). Grab the first such image (the big card photo) so we can show the
  // real face in the logs instead of a stock/placeholder.
  let photo = '';
  const photoEl = document.querySelector("img.match-theming-q6fy78")
    || [...document.querySelectorAll('img')].find(i => /czno\\.com|mtch\\.com|pictures-/.test(i.currentSrc || i.src || ''));
  if (photoEl) photo = (photoEl.currentSrc || photoEl.src || '').slice(0, 500);
  return {
    name, age, location, photo,
    bio: bioLines.join(' | '),
    hasCard: /Send a like to/i.test(body),
    bodyPreview: cleanBody.slice(0, 4000),
    images: [...document.querySelectorAll('img')].slice(0, 20).map(img => ({
      src: (img.currentSrc || img.src || '').slice(0, 400),
      alt: img.alt || ''
    }))
  };
}
"""

# Combined Like -> type message -> Send, in one shot. Uses real mouse event
# sequences (mouseover/enter/down/up/click) so Match registers the click, the
# #recommended-message-box element for typing, and char-by-char keyboard events
# at ~40 wpm. Based on the proven console script.
LIKE_TYPE_SEND_JS = r"""
async ({ message, charDelay, settleMs }) => {
  const wait = (ms) => new Promise(r => setTimeout(r, ms));
  charDelay = charDelay == null ? 4 : charDelay;
  settleMs = settleMs == null ? 120 : settleMs;
  const tap = (ms) => Math.min(ms, settleMs);

  function mouseClick(el) {
    const rect = el.getBoundingClientRect();
    const x = rect.left + rect.width / 2;
    const y = rect.top + rect.height / 2;
    const opts = { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0, buttons: 1 };
    el.dispatchEvent(new MouseEvent("mouseover", opts));
    el.dispatchEvent(new MouseEvent("mouseenter", opts));
    el.dispatchEvent(new MouseEvent("mousedown", opts));
    el.dispatchEvent(new MouseEvent("mouseup", opts));
    el.dispatchEvent(new MouseEvent("click", opts));
  }

  function findButtonByText(text, exclude) {
    return Array.from(document.querySelectorAll('button[role="button"]')).find((btn) => {
      const t = btn.textContent.trim();
      return (t === text || t.endsWith(text)) && (!exclude || !t.includes(exclude));
    });
  }

  const msg = String(message).slice(0, 500);

  // STEP 1: click the regular Like (never Super Like)
  const likeButton = findButtonByText("Like", "Super");
  if (!likeButton) return JSON.stringify({ ok: false, error: "Like button not found" });
  await wait(tap(20));
  mouseClick(likeButton);

  // STEP 2: wait for the message modal, then type the message
  await wait(settleMs);
  const findBox = () => document.querySelector("#recommended-message-box")
    || document.querySelector('textarea, input[type=text][placeholder*="message" i], input[aria-label*="message" i], textarea[aria-label*="message" i]');
  let box = findBox();
  for (let i = 0; i < 24 && !box; i++) { await wait(60); box = findBox(); }
  if (!box) return JSON.stringify({ ok: false, error: "Message box not found" });

  box.focus();
  await wait(tap(20));
  if (charDelay <= 0) {
    // Instant: drop the whole message in one shot (matches the console script).
    document.execCommand("insertText", false, msg);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    box.dispatchEvent(new Event("change", { bubbles: true }));
  } else {
    // Human-like: type char-by-char with per-char delay.
    for (const char of msg) {
      document.execCommand("insertText", false, char);
      for (const type of ["keydown", "keypress", "keyup"]) {
        box.dispatchEvent(new KeyboardEvent(type, {
          key: char,
          code: "Key" + char.toUpperCase(),
          charCode: char.charCodeAt(0),
          keyCode: char.charCodeAt(0),
          which: char.charCodeAt(0),
          bubbles: true,
          cancelable: true,
        }));
      }
      await wait(charDelay);
    }
  }

  // STEP 3: brief pause, then click Send
  await wait(tap(80));
  const sendButton = findButtonByText("Send");
  if (!sendButton) return JSON.stringify({ ok: false, error: "Send button not found", typed: msg });
  await wait(tap(20));
  mouseClick(sendButton);
  return JSON.stringify({ ok: true, message: msg, typedChars: msg.length });
}
"""

REPLAY_STEPS_JS = """
async ({ steps, message, delayMs }) => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
  const isSuper = el => /super like/i.test(((el?.innerText||'')+' '+(el?.getAttribute('aria-label')||'')).toLowerCase());

  const findByDescriptor = desc => {
    if (!desc?.selectors) return null;
    for (const s of desc.selectors) {
      try {
        if (s.type === 'css') { const el = document.querySelector(s.value); if (el) return el; }
        if (s.type === 'aria') {
          const el = [...document.querySelectorAll('[aria-label]')]
            .find(e => norm(e.getAttribute('aria-label')) === norm(s.value));
          if (el) return el;
        }
        if (s.type === 'placeholder') {
          const el = document.querySelector(`[placeholder="${s.value}"]`);
          if (el) return el;
        }
        if (s.type === 'text') {
          const el = [...document.querySelectorAll(s.tag || 'button,a,[role=button]')]
            .find(e => norm(e.innerText) === norm(s.value));
          if (el) return el;
        }
        if (s.type === 'xpath') {
          const r = document.evaluate(s.value, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null);
          if (r.singleNodeValue) return r.singleNodeValue;
        }
      } catch (_) {}
    }
    return null;
  };

  const findRegularLike = () => {
    const buttons = [...document.querySelectorAll('button,[role=button]')];
    const skipIdx = buttons.findIndex(b => /^skip$/i.test(norm(b.innerText)));
    if (skipIdx > 0) {
      for (let i = skipIdx - 1; i >= Math.max(0, skipIdx - 4); i--) {
        const b = buttons[i];
        if (isSuper(b)) continue;
        const t = norm(b.innerText);
        if (/send a like/i.test(t) || t === 'Like') return b;
      }
    }
    return buttons.find(b => {
      if (isSuper(b)) return false;
      const t = norm(b.innerText).replace(/\\n/g, ' ');
      return /^send a like to .+!?\\s*like$/i.test(t) || t === 'Like';
    });
  };

  const results = [];
  for (const step of steps) {
    if (['snapshot','mark','meta'].includes(step.type)) continue;
    if (step.warning === 'SUPER_LIKE_CLICKED') continue;
    await sleep(delayMs);

    if (step.type === 'wait') { await sleep(step.ms || 1000); results.push({ ok: true, type: 'wait' }); continue; }

    if (step.type === 'click') {
      if (isSuper({ innerText: step.label, getAttribute: () => step.target?.aria || '' })) {
        results.push({ ok: false, skip: 'super_like' });
        continue;
      }
      let el = findByDescriptor(step.target);
      if (!el && /like/i.test(step.label || '')) el = findRegularLike();
      if (!el) { results.push({ ok: false, type: 'click', error: 'not found', label: step.label }); continue; }
      if (isSuper(el)) { results.push({ ok: false, type: 'click', error: 'super_like_blocked' }); continue; }
      el.scrollIntoView({ block: 'center' });
      el.click();
      results.push({ ok: true, type: 'click', label: step.label });
      continue;
    }

    if (step.type === 'input') {
      let el = findByDescriptor(step.target);
      if (!el) el = document.querySelector('textarea, input[type=text], [contenteditable=true]');
      if (!el) { results.push({ ok: false, type: 'input', error: 'field not found' }); continue; }
      const msg = message || step.value || '';
      el.focus();
      if (el.isContentEditable) el.innerText = msg;
      else {
        const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set
          || Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
        if (setter) setter.call(el, msg); else el.value = msg;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
      }
      results.push({ ok: true, type: 'input', len: msg.length });
      continue;
    }

    if (step.type === 'keydown' && step.key === 'Enter') {
      const el = document.activeElement;
      if (el) el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
      results.push({ ok: true, type: 'keydown' });
    }
  }
  return results;
}
"""

DETECT_MATCH_JS = """
() => {
  const body = document.body.innerText || '';
  // Only the genuine match-modal strings. "start a conversation" was here too,
  // but it's persistent Tinder UI chrome on every card, so it false-fired a
  // match on the current (often junk, e.g. BOOST) profile. Removed.
  const matched = /it's a match|you matched with|you got a match|new match!/i.test(body);
  const nameMatch = body.match(/You matched with ([^\\n.!]+)/i);
  const matchName = nameMatch ? nameMatch[1].trim() : '';
  // Never count a UI element as a person.
  const JUNK = /^(BOOST|EXPLORE|MATCHES|MESSAGES|UNKNOWN|SUPER LIKE|SKIP|LIKE)$/i;
  return { matched: matched && !JUNK.test(matchName), matchName };
}
"""

_recording: dict | None = None

# Match.com UI hints that get scraped into profile text but aren't part of the
# person's profile. Stripped from every model-facing field so the AI never sees
# (or "thinks about") them — e.g. the Rewind/undo tooltip.
_UI_NOISE_RE = re.compile(
    r"(?im)^\s*(?:rewind is unavailable[^\n|]*|rewind\b[^\n|]*|[^\n|]*pass on a profile[^\n|]*)\s*$"
)


def _scrub_ui_noise(text: str) -> str:
    """Remove Match UI hints (Rewind, etc.) from scraped profile text, whether
    the lines are newline- or ' | '-separated."""
    if not text:
        return text
    # Handle both real newlines and the ' | ' bio separator uniformly.
    segments = re.split(r"\n|\s*\|\s*", text)
    kept = [s for s in segments if s.strip() and not _UI_NOISE_RE.match(s)]
    sep = " | " if " | " in text else "\n"
    return sep.join(kept)


def save_recording(payload: dict, name: str = "match-flow") -> Path:
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    path = RECORDINGS_DIR / f"{name}.json"
    path.write_text(json.dumps(payload, indent=2))
    global _recording
    _recording = payload
    logger.info("Saved recording %s (%s steps)", path, len(payload.get("steps", [])))
    return path


def get_recording() -> dict:
    global _recording
    if _recording:
        return _recording
    loaded = load_recording()
    if not loaded:
        raise FileNotFoundError(
            "No recording at scripts/recordings/match-flow.json — "
            "export from console or POST /api/recording"
        )
    _recording = loaded
    return _recording


async def pull_recording_from_browser() -> dict | None:
    page = await get_match_page()
    raw = await evaluate(page, "() => localStorage.getItem('chadai_match_recording_v2')")
    if not raw:
        return None
    payload = json.loads(raw)
    save_recording(payload)
    return payload


async def ensure_recording() -> dict:
    try:
        return get_recording()
    except FileNotFoundError:
        pulled = await pull_recording_from_browser()
        if pulled:
            return pulled
        raise


def action_steps(recording: dict) -> list[dict]:
    """Replayable steps only — skip super like mistakes."""
    out = []
    for s in recording.get("steps", []):
        if s.get("type") in ("meta",):
            continue
        if s.get("warning") == "SUPER_LIKE_CLICKED":
            continue
        if s.get("type") == "click" and "super like" in (s.get("label") or "").lower():
            continue
        out.append(s)
    return out


def profile_from_snapshot(recording: dict) -> ProfileContext | None:
    for snap in reversed(recording.get("snapshots") or []):
        p = snap.get("profile") or {}
        if p.get("name"):
            return ProfileContext(
                profile_id=f"{p['name']}-{p.get('age','')}".replace(" ", "-"),
                name=p["name"],
                age=p.get("age", ""),
                bio=_scrub_ui_noise(p.get("bio") or p.get("cardText", "")[:2000]),
                app="match",
                raw_text=_scrub_ui_noise(p.get("cardText", "")[:3000]),
            )
    return None


async def extract_current_profile() -> ProfileContext:
    page = await get_match_page()
    data = await evaluate(page, CAPTURE_PROFILE_JS)
    if isinstance(data, dict) and data.get("name"):
        name = data["name"]
        age = data.get("age", "")
        bio = data.get("bio", "")
        if data.get("location"):
            bio = f"{data['location']} | {bio}" if bio else data["location"]
        return ProfileContext(
            profile_id=f"{name}-{age}".replace(" ", "-"),
            name=name,
            age=age,
            bio=_scrub_ui_noise(bio),
            app="match",
            raw_text=_scrub_ui_noise(data.get("bodyPreview", "")[:3000]),
            photo_url=data.get("photo", "") or "",
        )
    try:
        snap = profile_from_snapshot(get_recording())
        if snap:
            return snap
    except FileNotFoundError:
        pass
    return ProfileContext(profile_id="unknown", name="Unknown", bio="", app="match")


async def profile_available() -> bool:
    page = await get_match_page()
    data = await evaluate(page, CAPTURE_PROFILE_JS)
    return isinstance(data, dict) and data.get("hasCard") and bool(data.get("name"))


async def send_like_with_message(message: str) -> tuple[bool, str]:
    # One combined call: click Like, type the message into
    # #recommended-message-box at ~40 wpm, then click Send. Passing `message`
    # as a native Playwright arg avoids any JS string-escaping issues.
    page = await get_match_page()
    if "match.com/home" not in page.url:
        await page.goto(settings.match_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(400)

    from chadai.config import scale_pause, typing_char_delay_ms

    arg = {
        "message": message,
        "charDelay": typing_char_delay_ms(),  # 0 at max speed -> instant insert
        "settleMs": int(round(scale_pause(0.12) * 1000)) or 1,  # modal-settle wait
    }
    raw = await evaluate(page, LIKE_TYPE_SEND_JS.strip(), arg)
    try:
        result = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, json.JSONDecodeError):
        result = None

    if isinstance(result, dict):
        logger.info("Like+type+send: %s", {k: v for k, v in result.items() if k != "message"})
    else:
        logger.info("Like+type+send raw: %s", raw)

    if isinstance(result, dict) and result.get("ok"):
        return True, message
    err = result.get("error", str(result)) if isinstance(result, dict) else str(result)
    return False, err


async def wait_for_match(timeout: int = 15, profile_name: str = "") -> MatchOutcome:
    import asyncio
    import time

    page = await get_match_page()
    deadline = time.monotonic() + min(timeout, 12)
    while time.monotonic() < deadline:
        data = await evaluate(page, DETECT_MATCH_JS)
        if isinstance(data, dict) and data.get("matched"):
            return MatchOutcome(
                matched=True,
                message_sent=True,
                like_completed=True,
                match_name=data.get("matchName") or profile_name,
            )
        await asyncio.sleep(0.5)
    return MatchOutcome(message_sent=True, like_completed=True)


async def screenshot_b64() -> str | None:
    """Fast screenshot of the live match page via CDP (no second browser)."""
    import base64

    try:
        page = await get_match_page()
        data = await page.screenshot(type="jpeg", quality=45, timeout=5000)
        return base64.b64encode(data).decode()
    except Exception as e:
        logger.warning("cdp screenshot failed: %s", e)
        return None


async def get_all_matches() -> list[dict]:
    """Read the full mutual-matches list via Match.com's GraphQL API (no scraping)."""
    page = await get_match_page()
    return await match_api.fetch_matches(page)


async def match_counts() -> dict:
    """Match.com's own connection/match counters via GraphQL."""
    page = await get_match_page()
    return await match_api.fetch_match_counts(page)


async def fetch_conversation(user_id: str) -> dict:
    """Read the live message thread with one match (real messages, read receipts)."""
    page = await get_match_page()
    return await match_api.fetch_conversation(page, user_id)


async def send_message(recipient_user_id: str, content: str) -> tuple[bool, str]:
    """Send a real reply into an existing conversation."""
    page = await get_match_page()
    if "match.com" not in page.url:
        await page.goto(settings.match_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(400)
    return await match_api.send_message(page, recipient_user_id, content)


async def snapshot_match_ids() -> set[str]:
    """Identities of current matches — baseline for detecting a NEW match."""
    page = await get_match_page()
    return await match_api.snapshot_match_ids(page)


async def wait_for_new_match(baseline: set[str], timeout: int = 15, profile_name: str = "") -> MatchOutcome:
    """Poll the live matches API until a match not in `baseline` appears.

    This is the authoritative match signal: a new entry in mutualInbox.matches
    is a real, mutual match (more reliable than reading the match modal/DOM).
    """
    import asyncio
    import time

    from chadai.config import match_poll_interval, speed

    page = await get_match_page()
    # At high speed don't sit on the floor waiting for a match that usually isn't
    # there — poll briefly and move on.
    floor = 2 if speed() < 0.5 else 0
    deadline = time.monotonic() + max(floor, timeout)
    poll = match_poll_interval()
    while time.monotonic() < deadline:
        try:
            new = await match_api.find_new_matches(page, baseline)
        except Exception as e:
            logger.warning("wait_for_new_match poll failed: %s", e)
            new = []
        if new:
            m = new[0]
            logger.info("NEW MATCH via API: %s", m.get("handle"))
            return MatchOutcome(
                matched=True,
                message_sent=True,
                like_completed=True,
                match_name=m.get("handle") or profile_name,
            )
        await asyncio.sleep(poll)
    # Fall back to DOM modal detection in case the API lagged (skip when fast —
    # the API poll above is authoritative and this just adds latency).
    if speed() < 0.7:
        dom = await wait_for_match(2, profile_name=profile_name)
        if dom.matched:
            return dom
    return MatchOutcome(message_sent=True, like_completed=True)


async def ensure_recs_page(url: str | None = None) -> None:
    page = await get_match_page()
    target = url or settings.match_url
    if "/home" not in page.url:
        await page.goto(target, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(400)


async def skip_profile() -> None:
    page = await get_match_page()
    await evaluate(
        page,
        """() => {
          const skip = [...document.querySelectorAll('button,[role=button]')]
            .find(b => /^skip$/i.test((b.innerText||'').trim()));
          if (skip) skip.click();
        }""",
    )


async def handle_stuck_match_screen(pending_name: str = "") -> MatchOutcome | None:
    page = await get_match_page()
    data = await evaluate(page, DETECT_MATCH_JS)
    if not isinstance(data, dict) or not data.get("matched"):
        return None
    return MatchOutcome(
        matched=True,
        message_sent=True,
        like_completed=True,
        match_name=data.get("matchName") or pending_name,
    )


async def dismiss_match_and_continue() -> bool:
    await ensure_recs_page()
    return True


async def close_browser() -> None:
    await close_cdp()


def recording_info() -> dict:
    try:
        return summary(get_recording())
    except FileNotFoundError:
        return {"error": "no recording"}
