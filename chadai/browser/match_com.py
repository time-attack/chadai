from __future__ import annotations

import asyncio
import json
import re

from chadai.browser.driver import eval_js, navigate, parse_json_result
from chadai.events import MatchOutcome, ProfileContext

MATCH_HOME = "https://www.match.com/home"

DISMISS_OVERLAYS_JS = """
(() => {
  const click = el => { el.click(); return true; };
  const allow = [...document.querySelectorAll('button,[role=button]')]
    .find(b => /^allow all$/i.test((b.innerText||'').trim()));
  if (allow) return JSON.stringify({ ok: true, action: 'cookies' });
  const close = [...document.querySelectorAll('button,[role=button]')]
    .find(b => /close dialog|close preference/i.test((b.getAttribute('aria-label')||b.innerText||'')));
  if (close) { click(close); return JSON.stringify({ ok: true, action: 'close_dialog' }); }
  return JSON.stringify({ ok: false });
})()
"""

EXTRACT_PROFILE_JS = """
(() => {
  const body = document.body.innerText || '';
  let name = '';
  const userEl = [...document.querySelectorAll('[aria-label]')]
    .find(e => /^User:\\s*/i.test(e.getAttribute('aria-label') || ''));
  if (userEl) name = userEl.getAttribute('aria-label').replace(/^User:\\s*/i, '').trim().split(',')[0].trim();
  if (!name) {
    const m = body.match(/Send a like to ([^!\\n]+)!/i);
    if (m) name = m[1].trim();
  }
  if (!name) {
    const lines = body.split('\\n').map(l => l.trim()).filter(Boolean);
    const sendIdx = lines.findIndex(l => /Send a like to/i.test(l));
    for (let i = sendIdx - 1; i >= Math.max(0, sendIdx - 8); i--) {
      if (/^[A-Za-z][A-Za-z' -]{1,25}$/.test(lines[i])) { name = lines[i]; break; }
    }
  }
  let age = '', location = '';
  const ageLoc = body.match(/(\\d{1,2})\\s*•\\s*([^\\n]+)/);
  if (ageLoc) { age = ageLoc[1]; location = ageLoc[2].trim(); }

  const skip = new Set(['Like','Super Like','Skip','Send a like','Browse Recommended Profiles']);
  const lines = body.split('\\n').map(l => l.trim()).filter(Boolean);
  const start = lines.findIndex(l => l === name || l.startsWith(name + ','));
  const end = lines.findIndex(l => /Send a like to/i.test(l));
  const detail = lines.slice(start >= 0 ? start + 1 : 0, end > 0 ? end : start + 12)
    .filter(l => !skip.has(l) && l.length > 2 && l.length < 200);

  return JSON.stringify({
    name,
    age,
    location,
    bio: detail.join(' | '),
    raw: detail.slice(0, 20),
    hasCard: /Send a like to/i.test(body)
  });
})()
"""

CLICK_REGULAR_LIKE_JS = """
(() => {
  const isSuper = (el) => {
    const blob = ((el.innerText || '') + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('title') || '')).toLowerCase();
    return blob.includes('super like') || blob.includes('superlike');
  };
  const norm = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const buttons = [...document.querySelectorAll('button, [role=button]')];

  let like = null;

  const skipIdx = buttons.findIndex(b => /^skip$/i.test(norm(b.innerText)));
  if (skipIdx > 0) {
    for (let i = skipIdx - 1; i >= Math.max(0, skipIdx - 4); i--) {
      const b = buttons[i];
      if (isSuper(b)) continue;
      const t = norm(b.innerText);
      if (/send a like/i.test(t) || t === 'Like' || /^like$/i.test(t)) {
        like = b;
        break;
      }
    }
  }

  if (!like) {
    like = buttons.find(b => {
      if (isSuper(b)) return false;
      const t = norm(b.innerText);
      const a = norm(b.getAttribute('aria-label'));
      if (/super/i.test(t) || /super/i.test(a)) return false;
      if (/^send a like to .+!\\s*like$/i.test(t.replace(/\\n/g, ' '))) return true;
      if (t === 'Like' || a === 'Like') return true;
      return false;
    });
  }

  if (!like) {
    const hints = buttons
      .map(b => ({ t: norm(b.innerText).slice(0, 60), a: norm(b.getAttribute('aria-label')).slice(0, 40), super: isSuper(b) }))
      .filter(x => /like|skip|send/i.test(x.t + x.a))
      .slice(0, 10);
    return JSON.stringify({ ok: false, error: 'Regular Like button not found', hints });
  }

  like.scrollIntoView({ block: 'center' });
  like.click();
  return JSON.stringify({ ok: true, action: 'regular_like', label: norm(like.innerText).slice(0, 80), superLikeAvoided: true });
})()
"""

