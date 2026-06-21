from __future__ import annotations

import logging
import re
from typing import Any

from browser_use.browser import BrowserSession
from browser_use.browser.profile import BrowserProfile
from browser_use.skill_cli.utils import find_chrome_executable, get_chrome_profile_path
from browser_use.tools.service import Tools

from chadai.config import settings

logger = logging.getLogger(__name__)

_session: BrowserSession | None = None
_tools: Tools | None = None

# Bina = Chrome "Profile 2"
CHROME_PROFILE_DIR = "Profile 2"


async def get_session() -> BrowserSession:
    global _session
    if _session is not None:
        try:
            await _session.get_browser_state_summary(include_screenshot=False)
            return _session
        except Exception:
            _session = None

    chrome = find_chrome_executable()
    if not chrome:
        raise RuntimeError("Google Chrome not found")

    profile_name = settings.chadai_chrome_profile or CHROME_PROFILE_DIR
    browser_profile = BrowserProfile(
        executable_path=chrome,
        user_data_dir=get_chrome_profile_path(None),
        profile_directory=profile_name,
        headless=False,
        permissions=["geolocation"],
        args=["--use-fake-ui-for-media-stream"],
    )

    _session = BrowserSession(id="chadai-bina", browser_profile=browser_profile, keep_alive=True)
    await _session.start()
    logger.info("Chrome started with profile %s (Bina)", profile_name)
    return _session


def get_tools() -> Tools:
    global _tools
    if _tools is None:
        _tools = Tools()
    return _tools


async def eval_js(code: str) -> str:
    session = await get_session()
    result = await get_tools().registry.execute_action(
        action_name="evaluate",
        params={"code": code},
        browser_session=session,
        page_extraction_llm=None,
        available_file_paths=[],
        file_system=None,
    )
    return getattr(result, "extracted_content", "") or ""


async def screenshot_b64() -> str | None:
    session = await get_session()
    try:
        state = await session.get_browser_state_summary(include_screenshot=True)
        return state.screenshot
    except Exception as e:
        logger.warning("screenshot failed: %s", e)
        return None


async def navigate(url: str) -> None:
    session = await get_session()
    await session.navigate_to(url)


async def close() -> None:
    global _session, _tools
    if _session:
        try:
            await _session.stop()
        except Exception:
            pass
    _session = None
    _tools = None


def parse_json_result(raw: str) -> Any:
    raw = (raw or "").strip()
    if raw.startswith("{"):
        import json

        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        import json

        try:
            return json.loads(raw[start : end + 1])
        except json.JSONDecodeError:
            pass
    return raw
