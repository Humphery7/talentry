from contextlib import nullcontext
from uuid import uuid4

import pytest

from fixtures import fixed_payload
from schemas.interview import Assessment
from services import interview_store
from services.interview_generation import (
    GENERATION_SCHEMA,
    GenerationError,
    JobNotFound,
    _generate_valid_assessment,
    _item_range,
    build_generation_prompt,
    generate_assessment,
    normalize_payload,
)


def test_generation_schema_has_no_nested_array_bounds() -> None:
    # Gemini rejects schemas whose array length limits blow up the constraint
    # state space. The minimum is enforced by the prompt and Pydantic instead.
    sections = GENERATION_SCHEMA["properties"]["sections"]
    assert "minItems" not in sections
    assert "maxItems" not in sections

    items = sections["items"]["properties"]["items"]
    assert "minItems" not in items
    assert "maxItems" not in items


class FakeConn:
    def __init__(self) -> None:
        self.statements: list[tuple[str, object]] = []

    def execute(self, sql, params=None):
        self.statements.append((sql, params))

    def commit(self) -> None:
        pass

    def transaction(self):
        return nullcontext()


def test_normalize_makes_ids_and_types_safe() -> None:
    payload = fixed_payload()
    payload["sections"][0]["id"] = ""
    payload["sections"][0]["type"] = "BEHAVIOURAL"
    payload["sections"][0]["items"][0]["id"] = ""
    payload["sections"][0]["items"][0]["type"] = "TEXT_RESPONSE"
    payload["sections"][2]["items"][0]["resource"]["url"] = (
        "https://leetcode.com/problems/two-sum/description/"
    )

    normalized = normalize_payload(payload)

    assert normalized["sections"][0]["id"] == "section-1"
    assert normalized["sections"][0]["type"] == "behavioural"
    assert normalized["sections"][0]["items"][0]["id"] == "section-1-1"
    assert normalized["sections"][0]["items"][0]["type"] == "text_response"
    assert (
        normalized["sections"][2]["items"][0]["resource"]["url"]
        == "https://leetcode.com/problems/two-sum/"
    )


def test_prompt_varies_by_attempt_and_carries_previous_questions() -> None:
    job = {"title": "Backend", "description": "Build APIs"}
    first = build_generation_prompt(job, None, attempt_no=1)
    second = build_generation_prompt(job, None, attempt_no=2)

    assert first != second
    assert "hiring manager" in first
    assert "senior engineer" in second

    prompt = build_generation_prompt(
        job,
        None,
        attempt_no=4,
        previous_questions=["Tell me about a time you disagreed."],
    )
    assert "Attempt 4" in prompt
    assert "QUESTIONS ALREADY USED IN EARLIER ATTEMPTS" in prompt
    assert "Tell me about a time you disagreed." in prompt


def test_prompt_lets_the_model_choose_within_a_realistic_range() -> None:
    job = {"title": "Backend", "description": "Build APIs"}
    first = build_generation_prompt(job, None, attempt_no=1)
    second = build_generation_prompt(job, None, attempt_no=2)

    assert "about 8-13 questions" in first
    assert "Choose the exact number yourself" in first
    assert "about 8-13 questions" in second
    # No fixed per-attempt count; the model decides inside the band.
    assert "exactly 9 questions" not in first
    assert "exactly 13 questions" not in second


def test_item_range_follows_the_level_in_the_job() -> None:
    assert _item_range({"seniority": "senior", "title": "Engineer"}) == (
        10,
        15,
        "senior",
    )
    assert _item_range({"title": "Senior Backend Engineer"}) == (
        10,
        15,
        "senior",
    )
    assert _item_range({"title": "Engineering Intern"}) == (6, 9, "intern")
    assert _item_range({"title": "Machine Learning Engineer"}) == (
        8,
        13,
        "professional",
    )


def test_generation_schema_does_not_ask_for_a_title() -> None:
    assert "title" not in GENERATION_SCHEMA["properties"]
    assert "title" not in GENERATION_SCHEMA["required"]