# Type the message into the Like-modal message field at ~40 wpm (250ms/char)
# with +/-60ms jitter, then wait 500ms and click Send. Modeled on the
# recorder's typeText helper at scripts/match_console_recorder.js.
SEND_LIKE_MESSAGE_JS = r"""
async (message) => {
  const msg = String(message).slice(0, 500);
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const findField = () => document.querySelector(
    'textarea, input[type=text][placeholder*="message" i], input[aria-label*="message" i], textarea[aria-label*="message" i]'
  );

  // The Like modal animates in after the Like click; poll for the message
  // field for up to ~6s before giving up.
  let ta = findField();
  for (let i = 0; i < 12 && !ta; i++) {
    await sleep(500);
    ta = findField();
  }
  if (!ta) return JSON.stringify({ ok: false, error: 'Message field not found' });

  ta.focus();
  ta.click();

  const setNativeValue = (element, value) => {
    const proto = Object.getPrototypeOf(element);
    const setter = Object.getOwnPropertyDescriptor(proto, "value") && Object.getOwnPropertyDescriptor(proto, "value").set;
    setter ? setter.call(element, value) : (element.value = value);
  };

  setNativeValue(ta, "");
  ta.dispatchEvent(new Event("input", { bubbles: true }));

  const baseDelay = 250;
  const jitter = 60;
  for (let i = 0; i < msg.length; i++) {
    const ch = msg[i];
    const code = "Key" + ch.toUpperCase();
    const keyOpts = { key: ch, code: code, bubbles: true, cancelable: true };
    ta.dispatchEvent(new KeyboardEvent("keydown", keyOpts));
    ta.dispatchEvent(new KeyboardEvent("keypress", keyOpts));
    setNativeValue(ta, ta.value + ch);
    ta.dispatchEvent(new InputEvent("input", { data: ch, bubbles: true }));
    ta.dispatchEvent(new KeyboardEvent("keyup", keyOpts));
    const wait = baseDelay + (Math.random() * 2 - 1) * jitter;
    await new Promise(r => setTimeout(r, wait));
  }

  await new Promise(r => setTimeout(r, 500));

  const isSuper = (el) => /super like/i.test(((el.innerText || "") + " " + (el.getAttribute("aria-label") || "")).toLowerCase());
  const sendBtn = Array.from(document.querySelectorAll("button, [role=button]")).find(function (b) {
    if (isSuper(b)) return false;
    const t = ((b.innerText || "") + " " + (b.getAttribute("aria-label") || "")).trim().toLowerCase();
    return t === "send" || t.startsWith("send ") || t.indexOf("send message") !== -1 || t.indexOf("send like") !== -1;
  });
  if (!sendBtn) return JSON.stringify({ ok: false, error: "Send button not found", typed: msg });
  sendBtn.click();
  return JSON.stringify({ ok: true, message: msg, typedChars: msg.length });
}
"""

