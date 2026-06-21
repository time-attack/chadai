from __future__ import annotations

import logging
from typing import Any

from playwright.async_api import Browser, Page, Playwright, async_playwright

from chadai.config import settings

logger = logging.getLogger(__name__)

_pw: Playwright | None = None
_browser: Browser | None = None
_page: Page | None = None


async def connect() -> Browser:
    global _pw, _browser
    if _browser is not None:
        try:
            if _browser.contexts:
                return _browser
        except Exception:
            _browser = None

    url = settings.chadai_cdp_url or "http://127.0.0.1:9222"
    _pw = await async_playwright().start()
    _browser = await _pw.chromium.connect_over_cdp(url)
    logger.info("CDP connected: %s", url)
    return _browser


async def get_match_page() -> Page:
    global _page
    # Reuse the cached tab if it's still open and on match.com (prevents
    # spawning a new match.com tab on every call).
    if _page is not None:
        try:
            if not _page.is_closed() and "match.com" in _page.url:
                return _page
        except Exception:
            _page = None

    browser = await connect()
    for ctx in browser.contexts:
        for page in ctx.pages:
            if "match.com" in page.url and "devtools" not in page.url:
                _page = page
                return page

    ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
    page = await ctx.new_page()
    await page.goto(settings.match_url, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(800)
    _page = page
    return page


_tinder_page: Page | None = None


async def get_tinder_page() -> Page:
    global _tinder_page
    # Reuse the cached tab if it's still open and on tinder.com.
    if _tinder_page is not None:
        try:
            if not _tinder_page.is_closed() and "tinder.com" in _tinder_page.url:
                return _tinder_page
        except Exception:
            _tinder_page = None

    browser = await connect()
    for ctx in browser.contexts:
        for page in ctx.pages:
            if "tinder.com" in page.url and "devtools" not in page.url:
                _tinder_page = page
                return page

    ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
    page = await ctx.new_page()
    await page.goto(settings.tinder_url, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(800)
    _tinder_page = page
    return page


async def evaluate(page: Page, expression: str, arg: Any = None, timeout: int | None = None) -> Any:
    # Playwright's Page.evaluate doesn't accept a timeout kwarg; the call
    # itself has no per-call timeout beyond the surrounding navigation/command
    # timeouts. We accept the kwarg for caller convenience and ignore it.
    if arg is not None:
        return await page.evaluate(expression, arg)
    return await page.evaluate(expression)


async def close() -> None:
    global _pw, _browser, _page, _tinder_page
    _page = None
    _tinder_page = None
    try:
        if _browser:
            await _browser.close()
    except Exception:
        pass
    try:
        if _pw:
            await _pw.stop()
    except Exception:
        pass
    _browser = None
    _pw = None
