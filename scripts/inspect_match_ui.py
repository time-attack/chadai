"""Drive the running Chrome (CDP :9222) to inspect how Match renders the
Matches and Messages tabs. Dumps structure to scripts/match_ui_dump.json so we
can design a demo Chrome extension that fakes matches + conversations.

Run: python scripts/inspect_match_ui.py
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

CDP_URL = "http://127.0.0.1:9222"
OUT = Path(__file__).resolve().parent / "match_ui_dump.json"

# Generic structural probe: collect nav links, data-testid inventory, the
# outerHTML of the main content region (trimmed), and the keys of the Apollo
# cache that look match/conversation related.
PROBE_JS = r"""
() => {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();

  const navLinks = Array.from(document.querySelectorAll('a[href]')).map(a => ({
    text: norm(a.textContent).slice(0, 40),
    href: a.getAttribute('href'),
  })).filter(x => x.text && /match|message|like|conversation|chat|inbox/i.test(x.text + ' ' + x.href)).slice(0, 40);

  const testids = {};
  document.querySelectorAll('[data-testid]').forEach(el => {
    const id = el.getAttribute('data-testid');
    testids[id] = (testids[id] || 0) + 1;
  });

  // Try to find the main content list region.
  const main = document.querySelector('main, [role=main]') || document.body;
  const mainHtml = (main.outerHTML || '').slice(0, 20000);

  // Apollo cache keys
  let apolloKeys = [];
  let apolloSamples = {};
  try {
    const apollo = window.__APOLLO_STATE__ || {};
    apolloKeys = Object.keys(apollo).filter(k => /match|conversation|message|thread|user|profile/i.test(k)).slice(0, 60);
    for (const k of apolloKeys.slice(0, 8)) {
      apolloSamples[k] = apollo[k];
    }
  } catch (e) {}

  return JSON.stringify({
    url: location.href,
    title: document.title,
    navLinks,
    testidInventory: Object.entries(testids).sort((a,b)=>b[1]-a[1]).slice(0, 60),
    bodyText: norm(document.body.innerText).slice(0, 1500),
    mainHtml,
    apolloKeys,
    apolloSamples,
  });
}
"""


async def grab(page, label: str) -> dict:
    raw = await page.evaluate(PROBE_JS)
    data = json.loads(raw)
    data["_label"] = label
    return data


async def main() -> None:
    out: dict = {}
    async with async_playwright() as pw:
        browser = await pw.chromium.connect_over_cdp(CDP_URL)
        ctx = browser.contexts[0]
        page = None
        for p in ctx.pages:
            if "match.com" in p.url:
                page = p
                break
        if page is None:
            page = await ctx.new_page()
            await page.goto("https://www.match.com/home", wait_until="domcontentloaded")
            await page.wait_for_timeout(3000)

        out["home"] = await grab(page, "home")

        # Navigate to Matches and Messages. Try common URLs + nav clicks.
        for label, candidates in {
            "matches": ["https://www.match.com/app/matches", "https://www.match.com/matches"],
            "messages": ["https://www.match.com/app/messages", "https://www.match.com/messages", "https://www.match.com/app/conversations"],
        }.items():
            grabbed = None
            for url in candidates:
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    await page.wait_for_timeout(4000)
                    g = await grab(page, label)
                    # heuristic: keep the one whose URL didn't redirect to /home
                    grabbed = g
                    if "/home" not in g["url"]:
                        break
                except Exception as e:  # noqa: BLE001
                    grabbed = {"_label": label, "error": str(e), "tried": url}
            out[label] = grabbed

    OUT.write_text(json.dumps(out, indent=2))
    print(f"Wrote {OUT} ({OUT.stat().st_size} bytes)")
    for k in ("home", "matches", "messages"):
        d = out.get(k) or {}
        print(f"\n=== {k} ===")
        print("url:", d.get("url"))
        print("navLinks:", json.dumps(d.get("navLinks", []))[:600])
        print("apolloKeys:", json.dumps(d.get("apolloKeys", []))[:600])


if __name__ == "__main__":
    asyncio.run(main())
