import asyncio
import os
import sys
from pathlib import Path

import pytest
from playwright.async_api import Error as PlaywrightError

from services.agent_applications.form import build_observation
from services.browser import BrowserSession, ElementInfo, PageInspection, PageTools

CHANNEL = os.getenv("PLAYWRIGHT_CHANNEL") or (
    "chrome" if sys.platform == "darwin" else None
)

HTML = """
<!doctype html>
<html>
  <head><title>Application</title></head>
  <body>
    <h1>Apply</h1>
    <form>
      <label for="name">Full name</label>
      <input id="name" name="name" placeholder="Your name" required>
      <label for="email">Email</label>
      <input id="email" type="email" name="email">
      <label for="company">Company</label>
      <input id="company" role="combobox" name="company" aria-expanded="false">
      <div id="custom-select" role="combobox" aria-expanded="false" tabindex="0">
        Choose an option
      </div>
      <label for="country">Country</label>
      <select id="country" name="country">
        <option value="">Choose a country</option>
        <option value="us">United States</option>
        <option value="ca">Canada</option>
      </select>
      <label><input id="remote" type="checkbox" name="remote"> Remote</label>
      <label id="newsletter-label">
        <input id="newsletter" type="checkbox" name="newsletter"
          style="display:none"> Newsletter
      </label>
      <div id="custom-check" role="checkbox" aria-checked="false" tabindex="0"
        onclick="this.setAttribute('aria-checked',
          this.getAttribute('aria-checked') === 'true' ? 'false' : 'true')">
        Custom option
      </div>
      <ul>
        <li class="application-question custom-question">
          <div>
            <div class="application-label full-width multiple-choice">
              <div class="text">Are you based in Portugal?</div>
            </div>
            <div class="application-field full-width required-field">
              <ul data-qa="multiple-choice">
                <li>
                  <label><input id="portugal-yes" type="radio"
                    name="cards[example][field0]" value="Yes" required> Yes</label>
                </li>
                <li>
                  <label><input id="portugal-no" type="radio"
                    name="cards[example][field0]" value="No" required> No</label>
                </li>
              </ul>
            </div>
          </div>
        </li>
      </ul>
      <label for="cv">CV</label>
      <input id="cv" type="file" name="cv" accept=".pdf">
      <input id="hidden-cv" type="file" name="hidden_cv" style="display:none">
      <button id="click-me" type="button"
        onclick="document.getElementById('status').textContent='clicked'">
        Click me
      </button>
      <p id="status"></p>
    </form>
    <a href="https://example.com" id="site">Company site</a>
    <div id="shadow-host"></div>
    <iframe srcdoc="<label>Frame field <input name='frame'></label>"></iframe>
    <script>
      const host = document.getElementById('shadow-host');
      const root = host.attachShadow({ mode: 'open' });
      root.innerHTML = '<label>Shadow field <input name="shadow"></label>';
    </script>
  </body>
</html>
"""


def find(inspection: PageInspection, **matches: object) -> ElementInfo:
    for element in inspection.elements:
        if all(getattr(element, key) == value for key, value in matches.items()):
            return element
    raise AssertionError(f"No element matched {matches}")


