"""Turn a raw page inspection into a small, stable form description."""

from __future__ import annotations

import re

from schemas.agent import FormButton, FormField, FormObservation, FormOption
from schemas.browser import ElementInfo, PageInspection
from services.browser.safety import APPLY_RE, NEXT_RE, SUBMIT_RE

from .facts import classify, normalize

_TEXT_TYPES = {
    "text",
    "email",
    "tel",
    "url",
    "number",
    "search",
    "password",
    "date",
    "datetime-local",
    "month",
    "time",
    "week",
}


# File inputs are often labelled "Attach" and only their name says what they
# take. Greenhouse's cover-letter upload, for example, is `name="cover_letter"`
# with a visually hidden label "Attach", so trusting the label loses the field.
_GENERIC_ELEMENT_LABELS = {
    "attach",
    "attach file",
    "attachment",
    "upload",
    "upload file",
    "choose file",
    "choose files",
    "browse",
    "browse files",
    "select file",
    "add file",
    "file",
    "enter manually",
}


def _prettify_name(name: str) -> str:
    text = re.sub(r"[_-]+", " ", name)
    text = re.sub(
        r"\b(?:question|field|input|q)\s*\d+\b", " ", text, flags=re.IGNORECASE
    )
    text = re.sub(r"\s+", " ", text).strip()
    if not text or re.fullmatch(r"[\d\s]+", text):
        return ""
    pretty = text.title()
    pretty = re.sub(r"\bCv\b", "CV", pretty)
    pretty = re.sub(r"\bUrl\b", "URL", pretty)
    return pretty


def _label(element: ElementInfo) -> str:
    label = (
        element.label
        or element.placeholder
        or element.text
        or ""
    ).strip()
    question = (element.question or "").strip()
    name = (element.name or "").strip()
    generic = not label or normalize(label) in _GENERIC_ELEMENT_LABELS
    if generic and question:
        # Lever and similar boards put the real question in a sibling node.
        # Without it the field would be called "cards[1dd0c1f9…][ ]", so an
        # essay question could not be recognised or answered.
        return question
    if name and generic:
        pretty = _prettify_name(name)
        if pretty:
            return pretty
    return label or question or name


def _kind_and_action(element: ElementInfo) -> tuple[str, str] | None:
    tag = element.tag.lower()
    role = (element.role or "").lower()
    field_type = (element.type or "").lower()

    if tag == "label" and field_type in {"checkbox", "radio"}:
        return field_type, "click"
    if tag == "select":
        return "select", "select"
    if tag == "textarea":
        return "textarea", "fill"
    if tag == "input":
        if field_type == "file":
            return "file", "upload"
        if field_type in {"checkbox", "radio"}:
            return field_type, "checkbox" if field_type == "checkbox" else "radio"
        if field_type in {"hidden", "submit", "button", "image", "reset"}:
            return None
        if role == "combobox":
            return "combobox", "combobox"
        if field_type in _TEXT_TYPES or not field_type:
            return field_type or "text", "fill"
        return field_type, "fill"
    if role == "combobox":
        return "combobox", "combobox"
    if role in {"checkbox", "switch"}:
        return "checkbox", "click"
    if role == "radio":
        return "radio", "click"
    if role in {"textbox", "searchbox"} or element.editable:
        return "text", "fill"
    return None


def _is_radio(element: ElementInfo) -> bool:
    return (element.type or "").lower() == "radio" or (
        element.role or ""
    ).lower() == "radio"


def _radio_key(element: ElementInfo) -> tuple[str, str]:
    group = (
        element.name
        or element.question
        or element.section
        or _label(element)
    ).strip().lower()
    return group, (element.section or "").strip().lower()


def _unique_key(label: str, kind: str, seen: dict[str, int]) -> str:
    base = f"{normalize(label) or 'field'}:{kind}"
    count = seen.get(base, 0) + 1
    seen[base] = count
    return base if count == 1 else f"{base}#{count}"


def _options(element: ElementInfo) -> list[FormOption]:
    if element.tag == "select":
        return [
            FormOption(value=option.value, label=option.label)
            for option in (element.options or [])
            if option.label
        ]
    return []


