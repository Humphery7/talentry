"""Browser lifecycle for the auto-apply agent."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from pathlib import Path
from typing import Any

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    async_playwright,
)

from config.settings import settings

from .safety import SUBMIT_GUARD_SCRIPT
from .tools import PageTools

log = logging.getLogger("talentry.browser")

# A screenshot is diagnostic only. Some employer pages never finish painting
# (a hung ad or analytics frame), and an unbounded full-page screenshot would
# then sit on the page's 30s timeout. That is exactly what made a submit look
# like "the site stopped responding" after the click had already gone through.
SCREENSHOT_TIMEOUT_SECONDS = 8.0

# Employer sites ask invisible reCAPTCHA/Cloudflare-style services to score
# every visit. Playwright's bundled Chromium announces itself in ways a real
# browser never does: "HeadlessChrome" in the User-Agent, navigator.webdriver
# === true, no plugins, no window.chrome, and a SwiftShader (software) WebGL
# renderer. A person on a home connection scores as human and sees no
# challenge; the same form in that browser is scored as automation and
# challenged. These patches make the automation surface match an ordinary
# desktop Chrome. They do not solve a CAPTCHA that a person is actually shown;
# they stop the agent being flagged before it gets that far.
STEALTH_SCRIPT = r"""
(() => {
  const define = (obj, prop, value) => {
    try {
      Object.defineProperty(obj, prop, { get: () => value, configurable: true });
    } catch (e) {}
  };

  try {
    Object.defineProperty(Navigator.prototype, 'webdriver', {
      get: () => false, configurable: true,
    });
  } catch (e) {}
  try {
    Object.defineProperty(navigator, 'webdriver', {
      get: () => false, configurable: true,
    });
  } catch (e) {}

  try {
    if (!window.chrome) window.chrome = {};
    if (!window.chrome.runtime) window.chrome.runtime = {};
    if (!window.chrome.app) window.chrome.app = { isInstalled: false };
    if (!window.chrome.csi) window.chrome.csi = function () { return {}; };
    if (!window.chrome.loadTimes) window.chrome.loadTimes = function () { return {}; };
  } catch (e) {}

  try {
    const makePlugin = (name, filename, desc) => {
      const plugin = { name, filename, description: desc, length: 1 };
      plugin[0] = {
        type: 'application/pdf', suffixes: 'pdf',
        description: desc, enabledPlugin: plugin,
      };
      return plugin;
    };
    const list = [
      makePlugin('PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
      makePlugin('Chrome PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
      makePlugin('Chromium PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
      makePlugin('Microsoft Edge PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
      makePlugin('WebKit built-in PDF', 'internal-pdf-viewer', 'Portable Document Format'),
    ];
    list.item = (i) => list[i] || null;
    list.namedItem = (n) => list.find((p) => p.name === n) || null;
    Object.defineProperty(navigator, 'plugins', {
      get: () => list, configurable: true,
    });
    const mimes = [{ type: 'application/pdf' }, { type: 'text/pdf' }];
    mimes.item = (i) => mimes[i] || null;
    mimes.namedItem = (n) => mimes.find((m) => m.type === n) || null;
    Object.defineProperty(navigator, 'mimeTypes', {
      get: () => mimes, configurable: true,
    });
  } catch (e) {}

  define(navigator, 'languages', ['en-US', 'en']);
  define(navigator, 'hardwareConcurrency', 8);
  define(navigator, 'deviceMemory', 8);

  try {
    const patch = (proto) => {
      if (!proto || !proto.getParameter) return;
      const original = proto.getParameter;
      proto.getParameter = function (p) {
        if (p === 37445) return 'Intel Inc.';
        if (p === 37446) return 'Intel Iris OpenGL Engine';
        return original.call(this, p);
      };
    };
    patch(window.WebGLRenderingContext && WebGLRenderingContext.prototype);
    patch(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype);
  } catch (e) {}

  try {
    if (navigator.permissions && navigator.permissions.query) {
      const original = navigator.permissions.query.bind(navigator.permissions);
      navigator.permissions.query = (params) => {
        if (params && params.name === 'notifications') {
          return Promise.resolve({ state: 'prompt', onchange: null });
        }
        return original(params);
      };
    }
  } catch (e) {}
})();
"""

# The Oracle host is in Amsterdam (AS31898). A UTC clock on a Dutch IP is one
# more small mismatch, so keep the timezone aligned with where the browser
# actually is rather than the server's default.
BROWSER_TIMEZONE = "Europe/Amsterdam"


class BrowserSession:
    """One browser, one context, and one page for an application run."""

    def __init__(
        self,
        *,
        headless: bool | None = None,
        channel: str | None = None,
        timeout_ms: int | None = None,
        slow_mo_ms: int | None = None,
        storage_state: str | Path | dict[str, Any] | None = None,
    ) -> None:
        self.headless = (
            settings.PLAYWRIGHT_HEADLESS if headless is None else headless
        )
        resolved_channel = (
            channel if channel is not None else settings.PLAYWRIGHT_CHANNEL
        )
        self.channel = (resolved_channel or "").strip() or None
        self.timeout_ms = (
            settings.PLAYWRIGHT_TIMEOUT_MS if timeout_ms is None else timeout_ms
        )
        self.slow_mo_ms = (
            settings.PLAYWRIGHT_SLOW_MO_MS if slow_mo_ms is None else slow_mo_ms
        )
        self.storage_state = (
            str(storage_state)
            if isinstance(storage_state, Path)
            else storage_state
        )
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._tools: PageTools | None = None

    async def start(self) -> None:
        if self._page is not None and not self._page.is_closed():
            return
        if self._playwright is not None:
            await self.close()
        self._playwright = await async_playwright().start()
        try:
            self._browser = await self._playwright.chromium.launch(
                headless=self.headless,
                channel=self.channel,
                slow_mo=self.slow_mo_ms,
                # Without this, Chromium keeps the automation flag that makes
                # navigator.webdriver true and trips bot checks.
                args=["--disable-blink-features=AutomationControlled"],
            )
            # Match the User-Agent to the engine we are actually running while
            # dropping the "HeadlessChrome" product token.
            version = self._browser.version or "156.0.0.0"
            user_agent = (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                f"(KHTML, like Gecko) Chrome/{version} Safari/537.36"
            )
            self._context = await self._browser.new_context(
                viewport={"width": 1440, "height": 900},
                locale="en-US",
                timezone_id=BROWSER_TIMEZONE,
                user_agent=user_agent,
                storage_state=self.storage_state,
            )
            await self._context.add_init_script(STEALTH_SCRIPT)
            await self._context.add_init_script(SUBMIT_GUARD_SCRIPT)
            self._context.set_default_timeout(self.timeout_ms)
            self._context.set_default_navigation_timeout(self.timeout_ms)
            self._page = await self._context.new_page()
            self._page.set_default_timeout(self.timeout_ms)
            self._page.set_default_navigation_timeout(self.timeout_ms)
        except Exception:
            await self.close()
            raise

    async def close(self) -> None:
        page = self._page
        context = self._context
        browser = self._browser
        playwright = self._playwright
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None
        self._tools = None
        if page is not None and not page.is_closed():
            with suppress(Exception):
                await page.close()
        if context is not None:
            with suppress(Exception):
                await context.close()
        if browser is not None:
            with suppress(Exception):
                await browser.close()
        if playwright is not None:
            with suppress(Exception):
                await playwright.stop()

    async def __aenter__(self) -> BrowserSession:
        await self.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    @property
    def page(self) -> Page:
        if self._page is None:
            raise RuntimeError("Browser session has not started.")
        return self._page

    @property
    def context(self) -> BrowserContext:
        if self._context is None:
            raise RuntimeError("Browser session has not started.")
        return self._context

    @property
    def tools(self) -> PageTools:
        if self._tools is None:
            self._tools = PageTools(self.page, timeout_ms=self.timeout_ms)
        return self._tools

    async def new_page(self) -> Page:
        return await self.context.new_page()

    async def screenshot_jpeg(self) -> bytes:
        try:
            return await asyncio.wait_for(
                self.page.screenshot(
                    type="jpeg",
                    quality=55,
                    full_page=True,
                ),
                timeout=SCREENSHOT_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            log.warning(
                "Screenshot took longer than %.0fs; continuing without it.",
                SCREENSHOT_TIMEOUT_SECONDS,
            )
            return b""
        except Exception:  # noqa: BLE001 - the screenshot is never essential
            log.debug("Could not capture a screenshot.", exc_info=True)
            return b""

    async def render_pdf(self, html: str, path: str | Path) -> None:
        page = await self.context.new_page()
        try:
            await page.set_content(html)
            await page.pdf(
                path=str(path),
                format="A4",
                margin={
                    "top": "18mm",
                    "bottom": "18mm",
                    "left": "16mm",
                    "right": "16mm",
                },
            )
        finally:
            await page.close()

    async def save_storage_state(
        self,
        path: str | Path | None = None,
    ) -> dict[str, Any]:
        return await self.context.storage_state(
            path=str(path) if path is not None else None
        )