async def _exercise(tmp_path: Path) -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(HTML)
        await page.wait_for_timeout(100)
        tools = session.tools

        inspection = await tools.inspect_page()
        assert inspection.title == "Application"
        assert inspection.ready_state in {"interactive", "complete"}
        assert "Apply" in inspection.text
        ids = [element.id for element in inspection.elements]
        assert len(ids) == len(set(ids))

        observation = build_observation(inspection)
        by_label = {field.label: field for field in observation.fields}
        assert by_label["Full name"].action == "fill"
        assert by_label["Company"].action == "combobox"
        assert by_label["Country"].action == "select"
        assert by_label["Remote"].action == "checkbox"
        assert by_label["Newsletter"].action == "click"
        assert by_label["Custom option"].action == "click"
        assert by_label["CV"].action == "upload"
        assert by_label["Are you based in Portugal?"].kind == "radio"
        assert by_label["Shadow field"].action == "fill"
        assert by_label["Frame field"].action == "fill"
        assert [button.text for button in observation.buttons] == [
            "Click me",
            "Company site",
        ]

        name = find(inspection, name="name")
        assert name.label == "Full name"
        assert name.type == "text"
        assert name.required is True

        email = find(inspection, name="email")
        assert email.type == "email"

        company = find(inspection, name="company")
        assert company.role == "combobox"

        custom_select = find(
            inspection,
            role="combobox",
            text="Choose an option",
        )

        country = find(inspection, name="country")
        assert country.tag == "select"
        assert [option.label for option in country.options or []] == [
            "Choose a country",
            "United States",
            "Canada",
        ]

        remote = find(inspection, name="remote")
        assert remote.type == "checkbox"
        assert remote.label == "Remote"

        cv = find(inspection, name="cv")
        assert cv.type == "file"
        assert cv.accept == ".pdf"

        button = find(inspection, text="Click me")
        link = find(inspection, text="Company site")
        assert link.href == "https://example.com/"

        shadow = find(inspection, name="shadow")
        assert shadow.label == "Shadow field"
        assert shadow.frame_index == 0

        frame_field = find(inspection, name="frame")
        assert frame_field.label == "Frame field"
        frame = next(frame for frame in page.frames if frame != page.main_frame)
        assert frame_field.frame_index == page.frames.index(frame)
        assert any(
            item.index == frame_field.frame_index and not item.is_main
            for item in inspection.frames
        )

        result = await tools.fill_field(name.id, "Ada Lovelace")
        assert result.ok, result.message
        assert await page.locator("#name").input_value() == "Ada Lovelace"

        result = await tools.fill_field(company.id, "Acme")
        assert result.ok, result.message
        assert await page.locator("#company").input_value() == "Acme"

        result = await tools.press_key(name.id, "Tab")
        assert result.ok, result.message
        assert await page.evaluate("document.activeElement.name") == "email"

        result = await tools.select_option(country.id, "Canada")
        assert result.ok, result.message
        assert await page.locator("#country").input_value() == "ca"

        result = await tools.set_checked(remote.id, True)
        assert result.ok, result.message
        assert await page.locator("#remote").is_checked()

        result = await tools.set_checked(remote.id, False)
        assert result.ok, result.message
        assert not await page.locator("#remote").is_checked()

        newsletter_label = find(inspection, tag="label", label="Newsletter")
        assert newsletter_label.visible is True
        assert newsletter_label.type == "checkbox"
        assert newsletter_label.checked is False
        result = await tools.click_element(newsletter_label.id)
        assert result.ok, result.message
        assert await page.locator("#newsletter").is_checked()

        custom = find(inspection, role="checkbox", text="Custom option")
        assert custom.checked is False
        result = await tools.click_element(custom.id)
        assert result.ok, result.message
        assert (
            await page.locator("#custom-check").get_attribute("aria-checked")
            == "true"
        )

        cv_file = tmp_path / "cv.pdf"
        cv_file.write_bytes(b"%PDF-1.4 test")
        result = await tools.upload_file(cv.id, cv_file)
        assert result.ok, result.message
        assert await page.locator("#cv").evaluate("el => el.files.length") == 1

        hidden_cv = find(inspection, name="hidden_cv")
        assert hidden_cv.visible is False
        result = await tools.upload_file(hidden_cv.id, cv_file)
        assert result.ok, result.message
        assert (
            await page.locator("#hidden-cv").evaluate("el => el.files.length") == 1
        )

        result = await tools.fill_field(shadow.id, "shadow value")
        assert result.ok, result.message
        assert (
            await page.locator("#shadow-host").evaluate(
                "el => el.shadowRoot.querySelector('input').value"
            )
            == "shadow value"
        )

        result = await tools.fill_field(frame_field.id, "frame value")
        assert result.ok, result.message
        assert await frame.locator("input[name=frame]").input_value() == "frame value"

        result = await tools.click_element(button.id)
        assert result.ok, result.message
        assert await page.locator("#status").inner_text() == "clicked"

        result = await tools.fill_field(custom_select.id, "Acme")
        assert not result.ok
        assert "custom dropdown" in result.message

        result = await tools.fill_field("missing", "value")
        assert not result.ok
        assert "Unknown element id" in result.message

        result = await tools.navigate("file:///tmp/nope")
        assert not result.ok
        assert "http and https" in result.message

        state = await session.save_storage_state()
        assert "cookies" in state

        again = await tools.inspect_page()
        assert find(again, name="name").id == name.id
        assert find(again, tag="label", label="Newsletter").checked is True
        assert find(again, role="checkbox", text="Custom option").checked is True
    finally:
        await session.close()


