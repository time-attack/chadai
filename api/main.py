from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from fastapi import Body, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from chadai.config import settings
from chadai.conversation.runner import conversation_orchestrator
from chadai.db import get_stats, init_db, list_attempts
from chadai.events import subscribe, unsubscribe
from chadai.hud.rl_logger import get_training_stats, submit_for_hud_training
from chadai.orchestrator import orchestrator, resolve_stuck_match, run_live_attempt

app = FastAPI(title="ChadAI")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_SHOTS_DIR = Path("screenshots")
_SHOTS_DIR.mkdir(exist_ok=True)
app.mount("/shots", StaticFiles(directory=str(_SHOTS_DIR)), name="shots")


def _shot_url(path: str | None) -> str | None:
    if not path:
        return None
    return "/shots/" + os.path.basename(path)


def _parse_gen(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None


def _serialize(r) -> dict:
    return {
        "id": r.id,
        "profile_id": r.profile_id,
        "name": r.profile_name,
        "age": getattr(r, "age", "") or "",
        "app": getattr(r, "app", "") or "",
        "bio": r.bio or "",
        "line": r.filled_line or "",
        "matched": bool(r.matched),
        "sent": bool(r.message_sent),
        "got_reply": bool(r.got_reply),
        "reward": r.reward,
        "gen_settings": _parse_gen(r.gen_settings),
        "mode": r.mode,
        "screenshot": _shot_url(r.screenshot_path),
        "photo_url": getattr(r, "photo_url", "") or "",
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


@app.on_event("startup")
async def startup() -> None:
    init_db()


@app.get("/api/state")
async def state():
    stats = get_stats()
    rows = list_attempts(limit=15)
    from chadai.runtime import agent_state

    return {
        "stats": stats,
        "running": orchestrator.running,
        "reply_running": conversation_orchestrator.running,
        "active_agent": agent_state.owner,  # "swipe" | "reply" | null
        "speed": settings.chadai_speed,
        "recent": [_serialize(r) for r in rows],
    }


@app.post("/api/speed")
async def set_speed_endpoint(payload: dict = Body(...)):
    """Set the global speed knob (0.0–1.0) live — drives the dashboard slider.
    Higher = instant typing and minimal waits between like/send/match."""
    from chadai.config import set_speed

    value = set_speed(payload.get("speed", settings.chadai_speed))
    return {"speed": value}


@app.get("/api/attempts")
async def attempts(limit: int = 5000, matched: bool | None = None, sent: bool | None = None, q: str = ""):
    rows = list_attempts(limit=10000)
    items = [_serialize(r) for r in rows]
    if matched is not None:
        items = [i for i in items if i["matched"] == matched]
    if sent is not None:
        items = [i for i in items if i["sent"] == sent]
    if q:
        ql = q.lower()
        items = [i for i in items if ql in (i["name"] or "").lower() or ql in (i["line"] or "").lower()]
    return {"items": items[:limit], "total": len(items)}


@app.get("/api/profiles")
async def profiles():
    rows = list_attempts(limit=2000)
    by: dict[str, dict] = {}
    for r in rows:  # rows are newest-first
        key = r.profile_id or r.profile_name or f"row-{r.id}"
        p = by.get(key)
        if p is None:
            p = by[key] = {
                "profile_id": r.profile_id,
                "name": r.profile_name,
                "age": getattr(r, "age", "") or "",
                "bio": r.bio or "",
                "attempts": 0,
                "matched": 0,
                "sent": 0,
                "best_reward": 0.0,
                "last_line": r.filled_line or "",
                "last_seen": r.created_at.isoformat() if r.created_at else None,
                "screenshot": _shot_url(r.screenshot_path),
                "photo_url": getattr(r, "photo_url", "") or "",
            }
        p["attempts"] += 1
        p["matched"] += 1 if r.matched else 0
        p["sent"] += 1 if r.message_sent else 0
        p["best_reward"] = max(p["best_reward"], r.reward or 0.0)
        # keep the most recent real photo for this person
        if not p.get("photo_url") and getattr(r, "photo_url", ""):
            p["photo_url"] = r.photo_url
    items = sorted(by.values(), key=lambda x: x["last_seen"] or "", reverse=True)
    return {"items": items, "total": len(items)}


@app.get("/api/memory")
async def memory_status():
    from chadai.memory.wins import memory

    return memory.summary()


@app.get("/api/hud")
async def hud_status():
    return {
        "training": get_training_stats(),
        "next_step": await submit_for_hud_training(),
    }


@app.post("/api/start")
async def start():
    from chadai.runtime import agent_state

    ok = await orchestrator.start()
    if not ok:
        return {"running": orchestrator.running, "error": f"{agent_state.owner} agent is already running"}
    return {"running": True}


@app.post("/api/stop")
async def stop():
    """Stop the swipe agent wherever it runs — this API's own loop OR the
    separate run.sh self-play bot process (killed via the PID in the lock file)."""
    from chadai.runtime import SWIPE, _pid_alive, agent_state, clear, force_kill, stop_owner

    # If THIS process owns the loop, stop it in-memory (also releases the lock).
    if orchestrator.running:
        await orchestrator.stop()

    # If another process (the bot) owns the global lock, terminate it.
    info = stop_owner(SWIPE)
    if info.get("signaled"):
        for _ in range(10):  # up to ~1s for graceful SIGTERM
            await asyncio.sleep(0.1)
            if not _pid_alive(info["pid"]):
                break
        if _pid_alive(info["pid"]):
            force_kill(info["pid"])  # escalate
        clear()

    return {"running": orchestrator.running, "active_agent": agent_state.owner, "stopped_pid": info.get("pid")}


@app.post("/api/recording")
async def upload_recording(payload: dict = Body(...)):
    from chadai.browser.recording_runner import recording_info, save_recording

    path = save_recording(payload)
    return {"saved": str(path), "summary": recording_info()}


@app.post("/api/recording/pull")
async def pull_recording():
    from fastapi.responses import JSONResponse

    from chadai.browser.recording_runner import pull_recording_from_browser, recording_info

    try:
        payload = await pull_recording_from_browser()
    except Exception as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": str(e),
                "hint": "Quit Chrome, run: ./scripts/start_chrome_cdp.sh then POST again",
            },
        )
    if not payload:
        return {"error": "No recording in Chrome localStorage. Run __chadRecord.export() first."}
    return {"summary": recording_info(), "steps": len(payload.get("steps", []))}


