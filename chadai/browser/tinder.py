from __future__ import annotations

import asyncio
import json
import re

from chadai.browser.driver import eval_js, parse_json_result
from chadai.events import MatchOutcome, ProfileContext

UI_SKIP = {
    "BOOST",
    "Explore",
    "Matches",
    "Messages",
    "Profile",
    "Tinder",
    "Gold",
    "Platinum",
    "Super Like",
    "Rewind",
    "NOPE",
    "LIKE",
    "Open Profile",
    "Close Profile",
    "Back",
    "Skip to main content",
}

EXTRACT_CARD_JS = """
(() => {
  const skip = new Set(%s);
  const card =
    document.querySelector('[class*="recsCardboard"]') ||
    document.querySelector('[class*="gamepad"]') ||
    document.querySelector('[data-testid="gamepad-card"]') ||
    document.body;

  const lines = [];
  const seen = new Set();
  card.querySelectorAll('span, div, p, h1, h2, h3').forEach(el => {
    const t = (el.innerText || '').trim();
    if (!t || t.length > 80 || seen.has(t) || skip.has(t)) return;
    if (/^(NOPE|LIKE|BOOST|Explore|Matches|Messages)$/i.test(t)) return;
    if (el.children.length > 3) return;
    seen.add(t);
    lines.push(t);
  });

  let name = '', age = '';
  const nameAge = lines.find(l => /^[A-Za-z][^,\\n]{0,25}, \\d{1,2}$/.test(l));
  if (nameAge) {
    [name, age] = nameAge.split(',').map(s => s.trim());
  } else {
    const plain = lines.find(l =>
      /^[A-Za-z][A-Za-z' -]{1,25}$/.test(l) && !skip.has(l)
    );
    if (plain) {
      name = plain;
      const i = lines.indexOf(plain);
      if (lines[i + 1] && /^\\d{1,2}$/.test(lines[i + 1])) age = lines[i + 1];
    }
  }

  const miles = lines.find(l => /\\d+ miles away/.test(l)) || '';
  const fiUnavailable =
    document.body.innerText.includes("First Impression isn't available") ||
    document.body.innerText.includes("First Impression isn\\u2019t available");
  return JSON.stringify({ name, age, miles, fiUnavailable, lines: lines.slice(0, 8) });
})()
""" % json.dumps(list(UI_SKIP))

OPEN_PROFILE_JS = """
(() => {
  const btn = [...document.querySelectorAll('button')].find(b => (b.innerText||'').includes('Open Profile'));
  if (btn) { btn.click(); return 'opened'; }
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }));
  return 'key_up';
})()
"""

EXTRACT_BIO_JS = """
(() => {
  const skip = new Set(['Back','Skip to main content','BOOST','Explore','Matches','Messages','Open Profile','Close Profile']);
  const lines = document.body.innerText.split('\\n').map(l => l.trim()).filter(l =>
    l.length > 2 && l.length < 250 && !skip.has(l) && !/^Photo \\d/.test(l) && !/^Press /.test(l)
  );
  const prompts = [];
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (/looking for|about me|perks of|my anthem|essentials|basics|lifestyle|interests/i.test(l) && lines[i+1]) {
      prompts.push(l + ': ' + lines[i+1]);
      i++;
    }
  }
  const bio = prompts.join(' | ') || lines.slice(0, 8).join(' | ');
  return JSON.stringify({ bio, prompts, raw: lines.slice(0, 50) });
})()
"""

CLOSE_PROFILE_JS = """
(() => {
  const back = [...document.querySelectorAll('button')].find(b => (b.innerText||'').trim() === 'Back');
  if (back) { back.click(); return 'back'; }
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
  return 'down';
})()
"""