def _field(element: ElementInfo, pos: int, key: str) -> FormField | None:
    kind_action = _kind_and_action(element)
    if kind_action is None:
        return None
    kind, action = kind_action
    label = _label(element) or "Unnamed field"
    if kind == "checkbox":
        value = "yes" if element.checked else ""
    elif kind == "radio":
        value = "yes" if element.checked else ""
    else:
        value = element.value or ""
    return FormField(
        element_id=element.id,
        key=key,
        label=label,
        kind=kind,
        action=action,
        required=element.required,
        value=value,
        options=_options(element),
        pos=pos,
        section=element.section,
        maxlength=element.maxlength,
        sensitive=bool(classify(label, element.section or "")),
        visible=element.visible,
    )


def _radio_option_label(element: ElementInfo) -> str:
    # A custom group (Ashby yes/no buttons) puts the question label on every
    # option; the option's own text is what distinguishes Yes from No.
    return (
        element.text or _label(element) or element.value or ""
    ).strip()


def _radio_field(
    elements: list[ElementInfo],
    pos: int,
    key: str,
) -> FormField:
    first = elements[0]
    label = (
        first.question
        or first.section
        or (first.name or "").replace("_", " ").strip()
        or _label(first)
        or "Choice"
    )
    options = [
        FormOption(
            element_id=element.id,
            value=_radio_option_label(element),
            label=_radio_option_label(element),
        )
        for element in elements
        if _radio_option_label(element)
    ]
    selected = next(
        (option.label for option in options if _selected(elements, option)),
        "",
    )
    action = "radio" if all(e.tag == "input" for e in elements) else "click"
    return FormField(
        element_id=first.id,
        key=key,
        label=label,
        kind="radio",
        action=action,
        required=any(element.required for element in elements),
        value=selected,
        options=options,
        pos=pos,
        section=first.section,
        sensitive=bool(classify(label, first.section or "")),
        visible=any(element.visible for element in elements),
    )


def _selected(elements: list[ElementInfo], option: FormOption) -> bool:
    return any(
        element.id == option.element_id and bool(element.checked)
        for element in elements
    )


def _button(element: ElementInfo) -> FormButton | None:
    tag = element.tag.lower()
    role = (element.role or "").lower()
    if tag in {"button", "summary"} or role == "button":
        text = (element.text or element.label or element.value or "").strip()
        kind = "button"
    elif tag == "a" and (element.text or element.label):
        text = (element.text or element.label or "").strip()
        kind = "link"
    elif tag == "input" and (element.type or "").lower() in {"submit", "button"}:
        text = (element.value or element.label or "").strip()
        kind = "button"
    else:
        return None
    if not text:
        return None
    is_submit = (
        bool(SUBMIT_RE.search(text))
        and not NEXT_RE.match(text)
        and not APPLY_RE.search(text)
    )
    return FormButton(
        element_id=element.id,
        text=text,
        kind=kind,
        is_submit=is_submit,
        section=element.section,
        disabled=bool(element.disabled),
    )


def build_observation(inspection: PageInspection) -> FormObservation:
    """Group radios, name fields, and separate form fields from buttons."""
    native_controls = {
        ((element.label or "").strip().lower(), (element.type or "").lower())
        for element in inspection.elements
        if element.tag == "input"
        and (element.type or "").lower() in {"checkbox", "radio"}
    }

    ordered: list[tuple[int, FormField]] = []
    buttons: list[FormButton] = []
    seen: dict[str, int] = {}
    radios: dict[tuple[str, str], tuple[int, list[ElementInfo]]] = {}

    for pos, element in enumerate(inspection.elements):
        if _is_radio(element):
            key = _radio_key(element)
            if key not in radios:
                radios[key] = (pos, [])
            radios[key][1].append(element)
            continue

        button = _button(element)
        if button is not None:
            buttons.append(button)
            continue

        if element.tag == "label" and (element.type or "").lower() in {
            "checkbox",
            "radio",
        }:
            control = (
                (element.label or "").strip().lower(),
                (element.type or "").lower(),
            )
            if control in native_controls:
                continue

        field = _field(element, pos, "")
        if field is None:
            continue
        field.key = _unique_key(field.label, field.kind, seen)
        ordered.append((pos, field))

    for pos, elements in radios.values():
        first = elements[0]
        label = (
            first.question
            or first.section
            or (first.name or "").replace("_", " ").strip()
            or _label(first)
            or "Choice"
        )
        key = _unique_key(label, "radio", seen)
        ordered.append((pos, _radio_field(elements, pos, key)))

    ordered.sort(key=lambda item: item[0])
    return FormObservation(
        url=inspection.url,
        title=inspection.title,
        text=inspection.text,
        fields=[field for _, field in ordered],
        buttons=buttons,
        errors=inspection.errors,
        signals=inspection.signals,
    )