@app.get("/api/recording")
async def get_recording_info():
    from chadai.browser.recording_runner import recording_info

    return recording_info()


@app.post("/api/resolve-match")
async def resolve_match():
    return await resolve_stuck_match()


@app.get("/api/dms")
async def dms(limit: int = 60):
    """The REAL match list straight from Match.com (no fabrication): each match's
    handle, photo, and unread state. Threads are loaded per-match on demand via
    /api/conversations/{user_id}."""
    from chadai.browser import messaging
    from chadai.config import app_feed_url

    try:
        await messaging.ensure_recs_page(app_feed_url())
        matches = await messaging.get_all_matches()
    except Exception as e:
        return {"items": [], "error": str(e)}

    items = []
    for m in matches[:limit]:
        uid = str(m.get("userId") or m.get("userIdHash") or m.get("id") or "")
        name = (m.get("handle") or "").strip()
        if not uid or not name:
            continue
        preview = (m.get("matchText") or "").strip()
        items.append({
            "id": uid,
            "name": name,
            "age": m.get("age") or "",
            "photo": m.get("primaryPhotoUri") or m.get("primaryPhotoThumbnailUri") or "",
            "unread": bool(m.get("isUnread") or m.get("isYourTurn")),
            "preview": preview,
            "outbound_preview": preview.startswith("You:") or preview.startswith("you:"),
        })
    return {"items": items, "total": len(items)}


@app.get("/api/dms/{user_id}")
async def dm_thread(user_id: str):
    """The REAL message thread with one match, from Match.com."""
    from chadai.browser import messaging

    try:
        convo = await messaging.fetch_conversation(user_id)
    except Exception as e:
        return {"id": user_id, "messages": [], "error": str(e)}
    msgs = [
        {"from": "me" if x.get("outbound") else "her", "text": (x.get("text") or "").strip()}
        for x in convo.get("messages", [])
        if (x.get("text") or "").strip()
    ]
    return {
        "id": user_id,
        "name": convo.get("handle") or "",
        "photo": convo.get("primaryPhotoUri") or "",
        "messages": msgs,
    }


