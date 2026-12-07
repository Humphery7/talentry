"""Generate one interview prep assessment with Gemini and save it."""

from __future__ import annotations

import json
import logging
import random
import re
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

import psycopg
from pydantic import ValidationError

from config.settings import settings
from schemas.interview import (
    MAX_ITEMS_PER_SECTION,
    MAX_SECTIONS,
    MAX_TOTAL_ITEMS,
    Assessment,
    compute_progress,
    public_assessment,
)
from services import interview_store
from services.gemini import generate_json

logger = logging.getLogger(__name__)

MAX_JOB_DESCRIPTION = 6_000
MAX_CV_TEXT = 8_000

MIN_SECTIONS = 3
MIN_ITEMS_PER_SECTION = 2
MAX_PREVIOUS_QUESTIONS = 24

# A bare range ("6 to 18") made the model pick the smallest legal number every
# time. These are still ranges, not fixed counts: the model chooses the exact
# number from the band that fits the role's level. A first job posting with no
# seniority sits in the default band, which is deliberately a professional
# loop rather than a 6-question screen.
_LEVEL_ITEM_RANGES: dict[str, tuple[int, int]] = {
    "intern": (6, 9),
    "entry": (6, 9),
    "junior": (6, 9),
    "mid": (8, 12),
    "senior": (10, 15),
    "staff": (12, 18),
    "principal": (12, 18),
    "lead": (11, 17),
    "director": (10, 16),
    "executive": (10, 16),
}
_DEFAULT_ITEM_RANGE = (8, 13)
# Titles often carry the level even when the crawler could not fill `seniority`.
_TITLE_LEVEL_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bdirector\b|\bvp\b|\bvice president\b|\bchief\b|\bcto\b", "executive"),
    (r"\bintern\b", "intern"),
    (r"\bprincipal\b", "principal"),
    (r"\bstaff\b", "staff"),
    (r"\bsenior\b|\bsr\.?\b", "senior"),
    (r"\blead\b|\bhead of\b", "lead"),
    (r"\bjunior\b|\bgraduate\b|\bentry[- ]level\b|\bassociate\b", "entry"),
)

SYSTEM_INSTRUCTION = """You design realistic, job-specific interview preparation assessments for one candidate.
Use only the job and candidate profile provided. Never invent candidate experience.
Each attempt should read like a different interviewer prepared it: vary the angle, the
section mix, the difficulty and the wording. Choose the sections and the number of
questions that this role's real interview loop would contain, with depth appropriate to
the seniority and scope of the job. Return JSON that matches the requested schema."""

# A different interviewer voice each attempt. The attempt number rotates the
# voice so consecutive runs do not sound like the same template.
INTERVIEWER_STYLES: tuple[tuple[str, str], ...] = (
    ("hiring manager", "cares about ownership, judgement and how you work with a team"),
    ("senior engineer", "probes implementation depth, debugging instincts and code quality"),
    ("tech lead", "explores architecture, trade-offs and how you communicate decisions"),
    ("bar raiser", "pushes on edge cases and how you reason when the answer is not obvious"),
    ("cross-functional partner", "focuses on collaboration, product thinking and clear communication"),
)

FOCUS_ANGLES = (
    "a realistic week in this role",
    "the hardest parts of this job",
    "how this team ships, reviews and debugs work",
    "the decisions this role makes day to day",
    "the tools and systems named in the job description",
    "what separates a good candidate from a great one here",
    "the trade-offs this role has to balance",
    "the moments where this role has the most impact",
)

GENERATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "role_family": {"type": "string"},
        "summary": {"type": "string"},
        "question_count": {"type": "integer"},
        "loop_rationale": {"type": "string"},
        "estimated_minutes": {"type": "integer"},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "type": {
                        "type": "string",
                        "enum": [
                            "general",
                            "behavioural",
                            "coding",
                            "technical",
                            "role_specific",
                            "system_design",
                            "other",
                        ],
                    },
                    "title": {"type": "string"},
                    "priority": {
                        "type": "string",
                        "enum": ["high", "medium", "low"],
                    },
                    "description": {"type": "string"},
                    "estimated_minutes": {"type": "integer"},
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "type": {
                                    "type": "string",
                                    "enum": [
                                        "text_response",
                                        "multiple_choice",
                                        "external_practice",
                                        "debugging",
                                        "code_reading",
                                        "sql_exercise",
                                        "scenario",
                                    ],
                                },
                                "question": {"type": "string"},
                                "instructions": {"type": "string"},
                                "topic": {"type": "string"},
                                "difficulty": {
                                    "type": "string",
                                    "enum": ["easy", "medium", "hard"],
                                },
                                "relevance": {
                                    "type": "string",
                                    "enum": ["high", "medium", "low"],
                                },
                                "estimated_minutes": {"type": "integer"},
                                "options": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "string"},
                                            "text": {"type": "string"},
                                        },
                                        "required": ["id", "text"],
                                    },
                                },
                                "resource": {
                                    "type": "object",
                                    "properties": {
                                        "provider": {"type": "string"},
                                        "title": {"type": "string"},
                                        "url": {"type": "string"},
                                    },
                                    "required": ["provider", "title", "url"],
                                },
                                "evaluation": {
                                    "type": "object",
                                    "properties": {
                                        "method": {
                                            "type": "string",
                                            "enum": [
                                                "objective",
                                                "llm_rubric",
                                                "activity",
                                            ],
                                        },
                                        "correct_option_id": {"type": "string"},
                                        "explanation": {"type": "string"},
                                        "model_answer": {"type": "string"},
                                        "rubric": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "criterion": {"type": "string"},
                                                    "weight": {"type": "number"},
                                                    "description": {
                                                        "type": "string"
                                                    },
                                                },
                                                "required": [
                                                    "criterion",
                                                    "weight",
                                                    "description",
                                                ],
                                            },
                                        },
                                    },
                                    "required": ["method"],
                                },
                            },
                            "required": [
                                "id",
                                "type",
                                "question",
                                "topic",
                                "difficulty",
                                "relevance",
                                "estimated_minutes",
                                "evaluation",
                            ],
                        },
                    },
                },
                "required": [
                    "id",
                    "type",
                    "title",
                    "priority",
                    "description",
                    "estimated_minutes",
                    "items",
                ],
            },
        },
    },
    "required": [
        "role_family",
        "summary",
        "question_count",
        "loop_rationale",
        "estimated_minutes",
        "sections",
    ],
}


class GenerationError(RuntimeError):
    pass


class JobNotFound(RuntimeError):
    pass


