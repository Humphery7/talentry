import asyncio
import os
import sys

import pytest
from playwright.async_api import Error as PlaywrightError

from services.browser import session as session_module

CHANNEL = os.getenv("PLAYWRIGHT_CHANNEL") or (
    "chrome" if sys.platform == "darwin" else None
)


class FakePage:
    def __init__(self, *, delay: float = 0.0, payload: bytes = b"jpeg") -> None:
        self.delay = delay
        self.payload = payload

    async def screenshot(self, **kwargs: object) -> bytes:
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.payload


def test_a_hung_screenshot_does_not_stall_the_agent(monkeypatch) -> None:
    # A page with a never-finishing frame used to hold the submit loop on
    # Playwright's 30s timeout, which surfaced as "the site stopped
    # responding" even though the click had already gone through.
    monkeypatch.setattr(session_module, "SCREENSHOT_TIMEOUT_SECONDS", 0.01)
    session = session_module.BrowserSession()
    session._page = FakePage(delay=10)

    assert asyncio.run(session.screenshot_jpeg()) == b""


def test_a_normal_screenshot_is_returned_unchanged() -> None:
    session = session_module.BrowserSession()
    session._page = FakePage(payload=b"image-bytes")

    assert asyncio.run(session.screenshot_jpeg()) == b"image-bytes"


def test_a_broken_screenshot_is_not_fatal() -> None:
    class BrokenPage:
        async def screenshot(self, **kwargs: object) -> bytes:
            raise RuntimeError("page crashed")

    session = session_module.BrowserSession()
    session._page = BrokenPage()

    assert asyncio.run(session.screenshot_jpeg()) == b""


async def _browser_does_not_advertise_automation() -> None:
    session = session_module.BrowserSession(headless=True, channel=CHANNEL)
    try:
        await session.start()
    except PlaywrightError as exc:
        message = str(exc)
        if (
            "Executable doesn't exist" in message
            or "does not support" in message
            or "missing dependencies" in message
            or "is not found" in message
        ):
            pytest.skip(f"Playwright browser unavailable: {message}")
        raise
    try:
        info = await session.page.evaluate(
            """() => ({
              ua: navigator.userAgent,
              webdriver: navigator.webdriver,
              plugins: navigator.plugins.length,
              hasChrome: typeof window.chrome !== 'undefined',
            })"""
        )
        assert "HeadlessChrome" not in info["ua"]
        assert info["webdriver"] is False
        assert info["plugins"] > 0
        assert info["hasChrome"] is True
    finally:
        await session.close()


def test_browser_does_not_advertise_automation() -> None:
    # Employer sites score the browser before showing a form. A UA that says
    # "HeadlessChrome" and navigator.webdriver === true is what made ordinary
    # forms come back as CAPTCHA challenges while the same form was fine in a
    # person's browser.
    asyncio.run(_browser_does_not_advertise_automation())