@app.post("/api/uber")
async def send_uber(payload: dict = Body(...)):
    """Request an Uber to her address via Uber's Guest Rides API.

    Scaffolded — it builds and (when credentials exist) sends the real request to
    https://api.uber.com/v1/guests/trips. Set these env vars to go live:
      UBER_API_TOKEN          server (OAuth) token with the guest_trips scope
      UBER_PICKUP_ADDRESS     your address (the pickup origin)
    Without a token it returns the exact request it WOULD send (no-op), so the
    button works end-to-end in the demo without any setup.
    """
    import os

    name = (payload.get("name") or "Guest").strip()
    dropoff = (payload.get("address") or payload.get("location") or "").strip()
    pickup = os.getenv("UBER_PICKUP_ADDRESS", "").strip()

    trip = {
        "guest": {"first_name": name.split(" ")[0], "phone_number": payload.get("phone", "")},
        "pickup": {"address": pickup or "(your saved address)"},
        "dropoff": {"address": dropoff or "(her address from the conversation)"},
        "product": payload.get("product", "uberx"),
    }

    token = os.getenv("UBER_API_TOKEN", "")
    if not token:
        return {
            "ok": True,
            "configured": False,
            "message": f"🚗 Uber queued for {name} (demo — no token set)",
            "would_send": {"url": "https://api.uber.com/v1/guests/trips", "body": trip},
            "hint": "Set UBER_API_TOKEN + UBER_PICKUP_ADDRESS to send real rides.",
        }

    import httpx

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.post(
                "https://api.uber.com/v1/guests/trips",
                json=trip,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            )
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text
        return {"ok": r.status_code < 300, "configured": True, "status": r.status_code,
                "message": f"🚗 Uber sent to {name}" if r.status_code < 300 else "Uber request failed",
                "response": body}
    except Exception as e:
        return {"ok": False, "configured": True, "message": f"Uber request error: {e}"}


@app.get("/api/peek")
async def peek():
    from chadai.browser.driver import eval_js, get_session
    from chadai.config import app_feed_url, settings

    if settings.chadai_app.lower() == "match":
        from chadai.browser import match_com as platform
    else:
        from chadai.browser import tinder as platform

    await get_session()
    await platform.ensure_recs_page(app_feed_url())
    profile = await platform.extract_current_profile()
    url = await eval_js("window.location.href")
    snippet = await eval_js("document.body.innerText.slice(0, 1500)")
    return {"app": settings.chadai_app, "url": url, "body": snippet, "profile": profile.to_dict()}


@app.post("/api/once")
async def once():
    from chadai.runtime import SWIPE, agent_state

    # A one-shot also drives the shared browser tab — refuse if a loop owns it.
    if not agent_state.try_acquire(SWIPE):
        return {"error": f"{agent_state.owner} agent is running — stop it before a one-shot"}
    try:
        reward, outcome, line, gen = await run_live_attempt()
        return {"reward": reward, "line": line, "matched": outcome.matched, "gen_settings": gen}
    finally:
        # Only release if the swipe *loop* isn't the long-term owner.
        if not orchestrator.running:
            agent_state.release(SWIPE)