def test_browser_tools(tmp_path: Path) -> None:
    asyncio.run(_exercise(tmp_path))


REDRAW_HTML = """
<!doctype html>
<html>
  <body>
    <form>
      <label for="first">First Name</label>
      <input id="first" name="first_name" autocomplete="given-name">
      <label for="last">Last Name</label>
      <input id="last" name="last_name" autocomplete="family-name">
    </form>
  </body>
</html>
"""


async def _fill_after_a_redraw() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(REDRAW_HTML)
        tools = session.tools
        inspection = await tools.inspect_page()
        first = find(inspection, name="first_name")

        # A client-side framework replaces the node after the page was read,
        # which is what makes the form look like it vanished mid-run.
        await page.evaluate(
            """() => {
                const old = document.getElementById('first');
                old.replaceWith(old.cloneNode(true));
            }"""
        )

        result = await tools.fill_field(first.id, "Ada")
        assert result.ok, result.message
        assert await page.locator("#first").input_value() == "Ada"

        # The restored id still names the same control for the next action.
        result = await tools.fill_field(first.id, "Grace")
        assert result.ok, result.message
        assert await page.locator("#first").input_value() == "Grace"
    finally:
        await session.close()


def test_a_field_replaced_by_a_redraw_is_filled() -> None:
    asyncio.run(_fill_after_a_redraw())


SLOW_COMBOBOX_HTML = """
<!doctype html>
<html>
  <body>
    <label for="hear">How did you hear about this job?</label>
    <input id="hear" role="combobox" aria-expanded="false">
    <div id="hear-menu" role="listbox" style="display:none">
      <div role="option">Indeed</div>
      <div role="option">LinkedIn</div>
    </div>
    <script>
      let clicks = 0;
      const input = document.getElementById('hear');
      const menu = document.getElementById('hear-menu');
      input.addEventListener('click', () => {
        clicks += 1;
        // Ignore the first click, like a widget that has not hydrated yet.
        if (clicks < 2) return;
        menu.style.display = 'block';
        input.setAttribute('aria-controls', 'hear-menu');
        input.setAttribute('aria-expanded', 'true');
      });
    </script>
  </body>
</html>
"""


async def _open_slow_combobox() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(SLOW_COMBOBOX_HTML)
        tools = session.tools
        inspection = await tools.inspect_page()
        target = find(inspection, tag="input")

        # The first click does nothing; retrying must still find the choices.
        options = await tools.combobox_options(target.id)
        assert options == ["Indeed", "LinkedIn"]

        result = await tools.select_combobox(target.id, "LinkedIn")
        assert result.ok, result.message
    finally:
        await session.close()


def test_a_combobox_that_ignores_the_first_click_still_opens() -> None:
    asyncio.run(_open_slow_combobox())


COVERED_COMBOBOX_HTML = """
<!doctype html>
<html>
  <head>
    <style>
      #cover { position: fixed; inset: 0; z-index: 10; }
    </style>
  </head>
  <body>
    <label for="country">Country</label>
    <input id="country" role="combobox" aria-expanded="false"
      aria-controls="menu" autocomplete="off">
    <div id="menu" role="listbox" style="display:none">
      <div role="option">Nigeria</div>
      <div role="option">Ghana</div>
    </div>
    <div id="cover"></div>
    <script>
      const input = document.getElementById('country');
      const menu = document.getElementById('menu');
      input.addEventListener('keydown', (event) => {
        if (event.key !== 'ArrowDown' && event.key !== ' ') return;
        event.preventDefault();
        menu.style.display = 'block';
        input.setAttribute('aria-expanded', 'true');
      });
    </script>
  </body>
</html>
"""