def test_generation_schema_asks_for_the_chosen_count() -> None:
    assert GENERATION_SCHEMA["properties"]["question_count"] == {"type": "integer"}
    assert "question_count" in GENERATION_SCHEMA["required"]
    assert "loop_rationale" in GENERATION_SCHEMA["required"]


def test_normalize_removes_fields_that_do_not_fit_the_item_type() -> None:
    payload = fixed_payload()
    item = payload["sections"][0]["items"][0]  # text_response
    item["resource"] = {
        "provider": "leetcode",
        "title": "Two Sum",
        "url": "https://leetcode.com/problems/two-sum/",
    }
    item["options"] = [{"id": "a", "text": "stray"}]
    item["evaluation"]["method"] = "activity"

    normalized = normalize_payload(payload)
    cleaned = normalized["sections"][0]["items"][0]

    assert "resource" not in cleaned
    assert cleaned["options"] == []
    assert cleaned["evaluation"]["method"] == "llm_rubric"


def test_title_is_built_from_the_job(monkeypatch) -> None:
    monkeypatch.setattr(
        "services.interview_generation.generate_json",
        lambda **kwargs: fixed_payload(),
    )
    # The shared fixture has six questions; pin a range that accepts it.
    monkeypatch.setattr(
        "services.interview_generation._item_range",
        lambda job: (6, 18, "professional"),
    )

    assessment = _generate_valid_assessment(
        {"title": "Machine Learning Engineer", "company_name": "Sia"}, None
    )

    assert assessment.title == "Machine Learning Engineer Interview Prep — Sia"


def test_generation_retries_once_then_succeeds(monkeypatch) -> None:
    calls: list[int] = []

    def fake(**kwargs):
        calls.append(1)
        return {"not": "an assessment"} if len(calls) == 1 else fixed_payload()

    monkeypatch.setattr("services.interview_generation.generate_json", fake)
    monkeypatch.setattr(
        "services.interview_generation._item_range",
        lambda job: (6, 18, "professional"),
    )

    assessment = _generate_valid_assessment({"title": "Backend"}, None)

    assert assessment.title == "Backend Interview Prep"
    assert len(calls) == 2


def test_generation_stops_after_two_invalid_responses(monkeypatch) -> None:
    monkeypatch.setattr(
        "services.interview_generation.generate_json",
        lambda **kwargs: {"not": "an assessment"},
    )

    with pytest.raises(GenerationError):
        _generate_valid_assessment({"title": "Backend"}, None)


def test_generation_retries_when_the_question_count_is_outside_the_range(
    monkeypatch,
) -> None:
    prompts: list[str] = []

    def fake(**kwargs):
        prompts.append(kwargs["input"])
        return fixed_payload()  # six questions

    monkeypatch.setattr("services.interview_generation.generate_json", fake)

    with pytest.raises(GenerationError):
        _generate_valid_assessment({"title": "Backend"}, None)

    assert len(prompts) == 2
    assert "about 8-13 questions" in prompts[0]
    assert "question_count 6 is outside 8-13" in prompts[1]


def test_generation_retries_when_the_declared_count_does_not_match(monkeypatch) -> None:
    prompts: list[str] = []

    def fake(**kwargs):
        prompts.append(kwargs["input"])
        payload = fixed_payload()
        payload["question_count"] = 9  # sections still hold six items
        return payload

    monkeypatch.setattr("services.interview_generation.generate_json", fake)
    monkeypatch.setattr(
        "services.interview_generation._item_range",
        lambda job: (6, 18, "professional"),
    )

    with pytest.raises(GenerationError):
        _generate_valid_assessment({"title": "Backend"}, None)

    assert len(prompts) == 2
    assert "question_count said 9, sections contain 6" in prompts[1]


