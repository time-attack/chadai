from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from chadai.events import MatchOutcome


async def wait_for_match_via_evaluate(
    evaluate_fn: Any,
    timeout_seconds: int = 120,
    poll_interval: float = 1.0,
) -> MatchOutcome:
    deadline = asyncio.get_event_loop().time() + timeout_seconds
    while asyncio.get_event_loop().time() < deadline:
        result = await evaluate_fn(
            """
            (() => {
              const body = document.body.innerText || '';
              const matched = /it's a match|you matched|new match/i.test(body);
              const msgSent = !!document.querySelector('[data-chadai-message-sent="true"]');
              const gotReply = !!document.querySelector('[data-chadai-reply="true"]');
              const liked = !!document.querySelector('[data-chadai-liked="true"]');
              return JSON.stringify({ matched, message_sent: msgSent, got_reply: gotReply, like_completed: liked });
            })()
            """
        )
        text = ""
        if isinstance(result, dict):
            text = str((result.get("result") or {}).get("extracted_content", ""))
        else:
            text = str(result)
        try:
            data = json.loads(text) if text.strip().startswith("{") else {}
        except json.JSONDecodeError:
            data = {}
        if not data and text:
            data = {
                "matched": bool(re.search(r"it's a match|you matched", text, re.I)),
                "message_sent": "message_sent" in text.lower(),
                "got_reply": "got_reply" in text.lower(),
                "like_completed": "like_completed" in text.lower(),
            }
        outcome = MatchOutcome(
            matched=bool(data.get("matched")),
            message_sent=bool(data.get("message_sent")),
            got_reply=bool(data.get("got_reply")),
            like_completed=bool(data.get("like_completed")),
        )
        if outcome.matched or outcome.got_reply:
            return outcome
        await asyncio.sleep(poll_interval)

    return MatchOutcome(like_completed=True)