async def _open_a_covered_combobox() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(COVERED_COMBOBOX_HTML)
        tools = session.tools
        inspection = await tools.inspect_page()
        target = find(inspection, role="combobox")

        # A click never lands (an overlay takes it), but the keyboard opens
        # the menu the way a person would.
        options = await tools.combobox_options(target.id)
        assert options == ["Nigeria", "Ghana"]
    finally:
        await session.close()


def test_a_combobox_covered_by_an_overlay_opens_with_the_keyboard() -> None:
    asyncio.run(_open_a_covered_combobox())


SEARCHABLE_COMBOBOX_HTML = """
<!doctype html>
<html>
  <head><title>Application</title></head>
  <body>
    <label for="country">Country</label>
    <input id="country" role="combobox" aria-expanded="false"
      aria-controls="menu" autocomplete="off">
    <div id="menu" role="listbox" style="display:none"></div>
    <p>Selected: <span id="picked"></span></p>
    <script>
      const all = [
        'Afghanistan +93', 'Albania +355', 'Algeria +213',
        'Nigeria +234', 'Ghana +233',
      ];
      const input = document.getElementById('country');
      const menu = document.getElementById('menu');
      const picked = document.getElementById('picked');
      let open = false;
      const render = (filter) => {
        menu.innerHTML = '';
        const rows = all.filter((text) =>
          !filter || text.toLowerCase().includes(filter.toLowerCase())
        );
        // Without a query the widget only mounts a window of rows, like a
        // virtualised list; the rest appear once the answer is typed.
        const shown = filter ? rows : rows.slice(0, 3);
        for (const text of shown) {
          const row = document.createElement('div');
          row.setAttribute('role', 'option');
          row.textContent = text;
          row.addEventListener('mousedown', () => choose(text));
          menu.appendChild(row);
        }
        menu.style.display = open ? 'block' : 'none';
      };
      const openMenu = () => {
        open = true;
        input.setAttribute('aria-expanded', 'true');
        render(input.value);
      };
      const choose = (text) => {
        picked.textContent = text;
        input.value = text;
        open = false;
        input.setAttribute('aria-expanded', 'false');
        menu.style.display = 'none';
      };
      input.addEventListener('keydown', (event) => {
        if (event.key === 'ArrowDown' && !open) {
          event.preventDefault();
          openMenu();
        } else if (event.key === 'Escape') {
          open = false;
          input.setAttribute('aria-expanded', 'false');
          menu.style.display = 'none';
        } else if (event.key === 'Enter' && open) {
          event.preventDefault();
          const first = menu.querySelector('[role="option"]');
          if (first) choose(first.textContent);
        }
      });
      input.addEventListener('input', () => {
        if (!open) openMenu();
        else render(input.value);
      });
      render('');
    </script>
  </body>
</html>
"""


async def _pick_from_a_searchable_combobox() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(SEARCHABLE_COMBOBOX_HTML)
        tools = session.tools
        inspection = await tools.inspect_page()
        target = find(inspection, role="combobox")

        # The visible list is only a slice of the real choices, so the wanted
        # country is absent until the answer is typed to narrow the list.
        visible = await tools.combobox_options(target.id)
        assert "Nigeria +234" not in visible

        result = await tools.select_combobox(target.id, "Nigeria")
        assert result.ok, result.message
        assert await page.locator("#picked").inner_text() == "Nigeria +234"
    finally:
        await session.close()


def test_a_virtualised_combobox_is_narrowed_by_typing() -> None:
    asyncio.run(_pick_from_a_searchable_combobox())


