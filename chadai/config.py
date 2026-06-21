from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    minimax_api_key: str = ""
    hud_api_key: str = ""
    openai_api_key: str = ""
    chadai_app: str = "match"
    chadai_driver: str = "cdp"
    chadai_mode: str = "live"
    chadai_chrome_profile: str = "Profile 2"
    chadai_cdp_url: str = "http://127.0.0.1:9222"
    chadai_attempt_interval: float = 0.0
    chadai_max_swipes_per_hour: int = 60
    chadai_match_timeout: int = 4
    # Conversation / messaging RL loop.
    chadai_reply_autosend: bool = False  # False = generate + log only (safe preview)
    chadai_reply_max_per_pass: int = 6
    chadai_reply_interval: float = 45.0
    chadai_reengage_ghosted: bool = True
    chadai_delay_min: float = 0.0
    chadai_delay_max: float = 0.0
    # Global speed knob (0.0 = slow/human-like typing & long waits,
    # 1.0 = instant typing & minimal waits). Drives the dashboard speed slider
    # and scales every artificial delay in the send/match loop. Mutable at
    # runtime via set_speed() so the slider takes effect without a restart.
    chadai_speed: float = 0.8
    browser_use_allowed_domains: str = "match.com,tinder.com,hinge.co,localhost,127.0.0.1"
    database_url: str = "sqlite:///./chadai.db"
    dashboard_origin: str = "http://localhost:3000"
    llm_model: str = "gpt-5.4-nano"
    openai_base_url: str = "https://api.openai.com/v1"
    tinder_url: str = "https://tinder.com/app/recs"
    match_url: str = "https://www.match.com/home"


settings = Settings()


def set_speed(value: float) -> float:
    """Set the global speed (0.0–1.0) at runtime. Returns the clamped value."""
    settings.chadai_speed = max(0.0, min(1.0, float(value)))
    return settings.chadai_speed


def speed() -> float:
    return max(0.0, min(1.0, settings.chadai_speed))


def typing_char_delay_ms() -> int:
    """Per-character typing delay. ~28ms/char at speed 0 (human ~70 wpm),
    0ms at speed 1 (the JS then sets the whole message instantly)."""
    return int(round(28 * (1.0 - speed())))


def scale_pause(base_seconds: float) -> float:
    """Scale a base pause by speed: full at speed 0, ~5% at speed 1."""
    return base_seconds * (1.0 - 0.95 * speed())


def match_poll_interval() -> float:
    """How often to poll for a new match after a like (0.6s slow → 0.15s fast)."""
    return 0.6 - 0.45 * speed()


def app_feed_url() -> str:
    if settings.chadai_app.lower() == "match":
        return settings.match_url
    return settings.tinder_url