CLICK_FIRST_IMPRESSION_JS = """
(() => {
  const fi = [...document.querySelectorAll('button')].find(b =>
    /^FIRST IMPRESSIONS$/i.test((b.innerText||'').trim())
  );
  if (!fi || fi.disabled) return JSON.stringify({ ok: false, error: 'First Impressions button not available' });
  fi.click();
  return JSON.stringify({ ok: true });
})()
"""

SEND_MESSAGE_JS = """
(message) => {
  const msg = String(message).slice(0, 140);
  const ta = document.querySelector('textarea[placeholder="Your message"], textarea[aria-label="Your message"]');
  if (!ta) return JSON.stringify({ ok: false, error: 'Message textarea not found' });
  ta.focus();
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set;
  if (setter) setter.call(ta, msg); else ta.value = msg;
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  ta.dispatchEvent(new Event('change', { bubbles: true }));
  const sendBtn = [...document.querySelectorAll('button')].find(b =>
    /^send$/i.test((b.innerText||'').trim()) || /^send$/i.test(b.getAttribute('aria-label')||'')
  );
  if (!sendBtn) return JSON.stringify({ ok: false, error: 'Send button not found' });
  sendBtn.click();
  return JSON.stringify({ ok: true, message: msg });
}
"""

NOPE_JS = """
(() => {
  const nope = [...document.querySelectorAll('button')].find(b => /^NOPE$/i.test((b.innerText||'').trim()));
  if (nope) { nope.click(); return 'nope'; }
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
  return 'left';
})()
"""

DETECT_MATCH_MODAL_JS = """
(() => {
  const textOf = (el) => ((el.innerText || '') + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('title') || '')).trim();
  const candidates = [...document.querySelectorAll('button, [role=button], a, span, div, h1, h2, p')];

  const keepBtn = candidates.find(el => {
    const t = textOf(el).toLowerCase();
    return /keep swip|keep playing|continue swip|keep exploring|not now/.test(t);
  });

  const sayHello = candidates.find(el => /say hello|send a message|send message/.test(textOf(el).toLowerCase()));

  const matchHeading = candidates.find(el => {
    const t = textOf(el).toLowerCase();
    return /it'?s a match|you matched|liked each other|congrats/.test(t);
  });

  const body = document.body.innerText || '';
  const itsMatch = !!(keepBtn || sayHello || matchHeading || /it'?s a match|you matched/i.test(body));

  let matchName = '';
  const youAnd = body.match(/You and ([^\\n.!]+?) liked/i);
  if (youAnd) matchName = youAnd[1].trim();

  const imgs = [...document.querySelectorAll('img[alt]')].map(i => i.getAttribute('alt') || '').filter(Boolean);
  if (!matchName) {
    const altName = imgs.find(a => /^[A-Za-z][A-Za-z' -]{1,30}$/.test(a.trim()));
    if (altName) matchName = altName.trim();
  }

  if (!matchName && matchHeading) {
    const container = matchHeading.closest('div') || matchHeading.parentElement;
    if (container) {
      const lines = textOf(container).split('\\n').map(l => l.trim()).filter(Boolean);
      for (const l of lines) {
        if (/^[A-Za-z][A-Za-z' -]{1,30}$/.test(l) && !/keep|send|match|hello|swip|nice|message/i.test(l)) {
          matchName = l;
          break;
        }
      }
    }
  }

  if (!matchName) {
    const lines = body.split('\\n').map(l => l.trim()).filter(Boolean);
    const idx = lines.findIndex(l => /it'?s a match|you matched/i.test(l));
    if (idx >= 0) {
      for (let i = idx + 1; i < Math.min(idx + 8, lines.length); i++) {
        if (/^[A-Za-z][A-Za-z' -]{1,30}$/.test(lines[i]) && !/keep|send|say|match|hello|swip|nice|message/i.test(lines[i])) {
          matchName = lines[i];
          break;
        }
      }
    }
  }

  const keepText = keepBtn ? textOf(keepBtn) : '';
  const buttons = candidates
    .filter(el => el.tagName === 'BUTTON' || el.getAttribute('role') === 'button')
    .map(el => textOf(el))
    .filter(t => t.length > 0 && t.length < 80)
    .slice(0, 20);

  return JSON.stringify({
    itsMatch,
    matchName,
    hasKeepButton: !!keepBtn,
    hasSayHello: !!sayHello,
    keepText,
    heading: matchHeading ? textOf(matchHeading).slice(0, 80) : '',
    buttons,
    imgAlts: imgs.slice(0, 10),
    snippet: body.slice(0, 800)
  });
})()
"""