SEGMENTED_CODE_HTML = """
<!doctype html>
<html>
  <head><title>Security code</title></head>
  <body>
    <form>
      <p>A verification code was sent to ada@example.com. Enter the 8-character
        code to confirm you're a human.</p>
      <label for="code-0">Security code</label>
      <div id="code-row">
        <input class="code-box" id="code-0" maxlength="1" autocomplete="one-time-code">
        <input class="code-box" maxlength="1">
        <input class="code-box" maxlength="1">
        <input class="code-box" maxlength="1">
        <input class="code-box" maxlength="1">
        <input class="code-box" maxlength="1">
        <input class="code-box" maxlength="1">
        <input class="code-box" maxlength="1">
      </div>
      <button id="submit" type="submit" disabled>Submit application</button>
      <script>
        // Like Greenhouse's boxes: the box shows its own value, the widget's
        // own copy of the code is joined from the boxes on input or paste,
        // and Submit stays disabled until that copy holds every character.
        const boxes = Array.from(document.querySelectorAll('.code-box'));
        const submit = document.getElementById('submit');
        window.__entered = '';
        const remember = () => {
          window.__entered = boxes.map((box) => box.value).join('');
          submit.disabled = window.__entered.length !== boxes.length;
        };
        boxes.forEach((box, index) => {
          box.addEventListener('input', () => {
            box.value = box.value.slice(-1);
            remember();
            if (index < boxes.length - 1) boxes[index + 1].focus();
          });
          box.addEventListener('paste', (event) => {
            event.preventDefault();
            const text = (event.clipboardData || window.clipboardData)
              .getData('text');
            boxes.slice(index).forEach((item, offset) => {
              item.value = text[offset] || '';
            });
            remember();
          });
        });
        document.querySelector('form').addEventListener('submit', (event) => {
          event.preventDefault();
          window.__posted = window.__entered;
        });
      </script>
    </form>
  </body>
</html>
"""

# A code group that only understands keystrokes: no paste handler at all.
SEGMENTED_CODE_TYPING_ONLY_HTML = """
<!doctype html>
<html>
  <head><title>Security code</title></head>
  <body>
    <form>
      <label for="code-0">Security code</label>
      <div id="code-row">
        <input class="code-box" id="code-0" maxlength="1">
        <input class="code-box" maxlength="1">
        <input class="code-box" maxlength="1">
        <input class="code-box" maxlength="1">
      </div>
      <button id="submit" type="submit">Submit application</button>
      <script>
        const boxes = Array.from(document.querySelectorAll('.code-box'));
        boxes.forEach((box, index) => {
          box.addEventListener('input', () => {
            box.value = box.value.slice(-1);
            if (index < boxes.length - 1) boxes[index + 1].focus();
          });
        });
      </script>
    </form>
  </body>
</html>
"""


async def _fill_segmented_code() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(SEGMENTED_CODE_HTML)
        tools = session.tools
        inspection = await tools.inspect_page()
        target = find(inspection, tag="input")

        # The whole code must land in the eight boxes, not just the first one.
        result = await tools.fill_field(target.id, "7K3M9Q2X")
        assert result.ok, result.message

        values = await page.eval_on_selector_all(
            ".code-box", "boxes => boxes.map((box) => box.value)"
        )
        assert values == list("7K3M9Q2X")
        # The box values are not enough: the widget's own copy is what the
        # form submits, so it must hold the whole code too.
        entered = await page.evaluate("window.__entered")
        assert entered == "7K3M9Q2X"
        disabled = await page.eval_on_selector(
            "#submit", "button => button.disabled"
        )
        assert disabled is False
    finally:
        await session.close()


def test_a_code_is_spread_across_segmented_boxes() -> None:
    asyncio.run(_fill_segmented_code())


async def _fill_segmented_code_without_paste() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(SEGMENTED_CODE_TYPING_ONLY_HTML)
        tools = session.tools
        inspection = await tools.inspect_page()
        target = find(inspection, tag="input")

        # Without a paste handler the code still has to be typed in.
        result = await tools.fill_field(target.id, "7K3M")
        assert result.ok, result.message
        values = await page.eval_on_selector_all(
            ".code-box", "boxes => boxes.map((box) => box.value)"
        )
        assert values == list("7K3M")
    finally:
        await session.close()


