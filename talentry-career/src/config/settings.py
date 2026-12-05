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
    # A single Gemini call must not be able to stall a request (or a form in
    # "preparing") for minutes when the provider is slow. The SDK retries on
    # its own; these bound both the call and the number of retries. The total
    # (attempts × timeout, plus backoff) stays under the backend's
    # CAREER_TIMEOUT_MS so the user gets a clean "try again" instead of a 504
    # after the API has already given up on the request.
    GEMINI_TIMEOUT_MS: int = 75_000
    GEMINI_ATTEMPTS: int = 2
    # Ranking runs on the lite model: the full flash models are frequently
    # under heavy demand and can take 90s+ to return a 503, which is worse for
    # the user than a fast, reliable list. The prompt does the quality work.
    RANKING_MODEL: str = "gemini-3.5-flash-lite"
    # Optional comma-separated fallbacks for deployments that have capacity on
    # another model. Empty by default so a demand spike cannot stall a refresh.
    RANKING_FALLBACK_MODELS: str = ""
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
    # the site emailed. The page is the only thing the code can be typed into,
    # so closing it early forces the candidate to redo the whole form. Three
    # minutes was shorter than it takes to notice the notification, open the
    # email and paste the code; fifteen gives a person time to act.
    AGENT_CODE_WAIT_SECONDS: int = 900
    AGENT_CODE_POLL_SECONDS: float = 2.0


settings = Settings()
