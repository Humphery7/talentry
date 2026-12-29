"""Generic Playwright actions for the auto-apply agent."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Locator, Page

from schemas.browser import (
    ActionResult,
    ElementInfo,
    FrameInfo,
    OptionInfo,
    PageInspection,
    PageSignals,
)

from .errors import OptionNotFound, SubmitBlocked, ToolError
from .safety import APPLY_RE, BOT_RE, CONFIRM_RE, NEXT_RE, SUBMIT_RE

logger = logging.getLogger(__name__)

MAX_ELEMENTS_PER_FRAME = 200
MAX_ELEMENTS = 400
MAX_OPTIONS = 100
MAX_TEXT = 8_000
MAX_FRAME_TEXT = 4_000

INSPECT_JS = r"""
(arg) => {
  const maxElements = arg.maxElements;
  const maxText = arg.maxText;
  const frameIndex = arg.frameIndex;
  const token = arg.token;
  const prefix = `talentry-${token}-f${frameIndex}-`;
  const idPattern = new RegExp(`^talentry-${token}-f${frameIndex}-\\d+$`);
  const confirmationRe = /thank you for (applying|your application|your interest)|application (has been |was )?(submitted|received|sent)|we(’|')?ve received your application|successfully submitted|your application is (in|complete)/i;
  const botRe = /verify you are (a )?human|unusual traffic|checking your browser|access denied|just a moment/i;
  const interactiveSelector = [
    'a[href]',
    'button',
    'input',
    'label',
    'textarea',
    'select',
    'summary',
    '[contenteditable]:not([contenteditable="false"])',
    '[role="button"]',
    '[role="link"]',
    '[role="checkbox"]',
    '[role="radio"]',
    '[role="switch"]',
    '[role="combobox"]',
    '[role="textbox"]',
    '[role="searchbox"]',
    '[role="spinbutton"]',
    '[role="slider"]',
    '[role="tab"]',
    '[role="menuitem"]',
    '[role="menuitemcheckbox"]',
    '[role="menuitemradio"]',
    '[role="option"]',
    '[role="treeitem"]',
  ].join(',');
  const clean = (value) => (value || '').replace(/\s+/g, ' ').trim();
  const pageText = (value) => (value || '')
    .replace(/[ \t]+/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
  const textOf = (el) => clean(el.innerText || el.textContent || '');
  const isVisible = (el) => {
    if (el.getAttribute('aria-hidden') === 'true') return false;
    if (el.closest('[inert]')) return false;
    if (typeof el.checkVisibility === 'function') {
      return el.checkVisibility({ checkVisibilityCSS: true });
    }
    const style = window.getComputedStyle(el);
    if (
      style.display === 'none' ||
      style.visibility === 'hidden' ||
      style.visibility === 'collapse'
    ) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const fieldWrapOf = (el) => {
    // Ashby and similar boards wrap a custom combobox in a field entry with a
    // <label for="…"> whose target input never gets that id. The field entry
    // is still the right boundary for reading its label and required marker.
    const wrap = el.closest(
      'fieldset, [data-field-path], [class*="field-entry" i], ' +
      '[class*="form-field" i], [class*="form-group" i]'
    );
    if (wrap) return wrap;
    let node = el.parentElement;
    for (let depth = 0; node && node !== document.body && depth < 4; depth += 1) {
      const labels = Array.from(node.querySelectorAll('label')).filter(
        (label) => !label.contains(el) && textOf(label)
      );
      if (labels.length === 1) return node;
      if (labels.length > 1) return null;
      node = node.parentElement;
    }
    return null;
  };
  const wrapLabelOf = (el) => {
    const wrap = fieldWrapOf(el);
    if (!wrap) return null;
    return Array.from(wrap.querySelectorAll('label')).find(
      (node) => !node.contains(el) && textOf(node)
    ) || null;
  };
  const labelOf = (el) => {
    const labels = el.labels
      ? Array.from(el.labels).map(textOf).filter(Boolean)
      : [];
    if (labels.length) return labels.join(' ');
    const ariaLabel = el.getAttribute('aria-label');
    if (ariaLabel) return clean(ariaLabel);
    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const root = el.getRootNode();
      const parts = labelledBy
        .split(/\s+/)
        .map((id) => (
          root.getElementById ? root.getElementById(id) : document.getElementById(id)
        ))
        .filter(Boolean)
        .map(textOf);
      if (parts.length) return parts.join(' ');
    }
    const parentLabel = el.closest('label');
    if (parentLabel) return textOf(parentLabel);
    const fieldset = el.closest('fieldset');
    if (fieldset) {
      const legend = fieldset.querySelector('legend');
      if (legend) return textOf(legend);
    }
    const wrapLabel = wrapLabelOf(el);
    if (wrapLabel) return textOf(wrapLabel);
    return '';
  };
  const questionIn = (container, el) => {
    for (const sel of [
      '.application-label',
      'legend',
      'h1',
      'h2',
      'h3',
      'h4',
      '[class*="question-label" i]',
      '[class*="question-title" i]',
    ]) {
      const node = container.querySelector(sel);
      if (!node || node.contains(el)) continue;
      const value = textOf(node);
      if (value) return value;
    }
    return '';
  };
  const questionOf = (el) => {
    // Lever wraps each radio in an option <li> that has no question text, so
    // stop climbing only once a container actually holds the question. The
    // bare `li` in this selector starts the walk at the option itself.
    let container = el.closest(
      'li, fieldset, [class*="application-question" i], [class*="question" i]'
    );
    while (container) {
      const value = questionIn(container, el);
      if (value) return value;
      container = container.parentElement
        ? container.parentElement.closest(
            'li, fieldset, [class*="application-question" i], [class*="question" i]'
          )
        : null;
    }
    return '';
  };
  const sectionOf = (el) => {
    const fieldset = el.closest('fieldset');
    if (fieldset) {
      const legend = fieldset.querySelector('legend');
      if (legend) return textOf(legend);
    }
    let node = el;
    while (node && node !== document.body) {
      let previous = node.previousElementSibling;
      while (previous) {
        if (/^H[1-4]$/.test(previous.tagName)) return textOf(previous);
        previous = previous.previousElementSibling;
      }
      node = node.parentElement;
    }
    return '';
  };
  const seen = new Set();
  const elements = [];
  let truncated = false;
  let counter = window.__talentryIdCounter || 0;
  const collect = (root) => {
    const nodes = root.querySelectorAll('*');
    for (const el of nodes) {
      if (elements.length >= maxElements) {
        truncated = true;
        return;
      }
      if (el.shadowRoot) collect(el.shadowRoot);
      if (!el.matches(interactiveSelector)) continue;
      if (seen.has(el)) continue;
      seen.add(el);
      const tag = el.tagName.toLowerCase();
      const type = (tag === 'input' || tag === 'button')
        ? (el.type || '').toLowerCase()
        : (el.getAttribute('type') || '').toLowerCase();
      if (tag === 'input' && type === 'hidden') continue;
      // Ashby renders yes/no questions as two aria-pressed buttons inside a
      // role="group". Treat those as one radio group, otherwise the buttons
      // are mistaken for navigation buttons and the question disappears.
      const pressedGroup = (
        (tag === 'button' || el.getAttribute('role') === 'button') &&
        el.hasAttribute('aria-pressed') &&
        el.closest('[role="group"], [role="radiogroup"]')
      );
      const role = pressedGroup
        ? 'radio'
        : (el.getAttribute('role') || null);
      const effectiveType = pressedGroup ? 'radio' : type;
      let labelControl = null;
      if (tag === 'label') {
        const role = (el.getAttribute('role') || '').toLowerCase();
        const plainLabel = !role ||
          role === 'label' ||
          role === 'presentation' ||
          role === 'none';
        if (plainLabel) {
          labelControl = el.control || el.querySelector(
            'input[type="checkbox"], input[type="radio"]'
          );
          const controlType = (
            labelControl && labelControl.type || ''
          ).toLowerCase();
          if (controlType !== 'checkbox' && controlType !== 'radio') continue;
        }
      }
      const fileInput = tag === 'input' && type === 'file';
      if (!isVisible(el) && !fileInput) continue;
      // Ashby's "Autofill from resume" box is an uploader that parses the CV
      // and redraws the whole form. It is not an application field, and using
      // it made every element id below it go stale mid-run.
      if (fileInput && el.closest(
        '[class*="autofill" i], [id*="autofill" i], [data-autofill]'
      )) continue;
      let id = el.getAttribute('data-talentry-id');
      if (!id || !idPattern.test(id)) {
        id = `${prefix}${++counter}`;
        el.setAttribute('data-talentry-id', id);
      }
      const text = (
        tag === 'button' ||
        tag === 'a' ||
        tag === 'summary' ||
        el.getAttribute('role')
      ) ? textOf(el) : '';
      const label = labelOf(el) || text;
      const wrapLabel = wrapLabelOf(el);
      const markedRequired = Boolean(
        wrapLabel && (
          /(^|[^a-z])required([^a-z]|$)/i.test(
            typeof wrapLabel.className === 'string' ? wrapLabel.className : ''
          ) ||
          /[*✱]\s*$/.test(textOf(wrapLabel))
        )
      );
      let value = null;
      let hasValue = false;
      if (tag === 'select') {
        value = el.multiple
          ? Array.from(el.selectedOptions).map((option) => option.value).join(', ')
          : el.value;
        hasValue = el.multiple
          ? el.selectedOptions.length > 0
          : el.value !== '';
      } else if (fileInput) {
        hasValue = el.files.length > 0;
      } else if (tag === 'input' && (type === 'checkbox' || type === 'radio')) {
        hasValue = el.checked;
      } else if (tag === 'input' && type === 'password') {
        hasValue = el.value !== '';
      } else if (tag === 'input' || tag === 'textarea') {
        value = el.value;
        hasValue = el.value !== '';
      } else if (el.isContentEditable) {
        value = textOf(el);
        hasValue = value !== '';
      }
      let options = null;
      let optionsTruncated = false;
      if (tag === 'select') {
        const all = Array.from(el.options);
        options = all.slice(0, arg.maxOptions).map((option) => ({
          value: option.value,
          label: clean(option.label || option.textContent),
          disabled: option.disabled,
        }));
        optionsTruncated = all.length > arg.maxOptions;
      }
      const ariaChecked = el.getAttribute('aria-checked');
      const ariaPressed = el.getAttribute('aria-pressed');
      elements.push({
        id,
        tag,
        type: (labelControl ? labelControl.type : effectiveType) || null,
        role,
        label: label || null,
        question: questionOf(el) || null,
        name: el.getAttribute('name') || null,
        placeholder: el.getAttribute('placeholder') || null,
        text: text || null,
        value: value === '' ? null : value,
        href: tag === 'a' ? (el.href || null) : null,
        autocomplete: el.getAttribute('autocomplete') || null,
        accept: fileInput ? (el.getAttribute('accept') || null) : null,
        required: Boolean(el.required) ||
          el.getAttribute('aria-required') === 'true' ||
          Boolean(labelControl && labelControl.required) ||
          markedRequired,
        disabled: Boolean(el.disabled) ||
          el.getAttribute('aria-disabled') === 'true' ||
          Boolean(el.closest('fieldset[disabled]')) ||
          Boolean(labelControl && labelControl.disabled),
        read_only: Boolean(el.readOnly) ||
          el.getAttribute('aria-readonly') === 'true',
        checked: (tag === 'input' && (type === 'checkbox' || type === 'radio'))
          ? el.checked
          : (labelControl
              ? Boolean(labelControl.checked)
              : (ariaChecked === 'true'
                  ? true
                  : (ariaChecked === 'false'
                      ? false
                      : (ariaPressed === 'true'
                          ? true
                          : (ariaPressed === 'false' ? false : null))))),
        multiple: (tag === 'select' || fileInput)
          ? Boolean(el.multiple)
          : null,
        visible: isVisible(el),
        editable: Boolean(el.isContentEditable),
        has_value: hasValue,
        options,
        options_truncated: optionsTruncated,
        section: sectionOf(labelControl || el) || null,
        maxlength: el.maxLength > 0 ? el.maxLength : null,
      });
    }
  };
  collect(document);
  window.__talentryIdCounter = counter;
  const bodyText = document.body ? document.body.innerText : '';
  const text = pageText(bodyText);

  const errors = [];
  for (const el of document.querySelectorAll(
    '[role="alert"], .error, .errors, [class*="error"], [class*="Error"], [aria-invalid="true"]'
  )) {
    if (!isVisible(el)) continue;
    const message = textOf(el);
    if (message && message.length < 200 && !errors.includes(message)) {
      errors.push(message);
    }
  }

  // Job boards such as Lever ship a passive hCaptcha container that is
  // always in the DOM but rendered 0px tall, and only shows a puzzle when it
  // decides to challenge. Counting its presence reported a CAPTCHA on pages
  // where the candidate could see nothing, so only count a challenge that is
  // actually on screen.
  const challengeShown = (el) => {
    const box = el.getBoundingClientRect();
    if (box.width < 20 || box.height < 20) return false;
    const style = getComputedStyle(el);
    return style.display !== 'none' &&
      style.visibility !== 'hidden' &&
      Number(style.opacity || '1') > 0.05;
  };
  const captcha = [...document.querySelectorAll(
    '.g-recaptcha:not([data-size="invisible"]), .h-captcha, .cf-turnstile, ' +
    'iframe[src*="hcaptcha"], iframe[src*="turnstile"], ' +
    'iframe[title*="recaptcha challenge"]'
  )].some(challengeShown);
  const signals = {
    captcha,
    login: Boolean(document.querySelector('input[type="password"]')),
    text_fields: elements.filter((el) => (
      ['text', 'textarea', 'combobox', 'email', 'tel', 'url', 'password'].includes(el.type) ||
      ['textbox', 'searchbox', 'combobox'].includes(el.role)
    )).length,
    has_file: elements.some((el) => el.tag === 'input' && el.type === 'file'),
    confirmation: confirmationRe.test(bodyText),
    bot_block: botRe.test(document.title + ' ' + bodyText.slice(0, 400)),
  };

  return {
    text: text.slice(0, maxText),
    text_truncated: text.length > maxText,
    ready_state: document.readyState,
    elements,
    errors: errors.slice(0, 10),
    signals,
    truncated,
  };
}
"""

SELECT_OPTIONS_JS = """
(el) => Array.from(el.options).map((option) => ({
  value: option.value,
  label: (option.label || option.textContent || '').trim(),
  disabled: option.disabled,
}))
"""


def _normalized(text: str) -> str:
    """Lowercase words only, so "Lagos, Nigeria" matches "Lagos Nigeria"."""
    return re.sub(
        r"\s+", " ", re.sub(r"[^\w\s]", " ", (text or "").lower())
    ).strip()


def _search_query(option: str) -> str:
    """The shortest text that still narrows a filtered dropdown.

    React Select filters on substrings, so a full answer often finds nothing:
    "Lagos Nigeria" is not a substring of "Lagos, Nigeria". The first word
    fetches the candidates; the final pick is matched on the whole text.
    """
    words = [word for word in _normalized(option).split() if len(word) > 1]
    return words[0] if words else ""


_AFFIRMATIVE = {
    "yes",
    "y",
    "true",
    "agree",
    "i agree",
    "consent",
    "i consent",
    "acknowledge",
    "i acknowledge",
    "accept",
    "i accept",
}


def _looks_like_consent(text: str) -> bool:
    words = _normalized(text)
    return any(
        word in words
        for word in ("acknowledge", "consent", "agree", "accept", "privacy", "terms")
    )


def _match_choice(choices: list[str], answer: str) -> str | None:
    """The option that means `answer`, tolerating punctuation and prefixes."""
    target = _normalized(answer)
    if not target:
        return None
    normalised = [(_normalized(choice), choice) for choice in choices]
    for text, choice in normalised:
        if text == target:
            return choice
    for text, choice in normalised:
        if text.startswith(target) or target.startswith(text):
            return choice
    tokens = target.split()
    for text, choice in normalised:
        words = text.split()
        if all(token in words for token in tokens):
            return choice
    # A consent question often has one option that is the acknowledgement
    # itself, while the candidate answered "Yes".
    if (
        len(choices) == 1
        and target in _AFFIRMATIVE
        and _looks_like_consent(choices[0])
    ):
        return choices[0]
    return None


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text or None


def _element_from_dict(data: dict[str, Any], frame_index: int) -> ElementInfo:
    options = [
        OptionInfo(
            value=str(option.get("value") or ""),
            label=str(option.get("label") or ""),
            disabled=bool(option.get("disabled")),
        )
        for option in (data.get("options") or [])
    ]
    checked = data.get("checked")
    multiple = data.get("multiple")
    return ElementInfo(
        id=str(data["id"]),
        tag=str(data.get("tag") or ""),
        type=_optional_str(data.get("type")),
        role=_optional_str(data.get("role")),
        label=_optional_str(data.get("label")),
        question=_optional_str(data.get("question")),
        name=_optional_str(data.get("name")),
        placeholder=_optional_str(data.get("placeholder")),
        text=_optional_str(data.get("text")),
        value=_optional_str(data.get("value")),
        href=_optional_str(data.get("href")),
        autocomplete=_optional_str(data.get("autocomplete")),
        accept=_optional_str(data.get("accept")),
        required=bool(data.get("required")),
        disabled=bool(data.get("disabled")),
        read_only=bool(data.get("read_only")),
        checked=None if checked is None else bool(checked),
        multiple=None if multiple is None else bool(multiple),
        visible=bool(data.get("visible", True)),
        editable=bool(data.get("editable")),
        has_value=bool(data.get("has_value")),
        options=options or None,
        options_truncated=bool(data.get("options_truncated")),
        section=_optional_str(data.get("section")),
        maxlength=(
            int(data["maxlength"])
            if isinstance(data.get("maxlength"), (int, float))
            else None
        ),
        frame_index=frame_index,
    )


def _code_is_complete(state: dict[str, Any] | None, value: str) -> bool:
    """True when the code box group holds the whole code and can submit it."""
    if not state:
        return False
    boxes = state.get("boxes") or []
    if "".join(str(box) for box in boxes) != value:
        return False
    # A group that keeps its submit button disabled has not taken the code.
    return state.get("submit_disabled") is not True


# React and other client-side frameworks render a server-side form first and
# then replace it once their JavaScript hydrates. Stamping ids on those
# short-lived nodes makes every immediate action fail with "no longer on the
# page". Wait for the DOM to stop changing before inspecting, capped so a page
# with a constant animation cannot stall the run.
DOM_QUIET_JS = r"""
() => new Promise((resolve) => {
  const quietMs = 300;
  const limitMs = 1500;
  let timer = null;
  let done = false;
  const finish = () => {
    if (done) return;
    done = true;
    observer.disconnect();
    clearTimeout(limit);
    clearTimeout(timer);
    resolve(true);
  };
  const reset = () => {
    if (done) return;
    clearTimeout(timer);
    timer = setTimeout(finish, quietMs);
  };
  const observer = new MutationObserver(reset);
  const limit = setTimeout(finish, limitMs);
  observer.observe(document.documentElement, {
    childList: true,
    subtree: true,
  });
  reset();
})
"""


def _element_identity(info: ElementInfo) -> tuple[object, ...]:
    """What makes two inspections describe the same control.

    Client-side re-renders replace the node (and with it our data attribute)
    but keep the control's name, label and type. Matching on those lets a
    stale id be moved to the new node instead of failing the fill.
    """
    def clean(value: str | None) -> str:
        return re.sub(r"\s+", " ", (value or "")).strip().lower()

    return (
        info.frame_index,
        info.tag,
        clean(info.type),
        clean(info.name),
        clean(info.autocomplete),
        clean(info.label),
        clean(info.placeholder),
    )


class PageTools:
    """Actions an agent can take on one Playwright page."""

    def __init__(self, page: Page, *, timeout_ms: int = 30_000) -> None:
        self.page = page
        self.timeout_ms = timeout_ms
        self._id_token = uuid4().hex[:8]
        self._element_frames: dict[str, int] = {}
        self._elements: dict[str, ElementInfo] = {}
        self._last_inspection: PageInspection | None = None
        self._allow_submit = False

    @staticmethod
    async def _evaluate(
        frame: Any,
        script: str,
        arg: Any = None,
        *,
        timeout_s: float = 4.0,
    ) -> Any:
        """Run script in a frame, giving up if the frame stops answering.

        Playwright's evaluate has no timeout: a frame stuck in a long script
        (or a hung ad renderer) would hang the whole inspection forever, which
        is what makes an application sit in "preparing".
        """
        try:
            if arg is None:
                return await asyncio.wait_for(
                    frame.evaluate(script), timeout=timeout_s
                )
            return await asyncio.wait_for(
                frame.evaluate(script, arg), timeout=timeout_s
            )
        except asyncio.TimeoutError:
            logger.warning(
                "Frame %s did not respond within %.1fs; skipping it.",
                getattr(frame, "url", "?"),
                timeout_s,
            )
            return None

    @staticmethod
    async def _locator_evaluate(
        locator: Any,
        script: str,
        arg: Any = None,
        *,
        timeout_s: float = 3.0,
    ) -> Any:
        """Evaluate on one control with a bound.

        A locator evaluate also has no timeout of its own. A control inside a
        hung frame would otherwise stall the run even though the surrounding
        page is fine.
        """
        try:
            if arg is None:
                return await asyncio.wait_for(
                    locator.evaluate(script), timeout=timeout_s
                )
            return await asyncio.wait_for(
                locator.evaluate(script, arg), timeout=timeout_s
            )
        except asyncio.TimeoutError:
            logger.warning(
                "A page control did not respond within %.1fs; skipping it.",
                timeout_s,
            )
            return None

    async def inspect_page(
        self,
        *,
        settle: bool = True,
        settle_frame: int | None = None,
    ) -> PageInspection:
        """Return the visible interactive elements and text on the page.

        ``settle_frame`` limits the hydration wait to one frame. Recovering a
        single stale control does not need to wait on every ad and analytics
        iframe on the page.
        """
        if self.page.is_closed():
            raise ToolError("The page is closed.")
        inspect_timeout = (
            min(self.timeout_ms, 5_000) if self.timeout_ms > 0 else 5_000
        )
        try:
            await self.page.wait_for_load_state(
                "domcontentloaded",
                timeout=inspect_timeout,
            )
        except PlaywrightError:
            pass

        self._element_frames.clear()
        self._elements.clear()
        frames: list[FrameInfo] = []
        elements: list[ElementInfo] = []
        text = ""
        ready_state = "unknown"
        text_truncated = False
        elements_truncated = False
        errors: list[str] = []
        signals = PageSignals()

        for index, frame in enumerate(self.page.frames):
            try:
                # The application form often lives in an iframe (Greenhouse
                # embedded on the employer's site), and that frame hydrates
                # later than the page around it. Wait for each frame's DOM to
                # settle before stamping ids on its nodes.
                if settle and (settle_frame is None or settle_frame == index):
                    await self._evaluate(
                        frame, DOM_QUIET_JS, timeout_s=3.0
                    )
            except PlaywrightError:
                pass
            try:
                data = await self._evaluate(
                    frame,
                    INSPECT_JS,
                    {
                        "token": self._id_token,
                        "frameIndex": index,
                        "maxElements": MAX_ELEMENTS_PER_FRAME,
                        "maxOptions": MAX_OPTIONS,
                        "maxText": MAX_TEXT if index == 0 else MAX_FRAME_TEXT,
                    },
                    timeout_s=5.0,
                )
            except PlaywrightError as exc:
                logger.debug("Skipping frame %d: %s", index, exc)
                continue
            if not isinstance(data, dict):
                continue

            frame_text = str(data.get("text") or "")
            frame_elements = [
                _element_from_dict(item, index)
                for item in (data.get("elements") or [])
                if isinstance(item, dict)
            ]
            if index == 0:
                text = frame_text
                ready_state = str(data.get("ready_state") or "unknown")
                text_truncated = bool(data.get("text_truncated"))
                errors = [
                    str(item)
                    for item in (data.get("errors") or [])
                    if isinstance(item, str)
                ][:10]
                signals = PageSignals.model_validate(
                    data.get("signals") or {}
                )
            if index > 0 and not frame_text and not frame_elements:
                continue

            frames.append(
                FrameInfo(
                    index=index,
                    name=frame.name or None,
                    url=frame.url,
                    is_main=index == 0,
                    text=frame_text,
                    text_truncated=bool(data.get("text_truncated")),
                )
            )
            elements.extend(frame_elements)
            elements_truncated = elements_truncated or bool(data.get("truncated"))

        if len(elements) > MAX_ELEMENTS:
            elements = elements[:MAX_ELEMENTS]
            elements_truncated = True

        for element in elements:
            self._element_frames[element.id] = element.frame_index
            self._elements[element.id] = element

        try:
            title = await self.page.title()
        except PlaywrightError:
            title = ""

        logger.debug(
            "Inspected %s: %d elements across %d frames",
            self.page.url,
            len(elements),
            len(frames),
        )
        inspection = PageInspection(
            url=self.page.url,
            title=title,
            text=text,
            ready_state=ready_state,
            elements=elements,
            frames=frames,
            errors=errors,
            signals=signals,
            elements_truncated=elements_truncated,
            text_truncated=text_truncated,
        )
        self._last_inspection = inspection
        return inspection

    async def navigate(self, url: str) -> ActionResult:
        """Open an http(s) URL in the page."""
        try:
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"}:
                raise ToolError("Only http and https URLs can be opened.")
            await self.page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=self.timeout_ms,
            )
            self._clear_element_map()
            return await self._success(f"Opened {self.page.url}.")
        except (ToolError, PlaywrightError) as exc:
            return self._failure(None, exc)

    # Labels used by the common consent managers (OneTrust, Cookiebot, ...).
    CONSENT_LABELS = (
        "Accept All",
        "Accept all",
        "Accept all cookies",
        "Accept cookies",
        "Allow all",
        "Agree",
        "I agree",
        "Got it",
        "Decline Optional Cookies",
        "Reject all",
        "Decline all",
    )

    async def dismiss_consent(self) -> bool:
        """Close a cookie banner that would swallow clicks.

        OneTrust (used by Esri) puts a full-viewport dark filter over the
        page. Filling still works because fill() does not need pointer events,
        but click() waits for the element to receive events and times out, so
        the submit click never lands. The banner's own overlay covers the
        button, so dispatch the consent click directly instead of trying to
        click through it.
        """
        for frame in self.page.frames:
            for label in self.CONSENT_LABELS:
                try:
                    buttons = frame.get_by_role(
                        "button", name=label, exact=False
                    )
                    count = await buttons.count()
                except PlaywrightError:
                    continue
                for index in range(min(count, 2)):
                    button = buttons.nth(index)
                    try:
                        if not await button.is_visible():
                            continue
                        await self._locator_evaluate(
                            button, "el => el.click()", timeout_s=2.0
                        )
                        await asyncio.sleep(0.3)
                        return True
                    except PlaywrightError:
                        continue
        return False

    async def fill_field(self, element_id: str, value: str) -> ActionResult:
        """Replace the value of an input, textarea, or contenteditable field."""
        try:
            locator, info = await self._require_element(element_id)
            tag = str(await self._locator_evaluate(locator, "el => el.tagName.toLowerCase()"))
            field_type = str(
                await self._locator_evaluate(
                    locator, "el => (el.type || '').toLowerCase()"
                )
            )
            label = self._label(info, element_id)
            if tag == "select":
                raise ToolError(f"'{label}' is a dropdown. Use select_option.")
            if tag == "input" and field_type in {"checkbox", "radio"}:
                raise ToolError(f"'{label}' is a checkbox or radio. Use set_checked.")
            if tag == "input" and field_type == "file":
                raise ToolError(f"'{label}' is a file input. Use upload_file.")
            if info is not None and info.tag == "label":
                raise ToolError(f"'{label}' is a clickable label. Use click_element.")
            if info is not None and info.role in {"checkbox", "radio", "switch"}:
                raise ToolError(
                    f"'{label}' is a custom control. Use click_element."
                )
            self._require_visible(info, label)
            self._require_enabled(info, label)
            if info and info.read_only:
                raise ToolError(f"'{label}' is read-only.")
            is_contenteditable = await self._locator_evaluate(
                locator, "el => Boolean(el.isContentEditable)"
            )
            if tag not in {"input", "textarea"} and not is_contenteditable:
                if info is not None and info.role == "combobox":
                    raise ToolError(
                        f"'{label}' is a custom dropdown. "
                        "Click it, then inspect the options."
                    )
                raise ToolError(f"'{label}' is not editable.")
            if tag == "input" and len(value) > 1:
                if await self._fill_segmented_code(element_id, value):
                    return await self._success(
                        f"Filled '{label}'.", element_id
                    )
            await locator.fill(value, timeout=self.timeout_ms)
            return await self._success(f"Filled '{label}'.", element_id)
        except (ToolError, PlaywrightError) as exc:
            return self._failure(element_id, exc)

    async def click_element(
        self, element_id: str, *, no_wait_after: bool = False
    ) -> ActionResult:
        """Click a visible, enabled element."""
        try:
            locator, info = await self._require_element(element_id)
            label = self._label(info, element_id)
            if info is not None and info.tag == "select":
                raise ToolError(
                    f"'{label}' is a native dropdown. Use select_option."
                )
            if info is not None and info.tag == "input" and info.type == "file":
                raise ToolError(f"'{label}' is a file input. Use upload_file.")
            self._require_visible(info, label)
            self._require_enabled(info, label)
            if not self._allow_submit and self._looks_like_submit(info):
                inspection = self._last_inspection or await self.inspect_page()
                if (
                    inspection.signals.text_fields >= 2
                    or inspection.signals.has_file
                ):
                    raise SubmitBlocked(
                        f"Refused to click '{label}': it would submit the "
                        "application. Submission only happens after approval."
                    )
            before = self.page.url
            try:
                await locator.click(
                    timeout=self.timeout_ms, no_wait_after=no_wait_after
                )
            except PlaywrightError as exc:
                # A consent overlay can cover the element. Clear it and try
                # once more instead of reporting a click that never landed.
                text = str(exc).lower()
                if (
                    "intercept" in text
                    or "pointer" in text
                    or "not stable" in text
                ) and await self.dismiss_consent():
                    await locator.click(
                        timeout=self.timeout_ms,
                        no_wait_after=no_wait_after,
                    )
                else:
                    raise
            self._clear_if_navigated(before)
            return await self._success(f"Clicked '{label}'.", element_id)
        except (ToolError, PlaywrightError) as exc:
            return self._failure(element_id, exc)

    async def select_option(self, element_id: str, option: str) -> ActionResult:
        """Select an option in a native dropdown by label or value."""
        try:
            locator, info = await self._require_element(element_id)
            tag = str(await self._locator_evaluate(locator, "el => el.tagName.toLowerCase()"))
            label = self._label(info, element_id)
            if tag != "select":
                raise ToolError(
                    f"'{label}' is not a native dropdown. "
                    "Click it, then inspect the options."
                )
            self._require_visible(info, label)
            self._require_enabled(info, label)

            try:
                await locator.select_option(label=option, timeout=self.timeout_ms)
            except PlaywrightError:
                try:
                    await locator.select_option(value=option, timeout=self.timeout_ms)
                except PlaywrightError:
                    options = await self._locator_evaluate(locator, SELECT_OPTIONS_JS) or []
                    normalized = option.strip().casefold()
                    match = next(
                        (
                            item
                            for item in options
                            if str(item.get("label") or "").strip().casefold()
                            == normalized
                        ),
                        None,
                    )
                    if match is None:
                        match = next(
                            (
                                item
                                for item in options
                                if str(item.get("value") or "").strip().casefold()
                                == normalized
                            ),
                            None,
                        )
                    if match is None:
                        available = [
                            str(item.get("label") or item.get("value") or "")
                            for item in options
                            if not item.get("disabled")
                        ][:20]
                        detail = ", ".join(available) or "none"
                        raise ToolError(
                            f"Option '{option}' not found in '{label}'. "
                            f"Available options: {detail}."
                        )
                    await locator.select_option(
                        value=str(match.get("value") or ""),
                        timeout=self.timeout_ms,
                    )
            return await self._success(f"Selected '{option}' in '{label}'.", element_id)
        except (ToolError, PlaywrightError) as exc:
            return self._failure(element_id, exc)

    async def set_checked(self, element_id: str, checked: bool) -> ActionResult:
        """Check or uncheck a checkbox, or select a radio button."""
        try:
            locator, info = await self._require_element(element_id)
            tag = str(await self._locator_evaluate(locator, "el => el.tagName.toLowerCase()"))
            field_type = str(
                await self._locator_evaluate(
                    locator, "el => (el.type || '').toLowerCase()"
                )
            )
            label = self._label(info, element_id)
            if tag != "input" or field_type not in {"checkbox", "radio"}:
                raise ToolError(
                    f"'{label}' is not a native checkbox or radio button. "
                    "Use click_element for custom controls."
                )
            self._require_visible(info, label)
            self._require_enabled(info, label)
            # Styled radios and checkboxes often draw their own label over the
            # native input. Playwright's check() then times out with "label
            # intercepts pointer events" even though a person clicks the label
            # every time. Try the native action briefly, then click what is
            # actually visible and verify the state.
            check_timeout = (
                min(self.timeout_ms, 4_000) if self.timeout_ms > 0 else 4_000
            )
            if checked:
                try:
                    await locator.check(timeout=check_timeout)
                except PlaywrightError as exc:
                    if not await self._click_covering_label(locator, checked):
                        raise exc
            elif field_type == "radio":
                raise ToolError("Radio buttons cannot be unchecked directly.")
            else:
                try:
                    await locator.uncheck(timeout=check_timeout)
                except PlaywrightError as exc:
                    if not await self._click_covering_label(locator, checked):
                        raise exc
            verb = "Checked" if checked else "Unchecked"
            return await self._success(f"{verb} '{label}'.", element_id)
        except (ToolError, PlaywrightError) as exc:
            return self._failure(element_id, exc)

    @classmethod
    async def _click_covering_label(cls, locator: Any, checked: bool) -> bool:
        """Click the label a styled input is drawn behind, then verify it.

        A label click is what a person actually does, and it fires the same
        change event the page listens for. Some custom controls only react to
        a real pointer, so a forced click is the last resort.
        """
        clicked = await cls._locator_evaluate(
            locator,
            """el => {
              const label = el.labels && el.labels[0];
              (label || el).click();
              return true;
            }""",
        )
        if not clicked:
            return False
        await asyncio.sleep(0.15)
        state = await cls._locator_evaluate(
            locator, "el => Boolean(el.checked)"
        )
        if bool(state) == checked:
            return True
        try:
            if checked:
                await locator.check(force=True, timeout=4_000)
            else:
                await locator.uncheck(force=True, timeout=4_000)
        except PlaywrightError:
            return False
        state = await cls._locator_evaluate(
            locator, "el => Boolean(el.checked)"
        )
        return bool(state) == checked

    async def upload_file(
        self,
        element_id: str,
        files: str | Path | Sequence[str | Path],
    ) -> ActionResult:
        """Set the files on a file input. Hidden file inputs are supported."""
        try:
            locator, info = await self._require_element(element_id)
            if isinstance(files, (str, Path)):
                paths = [Path(files)]
            else:
                paths = [Path(path) for path in files]
            if not paths:
                raise ToolError("No files were provided.")
            missing = [str(path) for path in paths if not path.is_file()]
            if missing:
                raise ToolError(f"File not found: {', '.join(missing)}.")
            tag = str(await self._locator_evaluate(locator, "el => el.tagName.toLowerCase()"))
            field_type = str(
                await self._locator_evaluate(
                    locator, "el => (el.type || '').toLowerCase()"
                )
            )
            label = self._label(info, element_id)
            if tag != "input" or field_type != "file":
                raise ToolError(f"'{label}' is not a file input.")
            self._require_enabled(info, label)
            await locator.set_input_files(
                [str(path) for path in paths],
                timeout=self.timeout_ms,
            )
            return await self._success(
                f"Uploaded {len(paths)} file(s) to '{label}'.",
                element_id,
            )
        except (ToolError, PlaywrightError) as exc:
            return self._failure(element_id, exc)

    async def press_key(self, element_id: str, key: str) -> ActionResult:
        """Focus an element and press a key, such as Enter or Tab."""
        try:
            locator, info = await self._require_element(element_id)
            label = self._label(info, element_id)
            self._require_visible(info, label)
            self._require_enabled(info, label)
            before = self.page.url
            await locator.press(key, timeout=self.timeout_ms)
            self._clear_if_navigated(before)
            return await self._success(f"Pressed '{key}' on '{label}'.", element_id)
        except (ToolError, PlaywrightError) as exc:
            return self._failure(element_id, exc)

    async def combobox_options(self, element_id: str) -> list[str]:
        """Read the choices a custom dropdown offers, without choosing one."""
        try:
            locator, info = await self._require_element(element_id)
            label = self._label(info, element_id)
            self._require_visible(info, label)
            self._require_enabled(info, label)
            frame = self.page.frames[self._element_frames[element_id]]
            await self._open_dropdown(frame, locator)
            try:
                return await self._choices(frame, locator)
            finally:
                with suppress(PlaywrightError):
                    await locator.press("Escape", timeout=2_000)
        except (ToolError, PlaywrightError):
            return []

    async def _dropdown_open(
        self,
        frame: Any,
        locator: Locator,
    ) -> bool:
        """True when *this* control's menu is open.

        A page can have several dropdowns, and a failed pick can leave the
        previous one open. Asking whether *any* listbox is visible then reads
        the wrong choices for the next field, so check this control's own
        expanded state and its aria-controls target.
        """
        try:
            if await locator.get_attribute("aria-expanded", timeout=500) == "true":
                return True
        except PlaywrightError:
            pass
        try:
            controls = await locator.get_attribute("aria-controls", timeout=500)
        except PlaywrightError:
            return False
        if not controls:
            return False
        try:
            return bool(
                await frame.locator(f'[id="{controls}"]:visible').count()
            )
        except PlaywrightError:
            return False

    async def _open_dropdown(self, frame: Any, locator: Locator) -> None:
        """Open a custom dropdown without waiting out a click it will refuse.

        A React Select style input often ignores or intercepts clicks (the
        input is inside a control that handles the pointer), and Playwright's
        click then spends its whole timeout before failing. Focusing the input
        and pressing ArrowDown opens the same menu immediately. Fall back to a
        short click, then a forced click, and check for a visible listbox
        after each attempt so a slow page is not mistaken for an empty menu.
        """
        if await self._dropdown_open(frame, locator):
            return
        # The keyboard is the fast path, but right after hydration the widget
        # may not have attached its key handler yet and ignore the first press.
        # Retry the press a few times before spending seconds on a click that
        # a React Select control will intercept anyway.
        for _ in range(3):
            with suppress(PlaywrightError):
                await locator.focus(timeout=1_000)
            with suppress(PlaywrightError):
                await locator.press("ArrowDown", timeout=1_000)
            for _ in range(4):
                if await self._dropdown_open(frame, locator):
                    return
                await self.page.wait_for_timeout(150)
        for force in (False, True):
            with suppress(PlaywrightError):
                await locator.click(timeout=1_500, force=force)
            for _ in range(3):
                if await self._dropdown_open(frame, locator):
                    return
                await self.page.wait_for_timeout(150)

    async def _choices(
        self,
        frame: Any,
        locator: Locator,
        *,
        settle_ms: int = 800,
    ) -> list[str]:
        """The visible options of the dropdown that `locator` opens.

        A long list is virtualised, so only the rows near the scroll position
        exist in the DOM, and a city lookup fills its menu a moment after it
        opens. Read for a short while before deciding the menu is empty; the
        text the caller typed narrows the list to the wanted row.
        """
        controls = await locator.get_attribute("aria-controls", timeout=500)
        box = (
            frame.locator(f'[id="{controls}"]')
            if controls
            else frame.locator('[role="listbox"]:visible').last
        )
        try:
            await box.wait_for(state="visible", timeout=1_000)
        except PlaywrightError:
            return []
        items = box.locator('[role="option"]')
        attempts = max(1, settle_ms // 100)
        for _ in range(attempts):
            choices: list[str] = []
            try:
                count = await items.count()
            except PlaywrightError:
                count = 0
            for index in range(count):
                item = items.nth(index)
                try:
                    if not await item.is_visible():
                        continue
                    text = (await item.inner_text(timeout=300)).strip()
                except PlaywrightError:
                    continue
                if text and text not in choices:
                    choices.append(text)
            if choices:
                return choices
            await self.page.wait_for_timeout(100)
        return []

    async def _type_query(self, locator: Locator, option: str) -> bool:
        """Type the search text into a searchable dropdown."""
        query = _search_query(option) or option
        try:
            await locator.fill("", timeout=2_000)
            await locator.fill(query, timeout=2_000)
        except PlaywrightError:
            try:
                await locator.press_sequentially(query, delay=20, timeout=3_000)
            except PlaywrightError:
                return False
        await self.page.wait_for_timeout(400)
        return True

    @staticmethod
    def _is_first_choice(choices: list[str], match: str) -> bool:
        if not choices:
            return False
        first = _normalized(choices[0])
        target = _normalized(match)
        return bool(
            first == target
            or first.startswith(target)
            or target.startswith(first)
        )

    async def _pick_with_keyboard(
        self,
        frame: Any,
        locator: Locator,
        match: str,
        option: str,
    ) -> bool:
        """Narrow a searchable dropdown and choose with Enter.

        Large country lists re-render while Playwright walks them, which makes
        the matched option detach before it can be clicked. Typing the search
        term and pressing Enter is what a person does and skips that race.
        """
        if not await self._type_query(locator, option):
            return False
        choices = await self._choices(frame, locator)
        if not self._is_first_choice(choices, match):
            # The search term did not put the wanted option first; selecting
            # blindly would answer with a different country or city.
            return False
        try:
            await locator.press("Enter", timeout=2_000)
        except PlaywrightError:
            return False
        await self.page.wait_for_timeout(200)
        if not await self._dropdown_open(frame, locator):
            return True
        # A multi-select keeps its menu open after adding a choice. If the
        # wanted row is now selected, the Enter worked; clicking it again
        # would remove it.
        try:
            controls = await locator.get_attribute("aria-controls", timeout=500)
            if controls:
                selected = frame.locator(
                    f'[id="{controls}"] [role="option"][aria-selected="true"]'
                )
                for index in range(await selected.count()):
                    text = await selected.nth(index).inner_text(timeout=300)
                    if _normalized(text) == _normalized(match):
                        return True
        except PlaywrightError:
            pass
        return False

    async def _click_choice(self, frame: Any, match: str) -> None:
        clicked = await self._evaluate(
            frame,
            """(wanted) => {
                const clean = (value) => (value || '')
                    .toLowerCase()
                    .replace(/[^\\w\\s]/g, ' ')
                    .replace(/\\s+/g, ' ')
                    .trim();
                const options = Array.from(
                    document.querySelectorAll('[role="option"]')
                );
                const target = options.find(
                    (option) => clean(option.innerText) === wanted
                );
                if (!target) return false;
                target.scrollIntoView({ block: 'nearest' });
                for (const type of ['mousedown', 'mouseup', 'click']) {
                    target.dispatchEvent(new MouseEvent(type, {
                        bubbles: true,
                        cancelable: true,
                        view: window,
                    }));
                }
                return true;
            }""",
            _normalized(match),
            timeout_s=3.0,
        )
        if not clicked:
            raise ToolError(
                f"Option '{match}' disappeared before it could be clicked."
            )

    async def select_combobox(self, element_id: str, option: str) -> ActionResult:
        """Pick an option in a custom dropdown by its text, not its DOM id."""
        opened: tuple[Any, Locator] | None = None
        try:
            locator, info = await self._require_element(element_id)
            label = self._label(info, element_id)
            self._require_visible(info, label)
            self._require_enabled(info, label)
            frame = self.page.frames[self._element_frames[element_id]]
            await self._open_dropdown(frame, locator)
            opened = (frame, locator)

            full = await self._choices(frame, locator)
            match = _match_choice(full, option)
            if match is None:
                # A virtualised list only holds a window of rows, so a real
                # option (Nigeria) can be missing from what is on screen.
                # Typing the answer narrows the list to it, which is also what
                # makes a type-to-search menu load its cities at all.
                if await self._type_query(locator, option):
                    narrowed = await self._choices(frame, locator)
                    if not narrowed and not await self._dropdown_open(
                        frame, locator
                    ):
                        # Some widgets close on the first keystroke; reopen
                        # with the text still in the box so it filters.
                        await self._open_dropdown(frame, locator)
                        narrowed = await self._choices(frame, locator)
                    if narrowed:
                        full = narrowed
                        match = _match_choice(full, option)
            if match is None:
                if not full:
                    # Saying "available options: none" would blame the site
                    # for a menu that simply did not open.
                    raise OptionNotFound(
                        f"Could not open the choices for '{label}'.",
                        [],
                    )
                available = ", ".join(full[:20])
                raise OptionNotFound(
                    f"Option '{option}' is not available in '{label}'. "
                    f"Available options: {available}.",
                    full,
                )
            if not self._is_first_choice(full, match):
                # The narrowed list holds the row but not at the top; the
                # keyboard cannot know which one is wanted, so click it.
                await self._click_choice(frame, match)
            elif not await self._pick_with_keyboard(
                frame, locator, match, option
            ):
                await self._click_choice(frame, match)
            return await self._success(
                f"Selected '{match}' in '{label}'.",
                element_id,
            )
        except (ToolError, PlaywrightError) as exc:
            return self._failure(element_id, exc)
        finally:
            if opened is not None:
                # A menu left open makes the next dropdown look open too, and
                # its choices would then be read from the wrong list.
                with suppress(PlaywrightError):
                    await opened[1].press("Escape", timeout=1_000)

    async def allow_submit(self) -> None:
        """Allow submit-like clicks for the rest of this page."""
        self._allow_submit = True
        for frame in self.page.frames:
            try:
                await self._evaluate(
                    frame,
                    "window.__talentryAllowSubmit = true",
                    timeout_s=2.0,
                )
            except PlaywrightError:
                pass

    async def blocked_submits(self) -> int:
        """How many native form submits the guard stopped."""
        total = 0
        for frame in self.page.frames:
            try:
                value = await self._evaluate(
                    frame,
                    "window.__talentryBlocked || 0",
                    timeout_s=2.0,
                )
                total += int(value or 0)
            except (PlaywrightError, TypeError, ValueError):
                pass
        return total

    @staticmethod
    def _looks_like_submit(info: ElementInfo | None) -> bool:
        if info is None:
            return False
        text = info.text or info.label or ""
        if NEXT_RE.match(text):
            return False
        if info.tag == "input" and info.type == "submit":
            return True
        # A plain "Apply" control opens the form; it is not the button that
        # sends it. Recruitee keeps the form in a hidden tab, so the page also
        # holds its upload fields, which made the submit guard treat its
        # Apply tab as a submit and refuse to open the form. "Apply and
        # submit" still counts as a submit.
        if APPLY_RE.search(text) and not SUBMIT_RE.search(
            text.replace("Apply", "").replace("apply", "")
        ):
            return False
        return bool(SUBMIT_RE.search(text))

    def _resolve(
        self,
        element_id: str,
    ) -> tuple[Locator, ElementInfo | None]:
        frame_index = self._element_frames.get(element_id)
        if frame_index is None:
            raise ToolError(
                f"Unknown element id '{element_id}'. Call inspect_page again."
            )
        frames = self.page.frames
        if frame_index >= len(frames):
            raise ToolError(
                f"The frame for '{element_id}' is gone. Call inspect_page again."
            )
        locator = frames[frame_index].locator(
            f'[data-talentry-id="{element_id}"]'
        ).first
        return locator, self._elements.get(element_id)

    async def _fill_segmented_code(self, element_id: str, value: str) -> bool:
        """Spread a code across the one-character boxes some sites use.

        Greenhouse renders the emailed security code as eight separate
        <input maxlength="1"> boxes. Filling only the first box keeps one
        character and leaves the submit button disabled, so the code looks
        rejected. These boxes keep their own copy of the code, filled from
        what the person pasted, so paste the whole code first and only fall
        back to typing one character per box.
        """
        frame = self.page.frames[self._element_frames[element_id]]
        selector = f'[data-talentry-id="{element_id}"]'
        count = await self._locator_evaluate(
            frame.locator(selector),
            """(el) => {
                if (el.maxLength !== 1) return 0;
                let scope = el.closest('form');
                if (!scope) {
                    scope = el.parentElement;
                    while (
                        scope &&
                        scope !== document.body &&
                        scope.querySelectorAll('input[maxlength="1"]').length < 2
                    ) {
                        scope = scope.parentElement;
                    }
                }
                if (!scope) return 0;
                scope.querySelectorAll('[data-talentry-code]').forEach(
                    (box) => box.removeAttribute('data-talentry-code')
                );
                const boxes = Array.from(scope.querySelectorAll('input')).filter(
                    (box) =>
                        box.maxLength === 1 &&
                        !box.disabled &&
                        box.type !== 'hidden' &&
                        box.offsetParent !== null
                );
                const start = boxes.indexOf(el);
                if (start < 0 || boxes.length < 2) return 0;
                boxes.slice(start).forEach((box, index) =>
                    box.setAttribute('data-talentry-code', String(index))
                );
                return boxes.length - start;
            }"""
        )
        if not count:
            return False
        boxes = frame.locator('[data-talentry-code]')
        try:
            await self._paste_code(boxes.first, value)
            if _code_is_complete(await self.code_fill_state(), value):
                return True
            for index in range(min(len(value), count)):
                # Real keystrokes, not fill: these boxes track their own state
                # from key events, so a programmatically set value shows up on
                # screen but leaves the form incomplete and Submit dead.
                try:
                    await boxes.nth(index).press_sequentially(
                        value[index], timeout=self.timeout_ms
                    )
                except PlaywrightError:
                    # Some pages submit themselves on the last character and
                    # tear the boxes down mid-loop. Only failing on the first
                    # box means typing cannot work at all.
                    if index == 0:
                        return False
                    break
        finally:
            try:
                await asyncio.wait_for(
                    frame.locator('[data-talentry-code]').evaluate_all(
                        "(boxes) => boxes.forEach("
                        "(box) => box.removeAttribute('data-talentry-code'))"
                    ),
                    timeout=2.0,
                )
            except (PlaywrightError, asyncio.TimeoutError):
                pass
        return True

    async def _paste_code(self, box: Locator, value: str) -> bool:
        """Put the whole code in as pasted text, the way a person does.

        The code boxes are built for this: their paste handler spreads the
        characters across the boxes and stores the code the form submits.
        """
        try:
            return bool(
                await self._locator_evaluate(
                    box,
                    """(el, code) => {
                        try {
                            el.focus();
                            const data = new DataTransfer();
                            data.setData('text/plain', code);
                            el.dispatchEvent(new ClipboardEvent('paste', {
                                clipboardData: data,
                                bubbles: true,
                                cancelable: true,
                            }));
                            return true;
                        } catch (_) {
                            return false;
                        }
                    }""",
                    value,
                )
            )
        except PlaywrightError:
            return False

    async def code_fill_state(self) -> dict[str, Any] | None:
        """The code boxes' values and whether their submit button is still off.

        A code box group can show every character and still count zero, so the
        button it disables is the only honest check that the site took the
        code before it is submitted.
        """
        script = """
        () => {
          const boxes = Array.from(
            document.querySelectorAll('input[maxlength="1"]')
          );
          if (!boxes.length) return null;
          let scope = boxes[0].closest('form') || boxes[0].parentElement;
          let button = null;
          for (let step = 0; scope && step < 6; step += 1) {
            button = scope.querySelector(
              'button[type="submit"], input[type="submit"]'
            );
            if (button) break;
            scope = scope.parentElement;
          }
          if (!button) {
            button = Array.from(document.querySelectorAll('button')).find(
              (item) => /submit|verify|confirm|continue/i.test(
                item.textContent || ''
              )
            ) || null;
          }
          return {
            boxes: boxes.map((box) => box.value),
            submit_disabled: button ? Boolean(button.disabled) : null,
          };
        }
        """
        for frame in self.page.frames:
            try:
                state = await self._evaluate(frame, script, timeout_s=3.0)
            except PlaywrightError:
                continue
            if isinstance(state, dict):
                return state
        return None

    async def watch_submissions(self) -> None:
        """Record what the site's own submit requests return.

        The employer's reply is the only honest explanation for a refused
        code: it says whether the code was wrong, expired, or whether the
        form was never sent at all. Without it a refused code and a dead
        button look the same.
        """
        script = """
        (() => {
          if (window.__talentrySubmitLog) return;
          window.__talentrySubmitLog = [];
          const remember = (entry) => {
            window.__talentrySubmitLog.push(entry);
            if (window.__talentrySubmitLog.length > 5) {
              window.__talentrySubmitLog.shift();
            }
          };
          const original = window.fetch;
          if (!original) return;
          window.fetch = function (...args) {
            let url = '';
            let body = null;
            try {
              const first = args[0];
              url = String((first && first.url) || first || '');
              const options = args[1] || {};
              body = options.body;
            } catch (_) {
              body = null;
            }
            let securityCode = null;
            let hasApplication = null;
            try {
              if (typeof body === 'string') {
                const payload = JSON.parse(body);
                securityCode = payload.security_code ?? null;
                hasApplication = Boolean(payload.job_application);
              }
            } catch (_) {
              securityCode = null;
            }
            const pending = original.apply(this, args);
            pending.then(async (response) => {
              let code = null;
              let message = null;
              try {
                const payload = JSON.parse(await response.clone().text());
                code = payload.code ?? null;
                message = payload.message ?? null;
              } catch (_) {
                code = null;
              }
              remember({
                url,
                status: response.status,
                security_code: securityCode,
                application: hasApplication,
                code,
                message,
              });
            }).catch((error) => {
              remember({
                url,
                status: 0,
                security_code: securityCode,
                application: hasApplication,
                code: 'network-error',
                message: String((error && error.message) || error || ''),
              });
            });
            return pending;
          };
        })();
        """
        for frame in self.page.frames:
            try:
                await self._evaluate(frame, script, timeout_s=3.0)
            except PlaywrightError:
                pass

    async def last_submissions(self, limit: int = 3) -> list[dict[str, Any]]:
        """The most recent submit requests seen by watch_submissions."""
        seen: list[dict[str, Any]] = []
        for frame in self.page.frames:
            try:
                entries = await self._evaluate(
                    frame,
                    "(limit) => (window.__talentrySubmitLog || [])"
                    ".slice(-limit)",
                    limit,
                    timeout_s=2.0,
                )
            except PlaywrightError:
                continue
            if isinstance(entries, list):
                seen.extend(entry for entry in entries if isinstance(entry, dict))
        return seen[-limit:]

    async def _require_element(
        self,
        element_id: str,
    ) -> tuple[Locator, ElementInfo | None]:
        try:
            locator, info = self._resolve(element_id)
            if await locator.count() > 0:
                return locator, info
        except ToolError:
            info = self._elements.get(element_id)
            if info is None:
                raise
        if info is not None and await self._restore_element(element_id, info):
            locator, info = self._resolve(element_id)
            if await locator.count() > 0:
                return locator, info
        raise ToolError(
            f"Element '{element_id}' is no longer on the page. "
            "Call inspect_page again."
        )

    async def _restore_element(
        self,
        element_id: str,
        info: ElementInfo,
    ) -> bool:
        """Move a stale id onto the same control after a client-side redraw.

        Hydration and React state changes replace the input node, which takes
        the id with it even though the visible field is the same. Re-inspect,
        match by name/label/type (and position when labels repeat, like two
        "Attach" slots), then put the old id on the replacement.
        """
        key = _element_identity(info)
        peers = [
            element.id
            for element in self._elements.values()
            if _element_identity(element) == key
        ]
        if element_id not in peers:
            return False
        position = peers.index(element_id)
        try:
            inspection = await self.inspect_page(settle_frame=info.frame_index)
        except (ToolError, PlaywrightError):
            return False
        matches = [
            element
            for element in inspection.elements
            if _element_identity(element) == key
        ]
        if not matches:
            return False
        replacement = matches[position] if position < len(matches) else matches[0]
        if replacement.id == element_id:
            return True
        if replacement.frame_index >= len(self.page.frames):
            return False
        frame = self.page.frames[replacement.frame_index]
        locator = frame.locator(
            f'[data-talentry-id="{replacement.id}"]'
        ).first
        try:
            await self._locator_evaluate(
                locator,
                "(el, id) => el.setAttribute('data-talentry-id', id)",
                element_id,
            )
        except PlaywrightError:
            return False
        self._element_frames.pop(replacement.id, None)
        self._elements.pop(replacement.id, None)
        self._element_frames[element_id] = replacement.frame_index
        self._elements[element_id] = replacement.model_copy(
            update={"id": element_id}
        )
        return True

    def _label(self, info: ElementInfo | None, element_id: str) -> str:
        if info is None:
            return element_id
        return (
            info.label
            or info.name
            or info.placeholder
            or info.text
            or element_id
        )

    def _require_visible(self, info: ElementInfo | None, label: str) -> None:
        if info is not None and not info.visible:
            raise ToolError(f"'{label}' is not visible.")

    def _require_enabled(self, info: ElementInfo | None, label: str) -> None:
        if info is not None and info.disabled:
            raise ToolError(f"'{label}' is disabled.")

    def _clear_element_map(self) -> None:
        self._element_frames.clear()
        self._elements.clear()

    def _clear_if_navigated(self, before: str) -> None:
        if self.page.url != before:
            self._clear_element_map()

    async def _page_state(self) -> tuple[str, str | None]:
        url = self.page.url
        try:
            title = await self.page.title()
        except PlaywrightError:
            title = None
        return url, title

    async def _success(
        self,
        message: str,
        element_id: str | None = None,
    ) -> ActionResult:
        url, title = await self._page_state()
        return ActionResult(
            ok=True,
            message=message,
            element_id=element_id,
            url=url,
            title=title,
        )

    def _failure(
        self,
        element_id: str | None,
        exc: Exception,
    ) -> ActionResult:
        message = str(exc).strip() or exc.__class__.__name__
        logger.debug("Browser tool failed for %s: %s", element_id or "page", message)
        return ActionResult(
            ok=False,
            message=message,
            element_id=element_id,
            url=self.page.url,
            options=getattr(exc, "options", None),
        )