# --------------------------------------------------------------------------- #
# Conversations / messaging RL loop.
# --------------------------------------------------------------------------- #
def _serialize_turn(r) -> dict:
    return {
        "id": r.id,
        "user_id": r.user_id,
        "handle": r.handle,
        "her_msgs_before": r.her_msgs_before,
        "my_msgs_before": r.my_msgs_before,
        "last_inbound": r.last_inbound_text or "",
        "reply": r.reply_text or "",
        "reply_settings": _parse_gen(r.reply_settings),
        "interest_before": r.interest_before,
        "interest_after": r.interest_after,
        "status_before": r.status_before,
        "sent": bool(r.sent),
        "got_reply": bool(r.got_reply),
        "ghosted": bool(r.ghosted),
        "resolved": bool(r.resolved),
        "dry_run": bool(r.dry_run),
        "reward": r.reward,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


@app.get("/api/conversations")
async def conversations():
    from chadai.conversation.reply_settings import reply_policy
    from chadai.conversation.runner import last_state
    from chadai.db import get_conversation_stats, list_reply_turns

    return {
        "stats": get_conversation_stats(),
        "running": conversation_orchestrator.running,
        "autosend": settings.chadai_reply_autosend,
        "analyzed": last_state().get("analyzed", []),
        "last_pass": last_state().get("summary", {}),
        "last_pass_ts": last_state().get("ts"),
        "turns": [_serialize_turn(r) for r in list_reply_turns(limit=80)],
        "reply_policy": reply_policy.stats(),
        "reply_best": reply_policy._best.to_dict(),
    }


@app.get("/api/conversations/{user_id}")
async def conversation_thread(user_id: str):
    from chadai.browser import messaging as platform
    from chadai.conversation.analyzer import analyze

    convo = await platform.fetch_conversation(user_id)
    sig = analyze(convo)
    return {"thread": convo, "analysis": sig.to_dict()}


@app.post("/api/reply/start")
async def reply_start():
    from chadai.conversation.runner import conversation_orchestrator
    from chadai.runtime import agent_state

    ok = await conversation_orchestrator.start()
    if not ok:
        return {"running": conversation_orchestrator.running, "error": f"{agent_state.owner} agent is already running"}
    return {"running": True, "autosend": settings.chadai_reply_autosend}


@app.post("/api/reply/stop")
async def reply_stop():
    from chadai.conversation.runner import conversation_orchestrator

    await conversation_orchestrator.stop()
    return {"running": False}


@app.post("/api/reply/once")
async def reply_once(dry_run: bool | None = None):
    from chadai.conversation.runner import conversation_orchestrator, run_reply_pass
    from chadai.runtime import REPLY, agent_state

    if not agent_state.try_acquire(REPLY):
        return {"error": f"{agent_state.owner} agent is running — stop it before a reply pass"}
    try:
        return await run_reply_pass(dry_run=dry_run)
    finally:
        if not conversation_orchestrator.running:
            agent_state.release(REPLY)


# --------------------------------------------------------------------------- #
# Hinge — recommendation feed + like-with-comment loop (its own RL pass).
# --------------------------------------------------------------------------- #
@app.get("/api/hinge/state")
async def hinge_state():
    from chadai.browser import hinge_api
    from chadai.hinge_runner import activity_log, hinge_orchestrator, last_state
    from chadai.runtime import agent_state

    return {
        "auth": hinge_api.auth_status(),
        "running": hinge_orchestrator.running,
        "active_agent": agent_state.owner,
        "autosend": settings.chadai_reply_autosend,
        "last_pass": last_state().get("summary", {}),
        "last_pass_ts": last_state().get("ts"),
        "recs": last_state().get("recs", []),
        "matches": last_state().get("matches", []),
        "log": activity_log()[-80:],
    }


@app.get("/api/hinge/log")
async def hinge_log():
    from chadai.hinge_runner import activity_log

    return {"log": activity_log()}


@app.post("/api/hinge/token")
async def hinge_set_token(payload: dict = Body(...)):
    from chadai.browser import hinge_api

    token = payload.get("token", "")
    if not token:
        return {"error": "token required"}
    hinge_api.set_token(token)
    return {"auth": hinge_api.auth_status()}


@app.post("/api/hinge/once")
async def hinge_once(dry_run: bool | None = None):
    from chadai.hinge_runner import hinge_orchestrator, run_hinge_pass
    from chadai.runtime import SWIPE, agent_state

    if not agent_state.try_acquire(SWIPE):
        return {"error": f"{agent_state.owner} agent is running — stop it before a hinge pass"}
    try:
        return await run_hinge_pass(dry_run=dry_run)
    finally:
        if not hinge_orchestrator.running:
            agent_state.release(SWIPE)


@app.post("/api/hinge/start")
async def hinge_start():
    from chadai.hinge_runner import hinge_orchestrator
    from chadai.runtime import agent_state

    ok = await hinge_orchestrator.start()
    if not ok:
        return {"running": hinge_orchestrator.running, "error": f"{agent_state.owner} agent is already running"}
    return {"running": True, "autosend": settings.chadai_reply_autosend}


@app.post("/api/hinge/stop")
async def hinge_stop():
    """Stop the Hinge loop — in-process if this API owns it, else SIGTERM the
    external bot that holds the swipe lock (same mechanism as /api/stop)."""
    from chadai.hinge_runner import hinge_orchestrator
    from chadai.runtime import SWIPE, _pid_alive, agent_state, clear, force_kill, stop_owner

    if hinge_orchestrator.running:
        await hinge_orchestrator.stop()
    info = stop_owner(SWIPE)
    if info.get("signaled"):
        for _ in range(10):
            await asyncio.sleep(0.1)
            if not _pid_alive(info["pid"]):
                break
        if _pid_alive(info["pid"]):
            force_kill(info["pid"])
        clear()
    return {"running": hinge_orchestrator.running, "active_agent": agent_state.owner}


@app.websocket("/ws")
async def ws_live(websocket: WebSocket):
    await websocket.accept()
    q = subscribe()
    try:
        while True:
            try:
                event = await asyncio.wait_for(q.get(), timeout=25.0)
                await websocket.send_text(json.dumps(event))
            except asyncio.TimeoutError:
                await websocket.send_text(json.dumps({"type": "ping"}))
    except WebSocketDisconnect:
        pass
    finally:
        unsubscribe(q)
