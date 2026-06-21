"""Read Match.com matches via the site's own GraphQL API (no DOM scraping).

Discovered with the chrome-devtools MCP by intercepting live requests on the
Matches tab: the matches list is the `MutualInboxMatches` operation hitting
`POST https://www.match.com/graphql`, and counts come from `Counts`.

We replay these queries with an in-page `fetch` over CDP, so the logged-in
session cookies (authtoken, etc.) are sent automatically — no token handling.
This is the authoritative match signal: a user appearing in `mutualInbox.matches`
is a real, mutual match.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

GRAPHQL_PATH = "/graphql"

# Minimal valid subset of the live MutualInboxMatches query (full field set was
# captured from the live request; we only request what we need).
MUTUAL_INBOX_QUERY = (
    "query MutualInboxMatches($matchType: MutualInboxMatchType!, $includeLocation: Boolean!, "
    "$pageIndex: Int!, $pageSize: Int!, $maxResults: Int) {\n"
    "  mutualInbox(matchType: $matchType, includeLocation: $includeLocation, "
    "pageIndex: $pageIndex, pageSize: $pageSize, maxResults: $maxResults) {\n"
    "    matches {\n"
    "      totalItems\n"
    "      items {\n"
    "        id userId userIdHash handle age primaryPhotoUri isMatchActive isYourTurn "
    "isUnread isSuperLikeReceived onlineStatus lastInteractionDt matchText matchSecondaryText "
    "receivedMessageCount canSendMessage canSendUserLike lastMessageSentDate lastMessageReceivedDate "
    "location { displayName }\n"
    "      }\n"
    "    }\n"
    "    pendingMatches { totalItems items { id userId handle age matchText } }\n"
    "  }\n"
    "}"
)

COUNTS_QUERY = (
    "query Counts($includeConnectionMatchesCounts: Boolean = false) {\n"
    "  counts(includeConnectionMatchesCounts: $includeConnectionMatchesCounts) {\n"
    "    connectionMatchesCounts {\n"
    "      matches activeMatches inactiveMatches receivedPending newMatchesWithoutMessages "
    "newMatchesWithMessages unreadMatches\n"
    "    }\n"
    "  }\n"
    "}"
)

# Conversation thread for a single match. Discovered via chrome-devtools MCP:
# `MutualInboxConversationHistory` returns matchesHistory.items[] = the real
# messages, each with direction (who sent it), text, sentDate, and read receipts
# (hasRecipientRead / recipientReadDate -> the ghosting + interest signal).
CONVERSATION_QUERY = (
    "query MutualInboxConversationHistory($userId: String!, $pageIndex: Int!, "
    "$pageSize: Int!, $maxResults: Int) {\n"
    "  mutualInboxConversationHistory(userId: $userId, pageIndex: $pageIndex, "
    "pageSize: $pageSize, maxResults: $maxResults) {\n"
    "    matchesHistory {\n"
    "      userId handle gender canSendMessage isMutual isProfileHidden "
    "isContactBlocked primaryPhotoUri totalItems\n"
    "      items {\n"
    "        id direction message description sentDate type hasRecipientRead "
    "recipientReadDate\n"
    "      }\n"
    "    }\n"
    "  }\n"
    "}"
)

# Send a real reply into an existing conversation. Discovered via chrome-devtools
# MCP: `MutualInboxSendMessage`. deleteReceivedLike=false keeps the match; the
# other captured args (featureOrigin / contextTrackingId) are optional.
SEND_MESSAGE_MUTATION = (
    "mutation MutualInboxSendMessage($content: String!, $deleteReceivedLike: Boolean!, "
    "$recipientUserId: String!, $sentDate: String!) {\n"
    "  sendMutualInboxMessage(content: $content, deleteReceivedLike: $deleteReceivedLike, "
    "recipientUserId: $recipientUserId, sentDate: $sentDate) {\n"
    "    id direction message sentDate type hasRecipientRead recipientReadDate\n"
    "  }\n"
    "}"
)

# Learned at runtime from the first message we successfully send: the literal
# `direction` value Match.com uses for outbound (our own) messages, so inbound
# (from her) messages can be told apart unambiguously.
_OUTBOUND_DIRECTION: str | None = None
_OUTBOUND_HINTS = ("out", "sent", "sender", "self", "mine", "to")

# In-page fetch: same-origin POST to /graphql carries the session cookies.
_FETCH_JS = r"""
async ({ query, variables, opName }) => {
  try {
    const res = await fetch('/graphql', {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'accept': '*/*' },
      credentials: 'include',
      body: JSON.stringify({ operationName: opName, variables, query }),
    });
    const txt = await res.text();
    try { return { ok: res.ok, status: res.status, data: JSON.parse(txt) }; }
    catch (e) { return { ok: false, status: res.status, raw: txt.slice(0, 800) }; }
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}
"""


async def _graphql(page: Any, op_name: str, query: str, variables: dict) -> dict:
    result = await page.evaluate(_FETCH_JS, {"query": query, "variables": variables, "opName": op_name})
    if not isinstance(result, dict) or not result.get("ok"):
        logger.warning("match_api %s failed: %s", op_name, result)
        return {}
    return result.get("data") or {}


def _match_identity(item: dict) -> str:
    return str(item.get("userId") or item.get("userIdHash") or item.get("id") or item.get("handle") or "")


async def fetch_matches(page: Any, page_size: int = 50, max_results: int = 5000) -> list[dict]:
    """Return the full list of mutual matches (each: handle, userId, age, matchText, ...)."""
    variables = {
        "matchType": "Matches",
        "includeLocation": True,
        "pageIndex": 0,
        "pageSize": page_size,
        "maxResults": max_results,
    }
    data = await _graphql(page, "MutualInboxMatches", MUTUAL_INBOX_QUERY, variables)
    inbox = (data.get("mutualInbox") or {}).get("matches") or {}
    items = inbox.get("items") or []
    return [i for i in items if isinstance(i, dict)]


async def fetch_match_counts(page: Any) -> dict:
    """Return Match.com's own connection/match counters."""
    data = await _graphql(page, "Counts", COUNTS_QUERY, {"includeConnectionMatchesCounts": True})
    return (data.get("counts") or {}).get("connectionMatchesCounts") or {}


