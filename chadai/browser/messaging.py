"""Platform-neutral messaging backend for the conversation/reply loop.

The reply loop (`chadai.conversation.runner`) and the conversation API don't care
whether a thread lives on Match.com or Tinder — they only need: list matches,
read a thread, send a reply. This module dispatches those calls to the right
backend based on `settings.chadai_app`:

  match  -> recording_runner (Match.com GraphQL, via the cached match.com tab)
  tinder -> tinder_api       (api.gotinder.com, via the cached tinder.com tab)
  hinge  -> hinge_api        (prod-api.hingeaws.net, pure HTTPS Bearer token, no browser)

Previously the loop imported `recording_runner` directly, so message-fetching
always hit Match.com regardless of the configured app — Tinder messages were
never read. Routing through here fixes that.
"""

from __future__ import annotations

from chadai.config import settings


def _is_tinder() -> bool:
    return settings.chadai_app.lower() == "tinder"


def _is_hinge() -> bool:
    return settings.chadai_app.lower() == "hinge"


async def get_all_matches() -> list[dict]:
    if _is_hinge():
        from chadai.browser import hinge_api
        return await hinge_api.fetch_matches()
    if _is_tinder():
        from chadai.browser import tinder_api
        from chadai.browser.cdp_client import get_tinder_page

        return await tinder_api.fetch_matches(await get_tinder_page())

    from chadai.browser import recording_runner
    return await recording_runner.get_all_matches()


async def fetch_conversation(user_id: str) -> dict:
    if _is_hinge():
        from chadai.browser import hinge_api
        return await hinge_api.fetch_conversation(user_id)
    if _is_tinder():
        from chadai.browser import tinder_api
        from chadai.browser.cdp_client import get_tinder_page

        return await tinder_api.fetch_conversation(await get_tinder_page(), user_id)

    from chadai.browser import recording_runner
    return await recording_runner.fetch_conversation(user_id)


async def send_message(user_id: str, content: str) -> tuple[bool, str]:
    if _is_hinge():
        from chadai.browser import hinge_api
        return await hinge_api.send_message(user_id, content)
    if _is_tinder():
        from chadai.browser import tinder_api
        from chadai.browser.cdp_client import get_tinder_page

        return await tinder_api.send_message(await get_tinder_page(), user_id, content)

    from chadai.browser import recording_runner
    return await recording_runner.send_message(user_id, content)


async def match_counts() -> dict:
    if _is_hinge():
        from chadai.browser import hinge_api
        return await hinge_api.fetch_match_counts()
    if _is_tinder():
        from chadai.browser import tinder_api
        from chadai.browser.cdp_client import get_tinder_page

        return await tinder_api.fetch_match_counts(await get_tinder_page())

    from chadai.browser import recording_runner
    return await recording_runner.match_counts()


async def ensure_recs_page(url: str | None = None) -> None:
    if _is_hinge():
        # Hinge is pure HTTP — no browser tab to prepare.
        return
    if _is_tinder():
        from chadai.browser.cdp_client import get_tinder_page

        # Just ensure a tinder.com tab exists; the messaging API is tab-agnostic
        # (any logged-in tinder.com page can issue the in-page fetch).
        await get_tinder_page()
        return

    from chadai.browser import recording_runner
    await recording_runner.ensure_recs_page(url)