SKIP_JS = """
(() => {
  const isSuper = (el) => /super like/i.test(((el.innerText||'') + ' ' + (el.getAttribute('aria-label')||'')).toLowerCase());
  const skip = [...document.querySelectorAll('button,[role=button]')]
    .find(b => !isSuper(b) && /^skip$/i.test((b.innerText||'').trim()));
  if (skip) { skip.click(); return JSON.stringify({ ok: true }); }
  return JSON.stringify({ ok: false, error: 'Skip not found' });
})()
"""

DETECT_MATCH_JS = """
(() => {
  const body = document.body.innerText || '';
  const matched = /you matched|it's a match|new match|start a conversation/i.test(body);
  const nameMatch = body.match(/You matched with ([^\\n.!]+)/i);
  return JSON.stringify({
    matched,
    matchName: nameMatch ? nameMatch[1].trim() : '',
    snippet: body.slice(0, 400)
  });
})()
"""


async def dismiss_overlays() -> None:
    await eval_js(DISMISS_OVERLAYS_JS)
    await asyncio.sleep(0.5)


async def ensure_recs_page(url: str = MATCH_HOME) -> None:
    raw = await eval_js("window.location.href")
    if "/home" not in (raw or ""):
        await navigate(url)
        await asyncio.sleep(4)
    await dismiss_overlays()


async def extract_current_profile() -> ProfileContext:
    data = parse_json_result(await eval_js(EXTRACT_PROFILE_JS))
    if not isinstance(data, dict):
        data = {}

    name = data.get("name") or ""
    age = data.get("age") or ""
    location = data.get("location") or ""
    bio = data.get("bio") or ""
    raw = data.get("raw") or []
    raw_text = " | ".join(str(x) for x in raw) if isinstance(raw, list) else str(raw)
    if location:
        bio = f"{location} | {bio}" if bio else location

    if not name:
        name = "Unknown"
    profile_id = f"{name}-{age}".replace(" ", "-") if name != "Unknown" else "unknown"

    return ProfileContext(
        profile_id=profile_id,
        name=name,
        age=age,
        bio=bio,
        app="match",
        prompts=[],
        raw_text=raw_text,
    )


async def profile_available() -> bool:
    data = parse_json_result(await eval_js(EXTRACT_PROFILE_JS))
    return isinstance(data, dict) and data.get("hasCard") and bool(data.get("name"))


async def send_like_with_message(message: str) -> tuple[bool, str]:
    like = parse_json_result(await eval_js(CLICK_REGULAR_LIKE_JS))
    if not isinstance(like, dict) or not like.get("ok"):
        err = like.get("error", str(like)) if isinstance(like, dict) else str(like)
        hints = like.get("hints") if isinstance(like, dict) else None
        return False, f"{err} {hints or ''}".strip()

    for wait in (1.0, 0.8, 0.8, 0.8, 0.8, 0.8):
        await asyncio.sleep(wait)
        result = parse_json_result(await eval_js(f"({SEND_LIKE_MESSAGE_JS})({json.dumps(message)})"))
        if isinstance(result, dict) and result.get("ok"):
            return True, result.get("message", message)
        err = result.get("error", str(result)) if isinstance(result, dict) else str(result)
        if err != "Message field not found":
            return False, err

    return False, err


async def skip_profile() -> None:
    await eval_js(SKIP_JS)
    await asyncio.sleep(1.0)


async def wait_for_match(timeout: int = 45, profile_name: str = "") -> MatchOutcome:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = parse_json_result(await eval_js(DETECT_MATCH_JS))
        if isinstance(data, dict) and data.get("matched"):
            return MatchOutcome(
                matched=True,
                message_sent=True,
                like_completed=True,
                match_name=data.get("matchName") or profile_name,
            )
        await asyncio.sleep(2)

    return MatchOutcome(message_sent=True, like_completed=True)


async def handle_stuck_match_screen(pending_name: str = "") -> MatchOutcome | None:
    data = parse_json_result(await eval_js(DETECT_MATCH_JS))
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