async def snapshot_match_ids(page: Any) -> set[str]:
    """Set of identities currently in the matches list (baseline for new-match detection)."""
    return {_match_identity(m) for m in await fetch_matches(page) if _match_identity(m)}


async def find_new_matches(page: Any, baseline: set[str]) -> list[dict]:
    """Matches present now that were not in `baseline`."""
    return [m for m in await fetch_matches(page) if _match_identity(m) and _match_identity(m) not in baseline]


# --------------------------------------------------------------------------- #
# Conversations — read message threads + send replies (the messaging RL layer).
# --------------------------------------------------------------------------- #
def is_outbound(direction: str | None) -> bool:
    """True if a message's `direction` means WE sent it (vs her)."""
    if not direction:
        return False
    d = str(direction).lower()
    if _OUTBOUND_DIRECTION is not None:
        return d == _OUTBOUND_DIRECTION.lower()
    return any(h in d for h in _OUTBOUND_HINTS)


async def fetch_conversation(page: Any, user_id: str, page_size: int = 60, max_results: int = 300) -> dict:
    """Return the real conversation thread with one match.

    Shape: {handle, userId, canSendMessage, messages: [{id, direction, text,
    outbound, sent_date, read, read_date}], total}. `outbound` marks our own
    messages; everything else is from her.
    """
    variables = {"userId": str(user_id), "pageIndex": 0, "pageSize": page_size, "maxResults": max_results}
    data = await _graphql(page, "MutualInboxConversationHistory", CONVERSATION_QUERY, variables)
    hist = data.get("mutualInboxConversationHistory") or {}
    mh = hist.get("matchesHistory") or {}
    raw = mh.get("items") or []
    messages = [
        {
            "id": m.get("id"),
            "direction": m.get("direction"),
            "outbound": is_outbound(m.get("direction")),
            "text": m.get("message") or m.get("description") or "",
            "sent_date": m.get("sentDate"),
            "type": m.get("type"),
            "read": bool(m.get("hasRecipientRead")),
            "read_date": m.get("recipientReadDate"),
        }
        for m in raw
        if isinstance(m, dict)
    ]
    messages.sort(key=lambda x: x.get("sent_date") or "")
    return {
        "userId": mh.get("userId") or str(user_id),
        "handle": mh.get("handle") or "",
        "canSendMessage": mh.get("canSendMessage", True),
        "isProfileHidden": mh.get("isProfileHidden", False),
        "isContactBlocked": mh.get("isContactBlocked", False),
        "primaryPhotoUri": mh.get("primaryPhotoUri") or "",
        "total": mh.get("totalItems") or len(messages),
        "messages": messages,
    }


async def send_message(page: Any, recipient_user_id: str, content: str) -> tuple[bool, str]:
    """Send a real reply to a match via MutualInboxSendMessage. Returns (ok, detail)."""
    import datetime as _dt

    global _OUTBOUND_DIRECTION
    sent_date = _dt.datetime.now(_dt.timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
    variables = {
        "content": content[:1000],
        "deleteReceivedLike": False,
        "recipientUserId": str(recipient_user_id),
        "sentDate": sent_date,
    }
    data = await _graphql(page, "MutualInboxSendMessage", SEND_MESSAGE_MUTATION, variables)
    sent = data.get("sendMutualInboxMessage")
    if isinstance(sent, dict) and sent.get("id"):
        # Learn our own outbound direction value for future thread parsing.
        if _OUTBOUND_DIRECTION is None and sent.get("direction"):
            _OUTBOUND_DIRECTION = str(sent["direction"])
            logger.info("Learned outbound direction value: %s", _OUTBOUND_DIRECTION)
        return True, sent.get("id") or "sent"
    logger.warning("send_message failed for %s: %s", recipient_user_id, data)
    return False, "send failed (no message id returned)"
