"""Generate the next conversation reply with the LLM, conditioned on the real
thread, the sampled reply settings, and lessons learned from past ghosting."""

from __future__ import annotations

import os
import re

from openai import AsyncOpenAI

from chadai.config import settings
from chadai.conversation.analyzer import InterestSignal
from chadai.conversation.reply_settings import ReplySettings

SYSTEM = """You are a guy flirting on a dating app, texting back a woman you matched with. Write ONLY the next message to send.
Texting style:
- Text like you are flirting on Tinder. Casual, playful, confident, a little teasing.
- all lowercase. barely any punctuation. no commas, no dashes, no period at the end.
- simple everyday words, short like a real text. a "lol" or "haha" is fine sometimes but do not force it.
- build on what SHE actually said. reference her last message.
- no emoji unless told. no quotes, no markdown. never sound like a bot or an assistant.
- confident, never needy or over-eager. if she goes quiet, stay light and low-pressure, never guilt-trip."""


def _strip(text: str) -> str:
    text = text.replace("**", "").strip().strip('"').strip("'")
    # Tinder texting: no em/en dashes, just let it flow (don't swap in commas).
    text = text.replace("—", " ").replace("–", " ")
    text = re.sub(r"\s+", " ", text).strip()
    # Texts don't end on a period (keep ... and ! ?).
    text = re.sub(r"(?<!\.)\.$", "", text).strip()
    return text


def _build_prompt(sig: InterestSignal, messages: list[dict], rs: ReplySettings, lessons: list[str]) -> str:
    transcript = []
    for m in messages[-12:]:
        who = "Me" if m.get("outbound") else (sig.handle or "Her")
        txt = (m.get("text") or "").strip()
        if txt:
            transcript.append(f"{who}: {txt}")

    guidance = {
        "ask_question": "Ask her one genuine, specific follow-up question.",
        "callback": "Call back to something she said earlier as an inside joke.",
        "tease": "Lightly, playfully tease her — warm, never mean.",
        "make_plans": "Nudge gently toward meeting up / a concrete plan.",
        "share_then_ask": "Share one quick thing about yourself, then ask her something.",
        "compliment": "Give a specific, non-generic compliment, then keep it moving.",
    }.get(rs.tactic, "Keep the conversation going naturally.")

    parts = [
        f"Tone: {rs.tone} | Length: {rs.length} (max {rs.max_chars} chars) | Emoji: {'yes' if rs.use_emoji else 'no'}",
        f"Tactic: {guidance}",
        f"Her interest right now: {sig.interest:.2f} ({sig.status}).",
    ]
    if sig.status in ("ghosted", "dead", "awaiting_her"):
        parts.append(
            "She has gone quiet since your last message. Send a light, fun, zero-pressure "
            "re-engagement that makes it easy and appealing to reply. Do NOT mention that she went quiet."
        )
    if lessons:
        parts.append("Lessons from past chats:\n" + "\n".join(f"- {l}" for l in lessons[:4]))
    parts.append("")
    parts.append("Conversation so far:\n" + ("\n".join(transcript) if transcript else "(no messages yet)"))
    parts.append("\nWrite your next message:")
    return "\n".join(parts)


async def generate_reply(
    sig: InterestSignal, messages: list[dict], rs: ReplySettings, lessons: list[str] | None = None
) -> str:
    openai_key = settings.openai_api_key or os.getenv("OPENAI_API_KEY", "")
    minimax_key = settings.minimax_api_key or os.getenv("MINIMAX_API_KEY", "")
    if openai_key:
        api_key, base_url = openai_key, os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        model = os.getenv("OPENAI_MODEL", "gpt-5.4-nano")
    elif minimax_key:
        api_key, base_url = minimax_key, os.getenv("OPENAI_BASE_URL", settings.openai_base_url)
        model = os.getenv("OPENAI_MODEL", settings.llm_model or "gpt-5.4-nano")
    else:
        raise RuntimeError("OPENAI_API_KEY or MINIMAX_API_KEY required")

    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    resp = await client.chat.completions.create(
        model=model,
        max_completion_tokens=400,
        temperature=rs.temperature,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": _build_prompt(sig, messages, rs, lessons or [])},
        ],
    )
    line = _strip(resp.choices[0].message.content or "")
    if not line:
        line = "okay you have to tell me more about that"
    if not rs.use_emoji:
        line = re.sub(r"[\U0001F300-\U0001FAFF]", "", line).strip()
    if len(line) > rs.max_chars:
        line = line[: rs.max_chars - 3].rsplit(" ", 1)[0] + "..."
    return line
