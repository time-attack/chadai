from __future__ import annotations

import os
import re

from openai import AsyncOpenAI

from chadai.config import settings
from chadai.events import ProfileContext
from chadai.generation.settings import GenSettings

SYSTEM = """You are a guy flirting on a dating app, sending the first message to a woman you matched with. Write ONLY the message (max 300 characters).
Texting style:
- Text like you are flirting on Tinder. Casual, playful, confident, a little bold.
- all lowercase. barely any punctuation. no commas, no dashes, no period at the end.
- simple everyday words, short like a real text. a "lol" or "haha" is fine sometimes but do not force it.
- use ONLY facts from her profile. do not invent details.
- no emoji unless told. no quotes, no markdown. never sound like an AI.
Output ONLY the message."""


def _strip(text: str) -> str:
    text = text.replace("**", "").strip().strip('"').strip("'")
    # Tinder texting: no em/en dashes, just let it flow (don't swap in commas).
    text = text.replace("—", " ").replace("–", " ")
    text = re.sub(r"\s+", " ", text).strip()
    # Texts don't end on a period (keep ... and ! ?).
    text = re.sub(r"(?<!\.)\.$", "", text).strip()
    return text


def _build_prompt(profile: ProfileContext, gen: GenSettings) -> str:
    parts = [
        f"Style: {gen.style} | Energy: {gen.energy} | Opener: {gen.opener_type}",
        f"Max {gen.max_chars} chars. Emoji: {'yes' if gen.use_emoji else 'no'}.",
        "",
        f"Name: {profile.name}" + (f", {profile.age}" if profile.age else ""),
    ]
    if profile.bio:
        parts.append(f"Bio:\n{profile.bio}")
    if profile.prompts:
        parts.append("Prompts:\n" + "\n".join(f"- {p}" for p in profile.prompts))
    if profile.raw_text:
        parts.append(f"Profile details:\n{profile.raw_text[:900]}")
    parts.append("\nWrite the opening message to send with your like.")
    return "\n".join(parts)


async def generate_pickup_line(profile: ProfileContext, gen: GenSettings) -> str:
    # Prefer OpenAI, then fall back to MiniMax (OpenAI-compatible endpoint).
    openai_key = settings.openai_api_key or os.getenv("OPENAI_API_KEY", "")
    minimax_key = settings.minimax_api_key or os.getenv("MINIMAX_API_KEY", "")
    if openai_key:
        api_key = openai_key
        base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        model = os.getenv("OPENAI_MODEL", "gpt-5.4-nano")
    elif minimax_key:
        api_key = minimax_key
        base_url = os.getenv("OPENAI_BASE_URL", settings.openai_base_url)
        model = os.getenv("OPENAI_MODEL", settings.llm_model or "gpt-5.4-nano")
    else:
        raise RuntimeError("OPENAI_API_KEY or MINIMAX_API_KEY required")

    client = AsyncOpenAI(api_key=api_key, base_url=base_url)

    resp = await client.chat.completions.create(
        model=model,
        max_completion_tokens=400,
        temperature=gen.temperature,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": _build_prompt(profile, gen)},
        ],
    )

    line = _strip(resp.choices[0].message.content or "")
    if not line:
        line = "Okay your profile actually made me stop scrolling"

    if not gen.use_emoji:
        line = re.sub(r"[\U0001F300-\U0001FAFF]", "", line).strip()

    if len(line) > gen.max_chars:
        line = line[: gen.max_chars - 3].rsplit(" ", 1)[0] + "..."
    return line