def _strip_html(html: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;", " ", text, flags=re.I)
    text = re.sub(r"&amp;", "&", text, flags=re.I)
    text = re.sub(r"&lt;", "<", text, flags=re.I)
    text = re.sub(r"&gt;", ">", text, flags=re.I)
    text = re.sub(r"&quot;", '"', text, flags=re.I)
    text = re.sub(r"&#39;|&apos;", "'", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def _json_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return []
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    return []


def _profile_text(profile: dict[str, Any] | None) -> str:
    if not profile:
        return "No candidate profile supplied; design for the job only."

    parts: list[str] = []

    def add(label: str, value: str | None) -> None:
        text = (value or "").strip()
        if text:
            parts.append(f"{label}: {text}")

    add("Headline", profile.get("headline"))
    add("Current title", profile.get("current_title"))
    years = profile.get("years_experience")
    if years is not None:
        parts.append(f"Years of experience: {years}")
    add("Location", profile.get("location"))
    add("Summary", profile.get("summary"))
    cv_text = (profile.get("cv_data") or "").strip()
    if cv_text:
        parts.append(f"CV:\n{cv_text[:MAX_CV_TEXT]}")
    return "\n\n".join(parts) or "No candidate profile supplied; design for the job only."


def _assessment_title(job: dict[str, Any]) -> str:
    """A stable heading; the model does not need to spend tokens on it."""
    role = str(job.get("title") or "Role").strip() or "Role"
    company = str(job.get("company_name") or "").strip()
    title = f"{role} Interview Prep — {company}" if company else f"{role} Interview Prep"
    return title[:160]


def _variation(attempt_no: int) -> tuple[str, str, str]:
    style, brief = INTERVIEWER_STYLES[(max(attempt_no, 1) - 1) % len(INTERVIEWER_STYLES)]
    angle = random.choice(FOCUS_ANGLES)
    return style, brief, angle


def _level_for_job(job: dict[str, Any]) -> str | None:
    seniority = str(job.get("seniority") or "").strip().lower()
    if seniority in _LEVEL_ITEM_RANGES:
        return seniority
    title = str(job.get("title") or "").lower()
    for pattern, level in _TITLE_LEVEL_PATTERNS:
        if re.search(pattern, title):
            return level
    return None


def _item_range(job: dict[str, Any]) -> tuple[int, int, str]:
    """The realistic question-count band and level label for this job."""
    level = _level_for_job(job)
    low, high = _LEVEL_ITEM_RANGES.get(level, _DEFAULT_ITEM_RANGE)
    return low, high, level or "professional"


def _previous_questions_block(questions: list[str] | None) -> str:
    if not questions:
        return ""
    lines = "\n".join(f"- {question[:240]}" for question in questions[:MAX_PREVIOUS_QUESTIONS])
    return f"""
QUESTIONS ALREADY USED IN EARLIER ATTEMPTS
{lines}

Do not repeat these or lightly reword them. Take a clearly different direction."""


def _retry_note(error: Exception, low_items: int, high_items: int) -> str:
    detail = " ".join(str(error).split())[:400]
    return (
        f"The previous response was rejected: {detail}\n"
        f"Choose a realistic total for this role between {low_items} and {high_items} "
        f"questions (not blindly the lower bound), put it in `question_count`, and make "
        f"the sections contain exactly that many items. Spread them over "
        f"{MIN_SECTIONS}-{MAX_SECTIONS} sections with "
        f"{MIN_ITEMS_PER_SECTION}-{MAX_ITEMS_PER_SECTION} items each. "
        f"Follow the schema exactly."
    )


def build_generation_prompt(
    job: dict[str, Any],
    profile: dict[str, Any] | None,
    *,
    attempt_no: int = 1,
    previous_questions: list[str] | None = None,
    retry_note: str | None = None,
    item_range: tuple[int, int] | None = None,
) -> str:
    description = _strip_html(job.get("description") or "")[:MAX_JOB_DESCRIPTION]
    locations = ", ".join(_json_list(job.get("locations_json"))) or "Unspecified"
    technologies = ", ".join(_json_list(job.get("technologies_json"))) or "Unspecified"
    style, style_brief, angle = _variation(attempt_no)
    correction = f"\nCORRECTION\n{retry_note}\n" if retry_note else ""
    low_items, high_items, level = _item_range(job)
    if item_range is not None:
        low_items, high_items = item_range

    return f"""JOB
Title: {job.get("title") or "Unspecified"}
Company: {job.get("company_name") or "Unspecified"}
Seniority: {job.get("seniority") or "Unspecified"}
Occupation: {job.get("occupation") or "Unspecified"}
Technologies: {technologies}
Locations: {locations}
Employment type: {job.get("employment_type") or "Unspecified"}
Workplace: {job.get("workplace_type") or "Unspecified"}
Description:
{description or "No description provided."}

CANDIDATE PROFILE
{_profile_text(profile)}

THIS ATTEMPT
- Attempt {attempt_no}. Treat it as a fresh interview, not a re-run of an old template.
- The interviewer is a {style} who {style_brief}.
- Spend this set on {angle}.
- If this candidate has seen earlier attempts, make this one obviously different. An
  earlier attempt's question count does not dictate this one: choose the length that fits
  this role, not the previous run.
{_previous_questions_block(previous_questions)}

WHAT TO BUILD
- First decide how many questions a realistic interview loop for this {level} role
  would contain. Base it on the job title, seniority, description and company: a narrow
  screen is shorter, a broad senior loop goes deeper. A realistic range for this role is
  about {low_items}-{high_items} questions. Choose the exact number yourself from that
  range instead of reflexively taking the lower bound, and put it in `question_count`.
- Use `loop_rationale` to explain that choice in one or two sentences, and mention the
  count and why it fits this role in `summary`.
- `sections` must contain exactly `question_count` items in total. Count every item
  across every section before returning; do not return a different total.
- Pick {MIN_SECTIONS}-{MAX_SECTIONS} sections that reflect a real interview loop for this
  job. Do not force a fixed template: names, order and emphasis should change with the role.
- Spread those questions over the sections sensibly: most sections get
  {MIN_ITEMS_PER_SECTION}-{MAX_ITEMS_PER_SECTION} questions.
- Vary the mix: behavioural, technical, role-specific, coding/SQL, system design,
  debugging and scenario questions as the role justifies. Include at least one written
  answer and one non-written activity when the role allows it.
- Vary difficulty and length. Do not make every question "medium", and do not start every
  question the same way.
- Ground questions in this company, product, stack and seniority. Prefer concrete
  situations a real interviewer would ask about over textbook definitions.
- Ask what would actually predict success in this job. Skip filler.
- For software engineering roles include 2-5 LeetCode problems. For data roles,
  emphasise SQL exercises. Use canonical LeetCode URLs of the form
  https://leetcode.com/problems/<slug>/.
- Only include system design when the role and seniority justify it.
- multiple_choice items need 2-6 options, a correct_option_id and an explanation.
- text_response, debugging, code_reading, sql_exercise and scenario items need a
  rubric with 2-4 weighted criteria.
- external_practice items need a resource and activity evaluation.
- All section and item ids must be unique, lowercase letters, numbers and hyphens.
- Return only the JSON object described by the schema.{correction}"""


def _slug(value: Any, fallback: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return text[:40] or fallback


def _unique(value: str, used: set[str]) -> str:
    candidate = value
    suffix = 2
    while candidate in used:
        candidate = f"{value[:36]}-{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _canonical_leetcode(url: str) -> str:
    parsed = urlparse(url)
    match = re.search(r"/problems/([a-z0-9-]+)", parsed.path.lower())
    return f"https://leetcode.com/problems/{match.group(1)}/" if match else url


def normalize_payload(payload: Any) -> dict[str, Any]:
    """Make model output a little more forgiving before Pydantic validates it."""
    if not isinstance(payload, dict):
        raise GenerationError("The model did not return a JSON object.")

    data = dict(payload)
    sections = data.get("sections")
    if not isinstance(sections, list):
        raise GenerationError("The model did not return any sections.")

    for key in ("difficulty", "relevance", "priority"):
        if isinstance(data.get(key), str):
            data[key] = data[key].lower()

    section_ids: set[str] = set()
    item_ids: set[str] = set()

    for section_index, section in enumerate(sections, start=1):
        if not isinstance(section, dict):
            raise GenerationError("A section was not a JSON object.")

        section["id"] = _unique(
            _slug(section.get("id"), f"section-{section_index}"), section_ids
        )
        if isinstance(section.get("priority"), str):
            section["priority"] = section["priority"].lower()
        if isinstance(section.get("type"), str):
            section["type"] = section["type"].lower()

        items = section.get("items")
        if not isinstance(items, list):
            items = []
        section["items"] = items

        for item_index, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                raise GenerationError("An item was not a JSON object.")

            item["id"] = _unique(
                _slug(item.get("id"), f"{section['id']}-{item_index}"), item_ids
            )
            for key in ("type", "difficulty", "relevance"):
                if isinstance(item.get(key), str):
                    item[key] = item[key].lower()

            item_type = item.get("type")
            if item_type == "multiple_choice":
                if not isinstance(item.get("options"), list):
                    item["options"] = []
            else:
                # Only multiple_choice items may carry options. Written and
                # practice items reject them, so drop a stray model field
                # instead of failing an otherwise usable question.
                item["options"] = []
            if item_type != "external_practice":
                # Likewise, only external_practice may carry a resource.
                item.pop("resource", None)

            for option_index, option in enumerate(item["options"], start=1):
                if isinstance(option, dict) and not option.get("id"):
                    option["id"] = chr(96 + option_index)

            if item.get("resource") is not None and isinstance(item["resource"], dict):
                provider = str(item["resource"].get("provider") or "").lower()
                if provider == "leetcode" and item["resource"].get("url"):
                    item["resource"]["url"] = _canonical_leetcode(
                        str(item["resource"]["url"])
                    )

            evaluation = item.get("evaluation")
            if isinstance(evaluation, dict):
                evaluation["method"] = {
                    "multiple_choice": "objective",
                    "external_practice": "activity",
                }.get(item_type, "llm_rubric")
                if evaluation.get("rubric") is None:
                    evaluation["rubric"] = []

    return data


def _generate_valid_assessment(
    job: dict[str, Any],
    profile: dict[str, Any] | None,
    api_key: str | None = None,
    *,
    attempt_no: int = 1,
    previous_questions: list[str] | None = None,
) -> Assessment:
    last_error: Exception | None = None
    low_items, high_items, _level = _item_range(job)

    for attempt in range(2):
        prompt = build_generation_prompt(
            job,
            profile,
            attempt_no=attempt_no,
            previous_questions=previous_questions,
            retry_note=(
                _retry_note(last_error, low_items, high_items) if last_error else None
            ),
            item_range=(low_items, high_items),
        )
        try:
            payload = generate_json(
                api_key=api_key,
                input=prompt,
                system_instruction=SYSTEM_INSTRUCTION,
                schema=GENERATION_SCHEMA,
                temperature=settings.INTERVIEW_TEMPERATURE,
            )
            normalized = normalize_payload(payload)
            declared = normalized.get("question_count")
            if not isinstance(declared, int) or isinstance(declared, bool):
                raise GenerationError("question_count must be an integer")
            if not low_items <= declared <= high_items:
                raise GenerationError(
                    f"question_count {declared} is outside {low_items}-{high_items}"
                )
            assessment = Assessment.model_validate(normalized)
            count = sum(len(section.items) for section in assessment.sections)
            if count != declared:
                raise GenerationError(
                    f"question_count said {declared}, sections contain {count}"
                )
            assessment.title = _assessment_title(job)
            return assessment
        except (ValidationError, GenerationError, json.JSONDecodeError) as exc:
            last_error = exc
            logger.warning("Interview assessment attempt %s was invalid: %s", attempt + 1, exc)

    raise GenerationError(
        "The model returned an invalid assessment. Please try again."
    ) from last_error


def generate_assessment(
    conn: psycopg.Connection,
    *,
    user_id: UUID,
    job_id: int,
    new_attempt: bool,
    api_key: str | None = None,
) -> tuple[UUID, bool]:
    """Return (attempt_id, created). Reuses the latest attempt unless asked for a new one."""
    lock_key = f"interview:{user_id}:{job_id}"
    conn.execute("SELECT pg_advisory_lock(hashtext(%s))", (lock_key,))
    conn.commit()

    try:
        if not new_attempt:
            existing = interview_store.latest_attempt(conn, user_id, job_id)
            if existing:
                return existing["id"], False

        job = interview_store.load_job(conn, job_id)
        if job is None:
            raise JobNotFound("Job not found.")
        profile = interview_store.load_profile(conn, user_id)
        # The advisory lock keeps this number stable while the model runs.
        attempt_no = interview_store.next_attempt_no(conn, user_id, job_id)
        previous_questions = (
            interview_store.recent_questions(conn, user_id, job_id)
            if new_attempt
            else []
        )
        conn.commit()

        assessment = _generate_valid_assessment(
            job,
            profile,
            api_key,
            attempt_no=attempt_no,
            previous_questions=previous_questions,
        )
        internal = assessment.model_dump(mode="json")
        public = public_assessment(assessment)
        progress = compute_progress(assessment, [])

        with conn.transaction():
            if new_attempt:
                interview_store.supersede_active(conn, user_id, job_id)
            attempt_id = interview_store.insert_attempt(
                conn,
                user_id=user_id,
                job_id=job_id,
                attempt_no=attempt_no,
                title=assessment.title,
                role_family=assessment.role_family,
                assessment_internal=internal,
                assessment_public=public,
                progress=progress,
            )
        return attempt_id, True
    finally:
        conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (lock_key,))
        conn.commit()
