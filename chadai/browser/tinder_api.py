"""Read Tinder matches + message threads via the app's own private API.

Discovered with the chrome-devtools/CDP probe by intercepting live requests on
tinder.com: the web app talks to `https://api.gotinder.com`, authenticating with
an `X-Auth-Token` header whose value lives in `localStorage['TinderWeb/APIToken']`
(Tinder uses a token header, NOT cookies — so a plain same-origin fetch isn't
enough; we must attach the header).

Endpoints used (all GET unless noted):
  /v2/profile?include=account,user            -> data.user._id  (our own id)
  /v2/matches?count=&message=1&include_conversations=true
                                              -> data.matches[]  (the inbox)
  /v2/matches/{matchId}/messages?count=&page_token=
                                              -> data.messages[] (one thread)
  POST /user/matches/{matchId}  {userId, otherId, message}
                                              -> send a real reply

A Tinder `matchId` is our 24-char id concatenated with the other person's
24-char id, so the recipient (`otherId`) is recoverable from the matchId once we
know our own id. A message is ours when `message.from == my_id`.

This mirrors the shape produced by `match_api` so the conversation analyzer /
reply loop is platform-agnostic.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

API_BASE = "https://api.gotinder.com"

# Our own user id, learned once from /v2/profile and reused to tell inbound
# (from her) messages apart from outbound (ours), and to recover otherId.
_MY_ID: str | None = None

# In-page fetch against api.gotinder.com. tinder.com is the page origin; the
# API is cross-origin but CORS-open to it and authed purely by the token header
# (read from this page's localStorage), so this runs exactly as the app does.
_FETCH_JS = r"""
async ({ path, method, body }) => {
  try {
    const token = localStorage.getItem('TinderWeb/APIToken');
    if (!token) return { ok: false, status: 0, error: 'no TinderWeb/APIToken in localStorage (not logged in?)' };
    const headers = {
      'X-Auth-Token': token,
      'platform': 'web',
      'app-version': '1072100',
      'tinder-version': '7.21.0',
      'accept': 'application/json',
    };
    const opts = { method: method || 'GET', headers, credentials: 'include' };
    if (body !== undefined && body !== null) {
      headers['content-type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    const res = await fetch('https://api.gotinder.com' + path, opts);
    const txt = await res.text();
    try { return { ok: res.ok, status: res.status, data: JSON.parse(txt) }; }
    catch (e) { return { ok: false, status: res.status, raw: txt.slice(0, 800) }; }
  } catch (e) {
    return { ok: false, status: 0, error: String(e) };
  }
}
"""


async def _api(page: Any, path: str, method: str = "GET", body: dict | None = None) -> dict:
    result = await page.evaluate(_FETCH_JS, {"path": path, "method": method, "body": body})
    if not isinstance(result, dict) or not result.get("ok"):
        logger.warning("tinder_api %s %s failed: %s", method, path.split("?")[0], result)
        return {}
    return result.get("data") or {}


async def my_id(page: Any) -> str:
    """Our own Tinder user id (cached). Needed to classify outbound messages."""
    global _MY_ID
    if _MY_ID:
        return _MY_ID
    data = await _api(page, "/v2/profile?locale=en&include=account,user")
    uid = ((data.get("data") or {}).get("user") or {}).get("_id") or ""
    if uid:
        _MY_ID = str(uid)
        logger.info("Learned Tinder self id: %s", _MY_ID)
    return _MY_ID or ""


def _other_id(match_id: str, self_id: str) -> str:
    """Recover the recipient's id from a matchId (= our id + their id)."""
    if self_id and match_id.startswith(self_id):
        return match_id[len(self_id):]
    if self_id and match_id.endswith(self_id):
        return match_id[: -len(self_id)]
    return ""


def _match_identity(m: dict) -> str:
    return str(m.get("userId") or m.get("id") or m.get("_id") or m.get("handle") or "")


def _normalize_match(m: dict) -> dict:
    """Map a raw Tinder match into the platform-neutral shape the runner uses.

    `userId` is the Tinder matchId (the key both fetch_conversation and
    send_message take); `handle` is her display name.
    """
    person = m.get("person") or {}
    match_id = str(m.get("_id") or m.get("id") or "")
    return {
        "userId": match_id,
        "id": match_id,
        "handle": person.get("name") or "",
        "personId": str(person.get("_id") or ""),
        "message_count": m.get("message_count") or 0,
        "last_activity": m.get("last_activity_date"),
        "dead": bool(m.get("dead")),
        "closed": bool(m.get("closed")),
        "pending": bool(m.get("pending")),
        "is_new_message": m.get("is_new_message"),
    }


async def fetch_matches(page: Any, count: int = 60) -> list[dict]:
    """Return the full inbox of mutual matches (normalized dicts)."""
    path = (
        f"/v2/matches?locale=en&count={count}&message=1"
        "&is_tinder_u=false&include_conversations=true"
    )
    data = await _api(page, path)
    items = (data.get("data") or {}).get("matches") or []
    out = [_normalize_match(m) for m in items if isinstance(m, dict)]
    # Real conversations only: skip dead/closed matches so the reply loop
    # doesn't waste passes on threads Tinder considers gone.
    return [m for m in out if m["userId"] and not m["dead"] and not m["closed"]]


async def fetch_match_counts(page: Any) -> dict:
    """Lightweight counters derived from the inbox (parity with match_api)."""
    matches = await fetch_matches(page)
    unread = sum(1 for m in matches if m.get("is_new_message"))
    return {
        "matches": len(matches),
        "activeMatches": len(matches),
        "unreadMatches": unread,
        "newMatchesWithoutMessages": sum(1 for m in matches if not m.get("message_count")),
    }


async def snapshot_match_ids(page: Any) -> set[str]:
    """Set of current match identities — baseline for new-match detection."""
    return {_match_identity(m) for m in await fetch_matches(page) if _match_identity(m)}


async def find_new_matches(page: Any, baseline: set[str]) -> list[dict]:
    """Matches present now that weren't in `baseline`."""
    return [m for m in await fetch_matches(page) if _match_identity(m) and _match_identity(m) not in baseline]


# --------------------------------------------------------------------------- #
# Conversations — read message threads + send replies.
# --------------------------------------------------------------------------- #
async def fetch_conversation(page: Any, match_id: str, count: int = 100) -> dict:
    """Return the real message thread for one match, in the neutral shape.

    {userId, handle, otherId, canSendMessage, total, messages: [{id, text,
    outbound, sent_date, ...}]}. `outbound` is True for messages we sent.
    """
    self_id = await my_id(page)
    other = _other_id(str(match_id), self_id)

    data = await _api(page, f"/v2/matches/{match_id}/messages?locale=en&count={count}")
    raw = (data.get("data") or {}).get("messages") or []
    messages = [
        {
            "id": m.get("_id"),
            "text": m.get("message") or "",
            "from": m.get("from"),
            "to": m.get("to"),
            "outbound": str(m.get("from")) == self_id if self_id else False,
            "sent_date": m.get("sent_date") or m.get("created_date"),
            # Tinder's message API carries no read receipts; analyzer treats
            # these as unknown (read=False), which is fine.
            "read": False,
            "read_date": None,
        }
        for m in raw
        if isinstance(m, dict)
    ]
    messages.sort(key=lambda x: x.get("sent_date") or "")

    handle = ""
    if messages:
        # Best-effort handle if we only have the thread; the match list supplies
        # the real name otherwise.
        handle = ""
    return {
        "userId": str(match_id),
        "otherId": other,
        "handle": handle,
        "canSendMessage": bool(other),
        "isProfileHidden": False,
        "isContactBlocked": False,
        "total": len(messages),
        "messages": messages,
    }


async def send_message(page: Any, match_id: str, content: str) -> tuple[bool, str]:
    """Send a real reply into a Tinder thread via POST /user/matches/{matchId}.

    Returns (ok, detail). otherId is recovered from the matchId.
    """
    self_id = await my_id(page)
    other = _other_id(str(match_id), self_id)
    if not other:
        return False, "could not resolve recipient id from matchId"

    body = {"userId": self_id, "otherId": other, "message": content[:1000]}
    data = await _api(page, f"/user/matches/{match_id}", method="POST", body=body)
    if isinstance(data, dict) and (data.get("_id") or data.get("sent_date")):
        return True, str(data.get("_id") or "sent")
    logger.warning("tinder send_message failed for %s: %s", match_id, data)
    return False, "send failed (no message id returned)"
