from __future__ import annotations

import re
from chadai.events import ProfileContext


def parse_profile_from_text(text: str, profile_id: str = "unknown", name: str = "Unknown") -> ProfileContext:
    bio = text.strip()
    interests: list[str] = []
    vibe_tags: list[str] = []

    lower = bio.lower()
    keywords = {
        "dog": "dog_lover",
        "coffee": "coffee",
        "travel": "travel",
        "hiking": "outdoors",
        "music": "music",
        "food": "foodie",
        "wine": "wine",
        "gym": "fitness",
        "books": "reader",
    }
    for word, tag in keywords.items():
        if word in lower:
            interests.append(word)
            vibe_tags.append(tag)

    if "?" in bio:
        vibe_tags.append("conversational")

    return ProfileContext(
        profile_id=profile_id,
        name=name,
        bio=bio,
        interests=interests,
        vibe_tags=vibe_tags,
    )


def fill_template(template: str, profile: ProfileContext) -> str:
    interest = profile.interests[0] if profile.interests else "that"
    vibe = profile.vibe_tags[0] if profile.vibe_tags else "main character"
    bio_detail = profile.bio[:60] if profile.bio else "your profile"
    name = profile.name

    filled = template.format(
        interest=interest,
        vibe=vibe,
        bio_detail=bio_detail,
        name=name,
        prompt_question="pineapple on pizza",
        funny_answer="yes",
    )
    return re.sub(r"\s+", " ", filled).strip()