def test_a_code_box_group_without_paste_still_gets_typed() -> None:
    asyncio.run(_fill_segmented_code_without_paste())


PASSIVE_CAPTCHA_HTML = """
<!doctype html>
<html>
  <head><title>Apply</title></head>
  <body>
    <form>
      <div class="ashby-application-form-autofill-input-root">
        <p>Autofill from resume</p>
        <input id="autofill" type="file">
      </div>
      <label for="resume">Resume</label>
      <input id="resume" type="file">
      <!-- Lever ships this on every application page, 0px tall, and only
           shows a puzzle when it decides to challenge. -->
      <div id="h-captcha" class="h-captcha" style="height:0;overflow:hidden">
      </div>
      <button type="submit">Submit application</button>
    </form>
  </body>
</html>
"""


async def _read_passive_captcha_page() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(PASSIVE_CAPTCHA_HTML)
        tools = session.tools

        inspection = await tools.inspect_page()
        observation = build_observation(inspection)
        file_fields = [field for field in observation.fields if field.kind == "file"]
        # Only the real resume upload counts; the autofill helper redraws the
        # form when it parses a file, so it must stay out of the plan.
        assert [field.label for field in file_fields] == ["Resume"]
        assert observation.signals.captcha is False

        # A challenge the candidate can actually see is still reported.
        await page.evaluate(
            """() => {
              const el = document.createElement('div');
              el.className = 'h-captcha';
              el.style.cssText = 'width:300px;height:80px';
              document.body.appendChild(el);
            }"""
        )
        shown = build_observation(await tools.inspect_page())
        assert shown.signals.captcha is True
    finally:
        await session.close()


def test_a_hidden_captcha_widget_is_not_a_blocking_challenge() -> None:
    asyncio.run(_read_passive_captcha_page())


ASHBY_COMBOBOX_HTML = """
<!doctype html>
<html>
  <head><title>Application</title></head>
  <body>
    <form>
      <div class="ashby-application-form-field-entry"
        data-field-path="_systemfield_location">
        <label class="ashby-application-form-question-title _required_f7cvd_91"
          for="_systemfield_location">City, State/Region</label>
        <div class="inputContainer">
          <input placeholder="Start typing..." role="combobox"
            aria-expanded="false">
        </div>
      </div>
      <div class="ashby-application-form-field-entry"
        data-field-path="_systemfield_country">
        <label class="ashby-application-form-question-title _required_f7cvd_91"
          for="_systemfield_country">Country</label>
        <div class="inputContainer">
          <input placeholder="Start typing..." role="combobox"
            aria-expanded="false">
        </div>
      </div>
    </form>
  </body>
</html>
"""


async def _read_ashby_location_comboboxes() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(ASHBY_COMBOBOX_HTML)
        tools = session.tools
        inspection = await tools.inspect_page()
        comboboxes = [
            element
            for element in inspection.elements
            if element.role == "combobox"
        ]

        # Ashby points <label for> at an id the combobox never receives, and
        # marks required with a class instead of an attribute. Reading the
        # placeholder made both fields look like optional "Start typing..."
        # widgets, so they were skipped and the employer rejected the submit.
        assert [element.label for element in comboboxes] == [
            "City, State/Region",
            "Country",
        ]
        assert all(element.required for element in comboboxes)

        observation = build_observation(inspection)
        assert [
            (field.label, field.kind, field.required, field.key)
            for field in observation.fields
        ] == [
            ("City, State/Region", "combobox", True, "city state region:combobox"),
            ("Country", "combobox", True, "country:combobox"),
        ]
    finally:
        await session.close()


def test_ashby_comboboxes_keep_their_labels_and_required_flag() -> None:
    asyncio.run(_read_ashby_location_comboboxes())


