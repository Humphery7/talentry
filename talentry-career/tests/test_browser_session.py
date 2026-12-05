import asyncio

from services.browser import session as session_module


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