DISMISS_MATCH_JS = """
(() => {
  const click = (el) => {
    el.scrollIntoView({ block: 'center' });
    el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
    el.click();
  };
  const textOf = (el) => ((el.innerText || '') + ' ' + (el.getAttribute('aria-label') || '')).toLowerCase();
  const candidates = [...document.querySelectorAll('button, [role=button], a, span, div')];

  const keep = candidates.find(el => /keep swip|keep playing|continue swip|keep exploring/.test(textOf(el)));
  if (keep) {
    click(keep);
    return JSON.stringify({ ok: true, action: 'keep_swiping', text: (keep.innerText || '').trim() });
  }

  const overlay = document.querySelector('[class*="match"], [class*="Match"], [data-testid*="match"]');
  if (overlay) {
    const innerKeep = [...overlay.querySelectorAll('button, [role=button], span, div')]
      .find(el => /keep swip|keep playing/.test(textOf(el)));
    if (innerKeep) {
      click(innerKeep);
      return JSON.stringify({ ok: true, action: 'keep_swiping_overlay' });
    }
  }

  const close = candidates.find(el => /close|dismiss|not now/.test(textOf(el)));
  if (close) {
    click(close);
    return JSON.stringify({ ok: true, action: 'close' });
  }

  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  return JSON.stringify({ ok: true, action: 'escape' });
})()
"""

COUNT_MATCHES_JS = """
(() => {
  const els = [...document.querySelectorAll('[aria-label]')];
  const newMatches = els.filter(e => /new match|start chat with/i.test(e.getAttribute('aria-label')||''));
  return JSON.stringify({ count: newMatches.length, labels: newMatches.map(e => e.getAttribute('aria-label')).slice(0, 30) });
})()
"""


async def extract_current_profile() -> ProfileContext:
    card = parse_json_result(await eval_js(EXTRACT_CARD_JS))
    if not isinstance(card, dict):
        card = {}

    await eval_js(OPEN_PROFILE_JS)
    await asyncio.sleep(1.5)
    bio_data = parse_json_result(await eval_js(EXTRACT_BIO_JS))
    await eval_js(CLOSE_PROFILE_JS)
    await asyncio.sleep(0.8)

    if not isinstance(bio_data, dict):
        bio_data = {"bio": "", "prompts": [], "raw": []}

    name = card.get("name") or "Unknown"
    if name.upper() in UI_SKIP or name == "Unknown":
        raw_lines = card.get("lines") or []
        for line in raw_lines:
            if isinstance(line, str) and re.match(r"^[A-Za-z][A-Za-z' -]{1,25}$", line) and line.upper() not in UI_SKIP:
                name = line
                break

    age = card.get("age") or ""
    profile_id = f"{name}-{age}".replace(" ", "-") if name and name != "Unknown" else "unknown"

    bio = bio_data.get("bio", "")
    prompts = bio_data.get("prompts", [])
    raw = bio_data.get("raw", [])
    raw_text = " | ".join(str(x) for x in raw[:40]) if isinstance(raw, list) else str(raw)

    interests = []
    lower = (bio + raw_text).lower()
    for kw in ["dog", "coffee", "travel", "music", "hiking", "food", "wine", "gym", "beach", "pets", "college"]:
        if kw in lower:
            interests.append(kw)

    return ProfileContext(
        profile_id=profile_id,
        name=name,
        age=age,
        bio=bio,
        interests=interests,
        prompts=prompts if isinstance(prompts, list) else [],
        raw_text=raw_text,
    )


