"""Workable — GET https://apply.workable.com/api/v1/widget/accounts/{account}?details=true"""

from __future__ import annotations

import re
from urllib.parse import urlparse

import httpx

from talentry_crawler.models import Board, Job

_DOMAIN_RE = re.compile(r"^([a-z0-9-]+)\.workable\.com$")
_PATH_RE = re.compile(r"apply\.workable\.com/([^/?#]+)", re.IGNORECASE)
_IGNORE_ACCOUNTS = frozenset(
    {"api", "app", "apply", "www", "help", "support", "status", "resources", "blog", "j"}
)


def account_from_url(board_url: str) -> str | None:
    parsed = urlparse(board_url)
    host = (parsed.hostname or "").lower()
    if host.endswith(".workable.com") and host != "apply.workable.com":
        match = _DOMAIN_RE.fullmatch(host)
        if match and match.group(1) not in _IGNORE_ACCOUNTS:
            return match.group(1)

    match = _PATH_RE.search(board_url)
    if match:
        account = match.group(1).lower()
        if account not in _IGNORE_ACCOUNTS:
            return account
    return None


def _api_url(account: str) -> str:
    return f"https://apply.workable.com/api/v1/widget/accounts/{account}"


def _clean_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _workplace_type(raw: dict) -> str | None:
    value = raw.get("telecommuting")
    if value is True:
        return "remote"
    if isinstance(value, str) and value.strip().lower() == "true":
        return "remote"
    return None


def _one_location(location: dict) -> str | None:
    parts = [
        _clean_text(location.get("city")),
        _clean_text(location.get("region")) or _clean_text(location.get("state")),
        _clean_text(location.get("country")),
    ]
    return ", ".join(part for part in parts if part) or None


def _locations(raw: dict) -> list[str] | None:
    locations: list[str] = []
    seen: set[str] = set()

    raw_locations = raw.get("locations")
    if isinstance(raw_locations, list):
        for location in raw_locations:
            if not isinstance(location, dict):
                continue
            name = _one_location(location)
            if name and name.casefold() not in seen:
                locations.append(name)
                seen.add(name.casefold())

    if not locations:
        name = _one_location(raw)
        if name:
            locations.append(name)

    return locations or None


def _parse_job(raw: dict) -> Job | None:
    shortcode = _clean_text(raw.get("shortcode"))
    url = _clean_text(raw.get("url"))
    if not url and shortcode:
        url = f"https://apply.workable.com/j/{shortcode}"
    if not url:
        return None

    metadata: dict = {}
    for source, target in (
        ("department", "department"),
        ("experience", "experience"),
        ("function", "function"),
        ("industry", "industry"),
        ("education", "education"),
        ("shortcode", "shortcode"),
    ):
        value = raw.get(source)
        if value not in (None, ""):
            metadata[target] = value

    date_posted = _clean_text(raw.get("published_on")) or _clean_text(raw.get("created_at"))

    return Job(
        url=url,
        title=_clean_text(raw.get("title")),
        description=raw.get("description")
        if isinstance(raw.get("description"), str)
        else None,
        locations=_locations(raw),
        employment_type=_clean_text(raw.get("employment_type")),
        workplace_type=_workplace_type(raw),
        date_posted=date_posted,
        metadata=metadata or None,
        external_id=shortcode,
    )


async def discover(board: Board, client: httpx.AsyncClient) -> list[Job]:
    account = (
        board.monitor_config.get("token")
        or board.monitor_config.get("account")
        or account_from_url(board.board_url)
    )
    if not account:
        raise ValueError(
            f"Cannot derive Workable account from {board.board_url!r} "
            "and no token in monitor_config"
        )
    account = str(account).strip()

    response = await client.get(
        _api_url(account), params={"details": "true"}, follow_redirects=True
    )
    if response.status_code in {404, 410}:
        raise LookupError(
            f"Workable board {account!r} returned {response.status_code} (board gone)"
        )
    response.raise_for_status()

    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Workable response must be a JSON object")
    raw_jobs = payload.get("jobs")
    if not isinstance(raw_jobs, list):
        raise ValueError("Workable response must contain a jobs list")

    jobs: list[Job] = []
    for raw in raw_jobs:
        if not isinstance(raw, dict):
            continue
        job = _parse_job(raw)
        if job is not None:
            jobs.append(job)
    return jobs