ASHBY_YESNO_HTML = """
<!doctype html>
<html>
  <head><title>Application</title></head>
  <body>
    <form>
      <div class="ashby-application-form-field-entry"
        data-field-path="a202f90a-9790-4441-ab71-f6602943f320">
        <label class="ashby-application-form-question-title _required_f7cvd_91"
          for="a202f90a-9790-4441-ab71-f6602943f320">
          Are you in an European time zone?
        </label>
        <div role="group" class="ashby-application-form-input-yesno">
          <button type="button" aria-pressed="false" data-option="yes"
            onclick="for (const b of this.parentElement.querySelectorAll('button'))
              b.setAttribute('aria-pressed', b === this ? 'true' : 'false')">
            Yes
          </button>
          <button type="button" aria-pressed="false" data-option="no"
            onclick="for (const b of this.parentElement.querySelectorAll('button'))
              b.setAttribute('aria-pressed', b === this ? 'true' : 'false')">
            No
          </button>
          <input type="checkbox" style="display:none">
        </div>
      </div>
      <button type="submit">Submit Application</button>
    </form>
  </body>
</html>
"""


async def _read_ashby_yesno_group() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(ASHBY_YESNO_HTML)
        tools = session.tools
        observation = build_observation(await tools.inspect_page())

        # The two toggle buttons are one required Yes/No field, not two
        # ordinary buttons. Ashby marks the shared question label required and
        # records the choice on aria-pressed instead of a native radio input.
        fields = [
            field
            for field in observation.fields
            if field.label == "Are you in an European time zone?"
        ]
        assert len(fields) == 1
        question = fields[0]
        assert question.kind == "radio"
        assert question.action == "click"
        assert question.required is True
        assert [option.label for option in question.options] == ["Yes", "No"]
        assert [button.text for button in observation.buttons] == [
            "Submit Application"
        ]

        result = await tools.click_element(question.options[0].element_id)
        assert result.ok, result.message
        refreshed = build_observation(await tools.inspect_page())
        answered = next(
            field
            for field in refreshed.fields
            if field.label == "Are you in an European time zone?"
        )
        assert answered.value == "Yes"
        assert await page.locator('[data-option="yes"]').get_attribute(
            "aria-pressed"
        ) == "true"
    finally:
        await session.close()


def test_ashby_yesno_buttons_become_a_required_radio_field() -> None:
    asyncio.run(_read_ashby_yesno_group())


ASHBY_NATIVE_RADIO_HTML = """
<!doctype html>
<html>
  <head><title>Application</title></head>
  <body>
    <form>
      <fieldset class="ashby-application-form-field-entry">
        <label class="ashby-application-form-question-title _required_f7cvd_91"
          for="auth-question">
          Are you legally authorized to work in the UK?
        </label>
        <div>
          <input id="auth-0" type="radio" name="auth" value="yes" required>
          <label for="auth-0">Yes</label>
        </div>
        <div>
          <input id="auth-1" type="radio" name="auth" value="no" required>
          <label for="auth-1">No</label>
        </div>
      </fieldset>
      <button type="submit">Submit Application</button>
    </form>
  </body>
</html>
"""


async def _read_ashby_native_radio_group() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(ASHBY_NATIVE_RADIO_HTML)
        tools = session.tools
        observation = build_observation(await tools.inspect_page())

        # The inspector reports both the native radio inputs and their option
        # labels. Only the input group may become a field; counting the labels
        # as a second group made a filled answer look blank on the page.
        fields = [
            field
            for field in observation.fields
            if field.kind == "radio"
        ]
        assert len(fields) == 1
        question = fields[0]
        assert question.label == (
            "Are you legally authorized to work in the UK?"
        )
        assert question.action == "radio"
        assert [option.label for option in question.options] == ["Yes", "No"]

        result = await tools.set_checked(question.options[1].element_id, True)
        assert result.ok, result.message
        refreshed = build_observation(await tools.inspect_page())
        answered = next(
            field for field in refreshed.fields if field.kind == "radio"
        )
        assert answered.value == "No"
    finally:
        await session.close()