async def first_impression_available() -> bool:
    modal = await detect_match_modal()
    if modal.get("itsMatch"):
        return False
    card = parse_json_result(await eval_js(EXTRACT_CARD_JS))
    if isinstance(card, dict):
        return not card.get("fiUnavailable", True)
    return "isn't available" not in str(card)


async def send_first_impression(message: str) -> tuple[bool, str]:
    stuck = await handle_stuck_match_screen()
    if stuck and stuck.matched:
        return False, "Match screen blocking — resolve match first"

    click = parse_json_result(await eval_js(f"({CLICK_FIRST_IMPRESSION_JS})()"))
    if isinstance(click, dict) and not click.get("ok"):
        return False, click.get("error", "Could not open First Impression")

    await asyncio.sleep(1.0)
    result = parse_json_result(await eval_js(f"({SEND_MESSAGE_JS})({json.dumps(message)})"))
    if isinstance(result, dict) and result.get("ok"):
        return True, result.get("message", message)
    err = result.get("error", str(result)) if isinstance(result, dict) else str(result)
    return False, err


async def skip_profile() -> None:
    await eval_js(NOPE_JS)
    await asyncio.sleep(0.8)


async def get_match_count() -> int:
    data = parse_json_result(await eval_js(COUNT_MATCHES_JS))
    if isinstance(data, dict):
        return int(data.get("count", 0))
    return 0


async def detect_match_modal() -> dict:
    data = parse_json_result(await eval_js(f"({DETECT_MATCH_MODAL_JS})()"))
    return data if isinstance(data, dict) else {}


async def dismiss_match_and_continue() -> bool:
    for _ in range(3):
        modal = await detect_match_modal()
        if not modal.get("itsMatch"):
            break
        result = parse_json_result(await eval_js(f"({DISMISS_MATCH_JS})()"))
        await asyncio.sleep(1.0)
        still = await detect_match_modal()
        if not still.get("itsMatch"):
            break

    from chadai.browser.driver import navigate
    from chadai.config import settings

    raw = await eval_js("window.location.href")
    if "recs" not in (raw or ""):
        await navigate(settings.tinder_url)
        await asyncio.sleep(2)
    return True


async def wait_for_match(
    timeout: int = 45,
    baseline_matches: int = 0,
    profile_name: str = "",
    expected_name: str = "",
) -> MatchOutcome:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        modal = await detect_match_modal()
        if modal.get("itsMatch") and (modal.get("hasKeepButton") or modal.get("matchName") or modal.get("heading")):
            match_name = modal.get("matchName") or expected_name or profile_name
            await dismiss_match_and_continue()
            return MatchOutcome(
                matched=True,
                message_sent=True,
                like_completed=True,
                match_name=match_name,
            )

        await asyncio.sleep(0.8)

    modal = await detect_match_modal()
    if modal.get("itsMatch"):
        match_name = modal.get("matchName") or expected_name or profile_name
        await dismiss_match_and_continue()
        return MatchOutcome(matched=True, message_sent=True, like_completed=True, match_name=match_name)

    return MatchOutcome(message_sent=True, like_completed=True)


async def handle_stuck_match_screen(pending_name: str = "") -> MatchOutcome | None:
    modal = await detect_match_modal()
    if not modal.get("itsMatch"):
        return None
    match_name = modal.get("matchName") or pending_name
    await dismiss_match_and_continue()
    return MatchOutcome(matched=True, message_sent=True, like_completed=True, match_name=match_name)


async def ensure_recs_page(url: str) -> None:
    from chadai.browser.driver import navigate

    modal = await detect_match_modal()
    if modal.get("itsMatch"):
        await dismiss_match_and_continue()
        return

    raw = await eval_js("window.location.href")
    if "recs" not in (raw or ""):
        await navigate(url)
