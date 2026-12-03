import os
from pathlib import Path
from pydantic_settings import BaseSettings

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")


def get_database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set in talentry-career/.env")
    return url


class Settings(BaseSettings):

    app_name: str = "talentry-career 0.1v"
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    # Ranking is the one place where the model has to weigh a whole profile
    # against many jobs, so it uses the full flash model rather than the lite
    # one. Other features keep GEMINI_MODEL.
    RANKING_MODEL: str = "gemini-3.5-flash"
    # Tried in order when the preferred model is temporarily overloaded. The
    # lite model is last so a demand spike degrades quality rather than failing
    # the refresh outright.
    RANKING_FALLBACK_MODELS: str = (
        "gemini-3.6-flash,gemini-3.7-flash,gemini-3.5-flash-lite"
    )
    # Interview prep should not read like a fixed template. Higher temperature
    # gives each attempt its own wording and question mix; the schema and the
    # retry still keep the output valid.
    INTERVIEW_TEMPERATURE: float = 1.15
    # Encrypts each user's own Gemini key at rest. Must match the backend's
    # AI_KEY_SECRET; changing it makes saved keys unreadable (users re-enter).
    AI_KEY_SECRET: str | None = None
    PLAYWRIGHT_CHANNEL: str | None = None
    PLAYWRIGHT_HEADLESS: bool = True
    PLAYWRIGHT_TIMEOUT_MS: int = 30_000
    PLAYWRIGHT_SLOW_MO_MS: int = 0
    AGENT_MAX_STEPS: int = 20
    AGENT_MAX_ATTEMPTS: int = 3
    AGENT_POLL_SECONDS: float = 5.0
    AGENT_STALE_MINUTES: int = 5
    # How long one worker may hold an employer page open waiting for the code
    # the site emailed. The worker is busy for this long, so keep it short.
    AGENT_CODE_WAIT_SECONDS: int = 180
    AGENT_CODE_POLL_SECONDS: float = 2.0


settings = Settings()
