from __future__ import annotations

import logging
from typing import Any

from chadai.config import settings

logger = logging.getLogger(__name__)

_session: Any = None


async def get_browser_session() -> Any:
    """Persistent connection to user's real Chrome (Default profile or CDP)."""
    global _session
    if _session is not None:
        try:
            await _session.get_browser_state_summary(include_screenshot=False)
            return _session
        except Exception:
            _session = None

    from browser_use.browser import BrowserSession
    from browser_use.skill_cli.utils import find_chrome_executable, get_chrome_profile_path

    cdp_url = settings.chadai_cdp_url.strip()

    if cdp_url:
        logger.info("Connecting to Chrome via CDP: %s", cdp_url)
        _session = BrowserSession(
            id="chadai-live",
            cdp_url=cdp_url,
            keep_alive=True,
            headless=False,
        )
    else:
        chrome_path = find_chrome_executable()
        if not chrome_path:
            raise RuntimeError(
                "Chrome not found. Install Chrome or set CHADAI_CDP_URL=http://localhost:9222 "
                "with Chrome running: --remote-debugging-port=9222"
            )
        user_data_dir = get_chrome_profile_path(None)
        logger.info("Launching real Chrome profile: %s", settings.chadai_chrome_profile)
        _session = BrowserSession(
            id="chadai-live",
            executable_path=chrome_path,
            user_data_dir=user_data_dir,
            profile_directory=settings.chadai_chrome_profile,
            keep_alive=True,
            headless=False,
        )

    await _session.start()
    return _session


async def close_browser_session() -> None:
    global _session
    if _session is None:
        return
    try:
        await _session.stop()
    except Exception as e:
        logger.warning("Browser close: %s", e)
    _session = None


async def screenshot_base64(session: Any) -> str | None:
    try:
        state = await session.get_browser_state_summary(include_screenshot=True)
        return state.screenshot
    except Exception:
        return None
