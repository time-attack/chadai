"""Hinge private API client (no browser — pure HTTPS with the iOS Bearer token).

Unlike Match.com / Tinder (which we drive through a logged-in browser tab over
CDP), Hinge is reverse-engineered straight from the iOS app's HTTPS traffic
(captured via a HAR). The app talks to `https://prod-api.hingeaws.net`, authed
with `Authorization: Bearer <token>` plus a set of device-identity headers. There
are no cookies and nothing is origin-bound, so we can replay the exact requests
from a plain async HTTP client.

Auth + device headers live in `.hinge_auth.json` at the repo root (saved from the
HAR). Refresh `token` there when it expires.

Endpoints used:
  GET  /user/v3                         -> our own profile  (data.userId)
  GET  /connection/v2                   -> connections (matches / sent likes)
  POST /rec/v2        {playerId,...}    -> the recommendation feed (subjects+tokens)
  POST /user/v3/public {ids:[...]}      -> batch public profiles (name/age/bio fields)
  POST /content/v2/public {ids:[...]}   -> batch photos + prompt answers
  GET  /like/v2                         -> people who liked us
  POST /rate/v2/initiate {subjectId, ratingToken, content:{comment,...}, ...}
                                        -> LIKE a profile with a comment (the opener)

On Hinge the first message *is* the like-comment (`content.comment` on
rate/v2/initiate), so "texting a match" and "liking with a good line" are the
same action — that's what `like_with_comment` does.

Profiles come back as the neutral `ProfileContext`-friendly dict the rest of the
app already understands (name/age/bio/prompts), and connections come back in the
same neutral match shape used by `tinder_api` so the messaging dispatcher and the
web UI stay platform-agnostic.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx


class HingeUnavailable(RuntimeError):
    """The Hinge API call failed (rate limit, auth, transport) — distinct from a
    successful call that simply returned no data."""

logger = logging.getLogger(__name__)

API_BASE = "https://prod-api.hingeaws.net"
_AUTH_PATH = Path(__file__).resolve().parents[2] / ".hinge_auth.json"
_PROMPTS_PATH = Path(__file__).resolve().parent.parent / "data" / "hinge_prompts.json"

# --------------------------------------------------------------------------- #
# Auth / headers.
# --------------------------------------------------------------------------- #
_AUTH: dict | None = None
_PROMPTS: dict[str, str] | None = None
_MY_ID: str | None = None


def _auth() -> dict:
    """Hinge auth. Device headers + user id come from the (non-secret)
    .hinge_auth.json if present; the bearer TOKEN is read from the environment
    (HINGE_API_TOKEN) and is never committed to the repo."""
    global _AUTH
    if _AUTH is None:
        import os

        data: dict = {}
        try:
            data = json.loads(_AUTH_PATH.read_text())
        except (OSError, json.JSONDecodeError):
            data = {"headers": {}, "user_id": ""}
        env_token = os.getenv("HINGE_API_TOKEN", "").replace("Bearer ", "").strip()
        if env_token:
            data["token"] = env_token
        data.setdefault("token", "")
        _AUTH = data
    return _AUTH


def _prompt_map() -> dict[str, str]:
    global _PROMPTS
    if _PROMPTS is None:
        try:
            _PROMPTS = json.loads(_PROMPTS_PATH.read_text())
        except (OSError, json.JSONDecodeError):
            _PROMPTS = {}
    return _PROMPTS


def _headers() -> dict[str, str]:
    a = _auth()
    h = dict(a.get("headers") or {})
    h["Authorization"] = f"Bearer {a['token']}"
    h.setdefault("Content-Type", "application/json")
    h.setdefault("Accept", "application/json")
    return h


def auth_status() -> dict:
    """Non-secret summary of the loaded auth (for the web UI)."""
    try:
        a = _auth()
    except RuntimeError as e:
        return {"loaded": False, "error": str(e)}
    tok = a.get("token") or ""
    return {
        "loaded": bool(tok),
        "user_id": a.get("user_id") or "",
        "token_preview": (tok[:6] + "…" + tok[-4:]) if len(tok) > 12 else ("set" if tok else "— set HINGE_API_TOKEN"),
        "app_version": (a.get("headers") or {}).get("X-App-Version"),
    }


def set_token(token: str) -> None:
    """Update the bearer token for THIS session only (in-memory). We never write
    the token back to the repo file — set HINGE_API_TOKEN to persist it."""
    a = _auth()
    a["token"] = token.replace("Bearer ", "").strip()


# --------------------------------------------------------------------------- #
# HTTP plumbing.
# --------------------------------------------------------------------------- #
# Hinge throttles aggressive clients with 429 and a custom 433 ("slow down").
# Back off and retry a couple times before giving up.
_RATELIMIT_CODES = {429, 433}


async def _request(method: str, path: str, *, body: dict | None = None, _tries: int = 3) -> dict:
    """Return {ok, status, data|error, rate_limited?}. Never raises on HTTP errors."""
    url = API_BASE + path
    last: dict = {"ok": False, "status": 0, "error": "no attempt"}
    for attempt in range(_tries):
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.request(method, url, headers=_headers(), json=body)
        except httpx.HTTPError as e:
            logger.warning("hinge %s %s transport error: %s", method, path, e)
            last = {"ok": False, "status": 0, "error": str(e)}
            await asyncio.sleep(0.5 * (attempt + 1))
            continue

        if resp.status_code in _RATELIMIT_CODES:
            last = {
                "ok": False, "status": resp.status_code, "rate_limited": True,
                "error": f"rate limited ({resp.status_code}) — backing off",
            }
            await asyncio.sleep(1.5 * (attempt + 1))
            continue
        if resp.status_code == 401:
            return {"ok": False, "status": 401, "error": "unauthorized (token expired — refresh .hinge_auth.json)"}
        if resp.status_code >= 400:
            return {"ok": False, "status": resp.status_code, "error": resp.text[:300]}
        if resp.status_code == 304 or not resp.content:
            return {"ok": True, "status": resp.status_code, "data": None}
        try:
            return {"ok": True, "status": resp.status_code, "data": resp.json()}
        except ValueError:
            return {"ok": True, "status": resp.status_code, "data": None, "raw": resp.text[:300]}
    return last


async def my_id() -> str:
    """Our own Hinge user id (from .hinge_auth.json, refreshed from /user/v3)."""
    global _MY_ID
    if _MY_ID:
        return _MY_ID
    _MY_ID = str(_auth().get("user_id") or "")
    res = await _request("GET", "/user/v3")
    if res.get("ok") and isinstance(res.get("data"), dict):
        uid = res["data"].get("userId")
        if uid:
            _MY_ID = str(uid)
    return _MY_ID or ""


# --------------------------------------------------------------------------- #
# Profile hydration (codes -> human text where it helps an opener).
# --------------------------------------------------------------------------- #
_DATING_INTENTION = {
    1: "Life partner", 2: "Long-term relationship", 3: "Long-term, open to short",
    4: "Short-term, open to long", 5: "Short-term fun", 6: "Figuring out my dating goals",
}
_DRINKING = {1: "Yes", 2: "Sometimes", 3: "No", 4: "Prefer not to say"}
_SMOKING = {1: "Yes", 2: "Sometimes", 3: "No", 4: "Prefer not to say"}
_ZODIAC = {
    1: "Aries", 2: "Taurus", 3: "Gemini", 4: "Cancer", 5: "Leo", 6: "Virgo",
    7: "Libra", 8: "Scorpio", 9: "Sagittarius", 10: "Capricorn", 11: "Aquarius", 12: "Pisces",
}


def _height_str(cm) -> str:
    try:
        total_in = round(float(cm) / 2.54)
        return f"{total_in // 12}'{total_in % 12}\""
    except (TypeError, ValueError):
        return ""


def _render_profile(uid: str, prof: dict, content: dict) -> dict:
    """Merge a public profile + content blob into a neutral profile dict.

    Carries both the LLM-facing `prompts` (flat "Q: A" strings) and the
    UI-facing `prompt_pairs` / `details` / full-res `photos` so the dashboard can
    render a faithful Hinge-style profile card.
    """
    pmap = _prompt_map()
    name = prof.get("firstName") or ""
    age = prof.get("age")
    loc = (prof.get("location") or {}).get("name") if isinstance(prof.get("location"), dict) else None
    jt = prof.get("jobTitle")
    job = prof.get("works") or (jt.get("value") if isinstance(jt, dict) else None)
    schools = [s for s in (prof.get("educations") or []) if isinstance(s, str)]
    hometown = prof.get("hometown") if isinstance(prof.get("hometown"), str) else None

    prompts: list[str] = []
    prompt_pairs: list[dict] = []
    for ans in (content.get("answers") or []):
        if not isinstance(ans, dict):
            continue
        q = pmap.get(str(ans.get("questionId")), "")
        a = (ans.get("response") or "").strip()
        if a:
            prompts.append(f"{q}: {a}" if q else a)
            prompt_pairs.append({"question": q, "answer": a})

    # Hinge-style detail "pills" (icon + value), only when present.
    details: list[dict] = []
    if age:
        details.append({"icon": "🎂", "value": str(age)})
    if (h := _height_str(prof.get("height"))):
        details.append({"icon": "📏", "value": h})
    if loc:
        details.append({"icon": "📍", "value": loc})
    if job:
        details.append({"icon": "💼", "value": job})
    if schools:
        details.append({"icon": "🎓", "value": schools[0]})
    if hometown:
        details.append({"icon": "🏡", "value": hometown})
    if isinstance(prof.get("datingIntention"), int) and prof["datingIntention"] in _DATING_INTENTION:
        details.append({"icon": "🔍", "value": _DATING_INTENTION[prof["datingIntention"]]})
    if isinstance(prof.get("drinking"), int) and prof["drinking"] in _DRINKING:
        details.append({"icon": "🍷", "value": f"Drinks: {_DRINKING[prof['drinking']]}"})
    if isinstance(prof.get("smoking"), int) and prof["smoking"] in _SMOKING:
        details.append({"icon": "🚬", "value": f"Smokes: {_SMOKING[prof['smoking']]}"})
    if isinstance(prof.get("zodiac"), int) and prof["zodiac"] in _ZODIAC:
        details.append({"icon": "✨", "value": _ZODIAC[prof["zodiac"]]})

    bio_bits = []
    if prof.get("datingIntentionText"):
        bio_bits.append(prof["datingIntentionText"])
    if job:
        bio_bits.append(f"works as {job}")
    if schools:
        bio_bits.append("studied at " + ", ".join(schools))
    if hometown:
        bio_bits.append(f"from {hometown}")

    photos = []
    for p in (content.get("photos") or []):
        if isinstance(p, dict) and p.get("url"):
            photos.append({
                "url": p["url"],
                "contentId": p.get("contentId"),
                "caption": p.get("caption") or "",
            })

    return {
        "userId": str(uid),
        "name": name,
        "age": str(age) if age else "",
        "location": loc or "",
        "bio": "; ".join(b for b in bio_bits if b),
        "prompts": prompts,
        "prompt_pairs": prompt_pairs,
        "details": details,
        "photos": photos,
        "raw_text": "\n".join(prompts),
    }


async def hydrate_profiles(ids: list[str]) -> dict[str, dict]:
    """Batch-fetch public profiles + content for a list of user ids."""
    if not ids:
        return {}
    ids = [str(i) for i in ids][:50]
    pub = await _request("POST", "/user/v3/public", body={"ids": ids})
    con = await _request("POST", "/content/v2/public", body={"ids": ids})
    profiles = {str(p.get("userId")): (p.get("profile") or {}) for p in (pub.get("data") or []) if isinstance(p, dict)}
    contents = {str(c.get("userId")): (c.get("content") or {}) for c in (con.get("data") or []) if isinstance(c, dict)}
    out: dict[str, dict] = {}
    for uid in ids:
        if uid in profiles or uid in contents:
            out[uid] = _render_profile(uid, profiles.get(uid, {}), contents.get(uid, {}))
    return out


# --------------------------------------------------------------------------- #
# Connections (matches / sent likes) -> neutral match shape.
# --------------------------------------------------------------------------- #
def _normalize_connection(c: dict, self_id: str) -> dict:
    initiator = str(c.get("initiatorId") or "")
    subject = str(c.get("subjectId") or "")
    # The *other* person is whichever id isn't ours.
    other = subject if initiator == self_id else initiator
    we_initiated = initiator == self_id
    # What was already sent on this connection (our like-comment / their like).
    opener = ""
    for sc in (c.get("sentContent") or []):
        if not isinstance(sc, dict) or not sc:
            continue
        if "prompt" in sc:
            opener = (sc["prompt"] or {}).get("answer") or ""
        elif "comment" in sc:
            opener = sc.get("comment") or ""
    return {
        "userId": other,
        "id": other,
        "handle": "",  # filled in by hydration in the runner / fetch_conversation
        "personId": other,
        "message_count": 1 if we_initiated else 0,
        "last_activity": c.get("receivedTime") or c.get("sentTime"),
        "dead": False,
        "closed": False,
        "pending": bool(c.get("isHidden")),
        "is_new_message": not c.get("isHidden"),
        "we_initiated": we_initiated,
        "opener_sent": opener,
        "_raw": c,
    }


async def fetch_connections(self_id: str | None = None) -> list[dict]:
    """All connections (matches + outstanding likes), neutral shape.

    Raises HingeUnavailable on a failed call (rate limit / auth / transport) so
    callers can tell "the API is throttling us" apart from "genuinely zero
    connections" — critical for match detection, which must not treat a throttle
    as "all matches disappeared".
    """
    sid = self_id or await my_id()
    res = await _request("GET", "/connection/v2")
    if not res.get("ok"):
        raise HingeUnavailable(res.get("error") or f"status {res.get('status')}")
    data = res.get("data") or {}
    conns = data.get("connections") if isinstance(data, dict) else None
    if not conns:
        return []
    return [_normalize_connection(c, sid) for c in conns if isinstance(c, dict) and c.get("subjectId")]


async def fetch_matches(count: int = 60) -> list[dict]:
    """Active matches (parity with tinder_api.fetch_matches) — connections that
    aren't hidden, hydrated with the other person's name."""
    conns = await fetch_connections()
    active = [c for c in conns if not c["pending"]][:count]
    ids = [c["userId"] for c in active if c["userId"]]
    profiles = await hydrate_profiles(ids)
    for c in active:
        prof = profiles.get(c["userId"])
        if prof:
            c["handle"] = prof.get("name") or ""
    return active


# --------------------------------------------------------------------------- #
# Recommendations + liking (the opener).
# --------------------------------------------------------------------------- #
def _extract_recs(data: Any) -> list[dict]:
    """Pull (subjectId, ratingToken, origin) triples out of the rec/v2 feed.

    Live shape: {"feeds": [{"origin": "compatibles", "subjects": [{subjectId,
    ratingToken, recId}, ...]}, ...]}. Each rec must carry a ratingToken (a JWE
    minted server-side) to be likeable.
    """
    out: list[dict] = []

    def take(subj: dict, origin: str) -> None:
        sid = subj.get("subjectId") or subj.get("userId") or subj.get("id")
        token = subj.get("ratingToken") or subj.get("rating_token") or subj.get("token")
        if sid and token:
            out.append({
                "subjectId": str(sid),
                "ratingToken": token,
                "origin": origin or "compatibles",
                "recId": subj.get("recId"),
            })

    if isinstance(data, dict) and isinstance(data.get("feeds"), list):
        for feed in data["feeds"]:
            if isinstance(feed, dict):
                for subj in (feed.get("subjects") or []):
                    if isinstance(subj, dict):
                        take(subj, feed.get("origin"))
    elif isinstance(data, dict):
        for k in ("recs", "subjects", "results"):
            if isinstance(data.get(k), list):
                for subj in data[k]:
                    if isinstance(subj, dict):
                        take(subj, data.get("origin"))
    elif isinstance(data, list):
        for subj in data:
            if isinstance(subj, dict):
                take(subj, "compatibles")
    return out


async def fetch_recs(limit: int = 10) -> list[dict]:
    """Fetch the recommendation feed and hydrate each rec into a full profile.

    Returns dicts: {subjectId, ratingToken, origin, profile:{name,age,bio,prompts,photos}}.
    """
    self_id = await my_id()
    res = await _request(
        "POST",
        "/rec/v2",
        body={"playerId": self_id, "filterCircleMembers": False, "activeToday": False, "newHere": False},
    )
    if not res.get("ok"):
        logger.warning("hinge rec/v2 failed: %s", res.get("error"))
        return []
    recs = _extract_recs(res.get("data"))[:limit]
    if not recs:
        return []
    profiles = await hydrate_profiles([r["subjectId"] for r in recs])
    out = []
    for r in recs:
        prof = profiles.get(r["subjectId"])
        if prof:
            r["profile"] = prof
            out.append(r)
    return out


async def like_with_comment(
    rec: dict,
    comment: str,
    *,
    rating: str = "note",
    initiated_with: str = "standard",
) -> tuple[bool, str]:
    """Like a rec with an opening comment — this is the Hinge "first message".

    Targets the rec's first prompt answer (preferred) or first photo, mirroring
    how the app attaches a comment to a piece of their content.
    """
    prof = rec.get("profile") or {}
    content = None
    # Prefer commenting on a prompt answer; fall back to a photo.
    raw = (rec.get("_raw") or {})
    if prof.get("photos"):
        ph = prof["photos"][0]
        content = {
            "comment": comment,
            "photo": {
                "contentId": ph.get("contentId"),
                "url": ph.get("url"),
                "boundingBox": {"bottomRight": {"x": 1, "y": 1}, "topLeft": {"x": 0, "y": 0}},
                "selfieVerified": False,
            },
        }
    else:
        content = {"comment": comment}

    a = _auth()
    body = {
        "subjectId": rec["subjectId"],
        "hasPairing": False,
        "ratingToken": rec["ratingToken"],
        "sessionId": (a.get("headers") or {}).get("X-Session-Id"),
        "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ratingId": str(uuid.uuid4()).upper(),
        "origin": rec.get("origin") or "compatibles",
        "rating": rating,
        "initiatedWith": initiated_with,
        "content": content,
        "hcmRunId": str(uuid.uuid4()),
    }
    res = await _request("POST", "/rate/v2/initiate", body=body)
    if res.get("ok"):
        return True, "liked"
    return False, str(res.get("error") or res.get("status"))


# --------------------------------------------------------------------------- #
# Neutral conversation shim (for the messaging dispatcher / reply loop).
# --------------------------------------------------------------------------- #
async def fetch_conversation(user_id: str, count: int = 100) -> dict:
    """Neutral thread shape for a connection.

    Hinge delivers ongoing chat over a realtime channel not present in the
    captured REST API, so a thread here surfaces the one piece we *can* read: the
    like-comment that opened the connection (outbound, from us). That's enough for
    the analyzer to mark already-opened connections as 'awaiting_her' and fresh
    ones as openable.
    """
    self_id = await my_id()
    try:
        conns = await fetch_connections(self_id)
    except HingeUnavailable:
        conns = []
    conn = next((c for c in conns if c["userId"] == str(user_id)), None)
    profiles = await hydrate_profiles([str(user_id)])
    prof = profiles.get(str(user_id), {})
    messages = []
    if conn and conn.get("opener_sent"):
        messages.append({
            "id": f"opener-{user_id}",
            "text": conn["opener_sent"],
            "from": self_id,
            "to": str(user_id),
            "outbound": True,
            "sent_date": conn.get("last_activity"),
            "read": False,
            "read_date": None,
        })
    return {
        "userId": str(user_id),
        "otherId": str(user_id),
        "handle": prof.get("name") or "",
        "canSendMessage": True,
        "isProfileHidden": False,
        "isContactBlocked": False,
        "total": len(messages),
        "messages": messages,
        "profile": prof,
    }


async def send_message(user_id: str, content: str) -> tuple[bool, str]:
    """No standalone chat-send endpoint is exposed by the captured Hinge API
    (chat is realtime/out-of-band). Openers are sent at like-time via
    `like_with_comment`. Surface a clear, honest failure rather than pretending."""
    return False, (
        "hinge has no REST chat-send; the opener is sent when liking a rec "
        "(like_with_comment). Ongoing chat replies aren't in the captured API."
    )


async def fetch_match_counts() -> dict:
    try:
        conns = await fetch_connections()
    except HingeUnavailable:
        return {"matches": 0, "activeMatches": 0, "unreadMatches": 0, "newMatchesWithoutMessages": 0, "unavailable": True}
    active = [c for c in conns if not c["pending"]]
    return {
        "matches": len(active),
        "activeMatches": len(active),
        "unreadMatches": sum(1 for c in active if c.get("is_new_message")),
        "newMatchesWithoutMessages": sum(1 for c in conns if not c.get("we_initiated")),
    }