def test_native_radio_labels_do_not_create_a_duplicate_group() -> None:
    asyncio.run(_read_ashby_native_radio_group())


def test_a_hung_control_evaluate_is_bounded():
    # Locator.evaluate has no timeout of its own. A control inside a hung ad
    # frame used to stall a fill or a submit indefinitely.
    class Hung:
        async def evaluate(self, *args: object, **kwargs: object) -> object:
            await asyncio.sleep(10)

    result = asyncio.run(
        PageTools._locator_evaluate(Hung(), "el => 1", timeout_s=0.01)
    )

    assert result is None


CONSENT_HTML = """
<!doctype html>
<html>
  <body>
    <button id="target" type="button"
      onclick="document.getElementById('status').textContent='clicked'">
      Submit application
    </button>
    <p id="status"></p>
    <!-- OneTrust-style full-viewport filter that swallows pointer events. -->
    <div id="dark-filter"
      style="position:fixed;inset:0;z-index:5;background:rgba(0,0,0,.5)"></div>
    <div id="banner"
      style="position:fixed;left:16px;bottom:16px;z-index:10;background:#fff;padding:20px">
      <button id="accept" type="button"
        onclick="document.getElementById('dark-filter').remove();
                 document.getElementById('banner').remove()">Accept All</button>
    </div>
  </body>
</html>
"""


async def _dismiss_a_consent_overlay() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(CONSENT_HTML)
        tools = session.tools
        inspection = await tools.inspect_page()
        target = find(inspection, text="Submit application")

        assert await tools.dismiss_consent() is True
        assert await page.locator("#dark-filter").count() == 0

        # With the filter gone the click lands instead of timing out.
        result = await tools.click_element(target.id)
        assert result.ok, result.message
        assert await page.locator("#status").inner_text() == "clicked"
    finally:
        await session.close()


def test_a_consent_overlay_is_dismissed_before_a_click() -> None:
    asyncio.run(_dismiss_a_consent_overlay())


def test_an_apply_control_is_not_treated_as_submit() -> None:
    # Recruitee's Apply tab opens the form. The page also has hidden upload
    # fields, so the submit guard must not mistake the tab for a send button.
    apply_tab = ElementInfo(
        id="apply", tag="button", role="tab", text="Apply"
    )
    assert PageTools._looks_like_submit(apply_tab) is False

    apply_now = ElementInfo(id="apply-now", tag="a", text="Apply now")
    assert PageTools._looks_like_submit(apply_now) is False

    submit = ElementInfo(
        id="send", tag="button", text="Submit application"
    )
    assert PageTools._looks_like_submit(submit) is True

    both = ElementInfo(
        id="both", tag="button", text="Apply and submit"
    )
    assert PageTools._looks_like_submit(both) is True


COVERED_RADIO_HTML = """
<!doctype html>
<html>
  <body>
    <form>
      <fieldset>
        <legend>Describe your language skills / level for English?</legend>
        <div style="position:relative; width:240px; height:28px">
          <input id="eng-fluent" type="radio" name="eng" value="native" required>
          <label for="eng-fluent"
            style="position:absolute; inset:0; z-index:1; cursor:pointer">
            Native / Fluent
          </label>
        </div>
      </fieldset>
    </form>
  </body>
</html>
"""


async def _check_a_radio_covered_by_its_label() -> None:
    session = BrowserSession(headless=True, channel=CHANNEL)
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
        page = session.page
        await page.set_content(COVERED_RADIO_HTML)
        tools = session.tools
        tools.timeout_ms = 1_000
        inspection = await tools.inspect_page()
        target = find(inspection, name="eng")

        # Playwright refuses to click the input because the label covers it.
        # Clicking the label is what a person does, and it must select it.
        result = await tools.set_checked(target.id, True)

        assert result.ok, result.message
        assert await page.locator("#eng-fluent").is_checked()
    finally:
        await session.close()


def test_a_radio_covered_by_its_label_still_gets_checked() -> None:
    asyncio.run(_check_a_radio_covered_by_its_label())