def test_generate_reuses_the_latest_attempt_by_default(monkeypatch) -> None:
    existing_id = uuid4()
    monkeypatch.setattr(
        interview_store,
        "latest_attempt",
        lambda conn, user_id, job_id: {"id": existing_id},
    )
    generated = []
    monkeypatch.setattr(
        "services.interview_generation._generate_valid_assessment",
        lambda job, profile, api_key=None, **kwargs: generated.append(True),
    )

    attempt_id, created = generate_assessment(
        FakeConn(), user_id=uuid4(), job_id=1, new_attempt=False
    )

    assert attempt_id == existing_id
    assert created is False
    assert generated == []


def test_first_attempt_is_created_without_superseding(monkeypatch) -> None:
    assessment = Assessment.model_validate(fixed_payload())
    monkeypatch.setattr(
        interview_store, "latest_attempt", lambda conn, user_id, job_id: None
    )
    monkeypatch.setattr(
        interview_store,
        "load_job",
        lambda conn, job_id: {"id": job_id, "title": "Backend Engineer"},
    )
    monkeypatch.setattr(interview_store, "load_profile", lambda conn, user_id: None)
    monkeypatch.setattr(
        "services.interview_generation._generate_valid_assessment",
        lambda job, profile, api_key=None, **kwargs: assessment,
    )
    superseded: list[bool] = []
    monkeypatch.setattr(
        interview_store,
        "supersede_active",
        lambda conn, user_id, job_id: superseded.append(True),
    )
    monkeypatch.setattr(
        interview_store, "next_attempt_no", lambda conn, user_id, job_id: 1
    )
    new_id = uuid4()
    monkeypatch.setattr(
        interview_store,
        "insert_attempt",
        lambda conn, **kwargs: new_id,
    )

    attempt_id, created = generate_assessment(
        FakeConn(), user_id=uuid4(), job_id=7, new_attempt=False
    )

    assert attempt_id == new_id
    assert created is True
    assert superseded == []


def test_new_attempt_supersedes_and_saves(monkeypatch) -> None:
    assessment = Assessment.model_validate(fixed_payload())
    monkeypatch.setattr(
        interview_store, "latest_attempt", lambda conn, user_id, job_id: None
    )
    monkeypatch.setattr(
        interview_store,
        "load_job",
        lambda conn, job_id: {"id": job_id, "title": "Backend Engineer"},
    )
    monkeypatch.setattr(
        interview_store, "load_profile", lambda conn, user_id: None
    )
    monkeypatch.setattr(
        "services.interview_generation._generate_valid_assessment",
        lambda job, profile, api_key=None, **kwargs: assessment,
    )
    monkeypatch.setattr(
        interview_store, "recent_questions", lambda conn, user_id, job_id: []
    )
    superseded: list[bool] = []
    monkeypatch.setattr(
        interview_store,
        "supersede_active",
        lambda conn, user_id, job_id: superseded.append(True),
    )
    monkeypatch.setattr(
        interview_store, "next_attempt_no", lambda conn, user_id, job_id: 3
    )
    new_id = uuid4()
    inserted: list[dict] = []

    def insert(conn, **kwargs):
        inserted.append(kwargs)
        return new_id

    monkeypatch.setattr(interview_store, "insert_attempt", insert)

    attempt_id, created = generate_assessment(
        FakeConn(), user_id=uuid4(), job_id=7, new_attempt=True
    )

    assert attempt_id == new_id
    assert created is True
    assert superseded == [True]
    assert inserted[0]["attempt_no"] == 3
    assert inserted[0]["title"] == "Backend Engineer Interview Prep"
    assert "sections" in inserted[0]["assessment_public"]
    assert "evaluation" not in inserted[0]["assessment_public"]["sections"][0]["items"][0]


def test_missing_job_is_reported(monkeypatch) -> None:
    monkeypatch.setattr(
        interview_store, "latest_attempt", lambda conn, user_id, job_id: None
    )
    monkeypatch.setattr(interview_store, "load_job", lambda conn, job_id: None)

    with pytest.raises(JobNotFound):
        generate_assessment(
            FakeConn(), user_id=uuid4(), job_id=999, new_attempt=False
        )
