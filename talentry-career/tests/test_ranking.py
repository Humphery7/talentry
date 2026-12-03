import services.ranking as ranking
from services.ranking import _level_note, _normalize, build_prompt


def _candidate(job_id: int, title: str = "Backend Engineer") -> dict:
    return {
        "id": job_id,
        "title": title,
        "company": "Example",
        "locations": ["Remote"],
        "seniority": "mid",
        "occupation": "backend-developer",
        "employment_type": "Full time",
        "workplace_type": "Remote",
        "technologies": ["Python"],
        "similarity": 0.8,
        "description": "Build APIs.",
    }


def test_level_note_flags_roles_above_or_below_the_candidate():
    assert "above" in _level_note(
        {**_candidate(1, "Senior Backend Engineer"), "seniority": "senior"}, 2
    )
    assert "below" in _level_note(
        {**_candidate(1, "Junior Backend Engineer"), "seniority": "entry"}, 2
    )
    assert "matches" in _level_note(
        {**_candidate(1, "Backend Engineer"), "seniority": "mid"}, 2
    )
    # Senior is fine at five years; staff is still above.
    assert "matches" in _level_note(
        {**_candidate(1, "Senior Backend Engineer"), "seniority": "senior"}, 5
    )
    assert "above" in _level_note(
        {**_candidate(1, "Staff Backend Engineer"), "seniority": "staff"}, 5
    )


def test_normalize_keeps_only_known_jobs_and_caps_the_list():
    candidates = [_candidate(job_id) for job_id in range(1, 13)]
    payload = {
        "recommendations": [
            {"job_id": index, "score": 90, "reason": "Good fit."}
            for index in range(1, 13)
        ]
    }

    ranked = _normalize(payload, candidates)

    assert len(ranked) == 10
    assert [item["job"]["id"] for item in ranked] == list(range(1, 11))


def test_normalize_drops_unknown_or_duplicate_job_ids():
    candidates = [_candidate(1), _candidate(2)]
    payload = {
        "recommendations": [
            {"job_id": 1, "score": 90, "reason": "Good fit."},
            {"job_id": 1, "score": 80, "reason": "Duplicate."},
            {"job_id": 99, "score": 70, "reason": "Unknown."},
        ]
    }

    ranked = _normalize(payload, candidates)

    assert [item["job"]["id"] for item in ranked] == [1]


def test_prompt_asks_for_ten_when_ten_realistic_matches_exist():
    prompt = build_prompt(
        "Years of experience: 2\nCareer stage: early-career.",
        [_candidate(1)],
    )

    assert "realistic next step" in prompt
    assert "pass the discipline and level checks" in prompt
    assert "Never include a job that fails" in prompt


class _Interaction:
    def __init__(self, text: str) -> None:
        self.output_text = text


class _Interactions:
    def __init__(self) -> None:
        self.models: list[str] = []

    def create(self, **kwargs):
        self.models.append(kwargs["model"])
        if len(self.models) == 1:
            raise RuntimeError("model overloaded")
        return _Interaction(
            '{"recommendations":[{"job_id":1,"score":90,"reason":"Good fit."}]}'
        )


class _Client:
    def __init__(self) -> None:
        self.interactions = _Interactions()


def test_rank_candidates_falls_back_when_the_first_model_is_overloaded(monkeypatch):
    client = _Client()
    monkeypatch.setattr(ranking, "get_client", lambda _key: client)
    monkeypatch.setattr(ranking.settings, "RANKING_MODEL", "first-model")
    monkeypatch.setattr(
        ranking.settings, "RANKING_FALLBACK_MODELS", "second-model"
    )

    ranked = ranking.rank_candidates(
        "Profile", [_candidate(1)], api_key="key"
    )

    assert ranked is not None
    assert ranked[0]["job"]["id"] == 1
    assert client.interactions.models == ["first-model", "second-model"]


class _EmptyClient:
    def __init__(self) -> None:
        self.interactions = self

    def create(self, **_kwargs):
        return _Interaction('{"recommendations":[]}')


def test_rank_candidates_treats_an_empty_list_as_a_failure(monkeypatch):
    monkeypatch.setattr(ranking, "get_client", lambda _key: _EmptyClient())

    assert (
        ranking.rank_candidates("Profile", [_candidate(1)], api_key="key")
        is None
    )


def test_prompt_mentions_previously_shown_roles_only_when_they_are_back_in_the_pool():
    candidates = [_candidate(1), _candidate(2)]
    seen = [
        {"id": 2, "title": "Backend Engineer", "company": "Example"},
        {"id": 9, "title": "Gone", "company": "Elsewhere"},
    ]

    prompt = build_prompt("Profile", candidates, seen=seen)

    assert "ROLES ALREADY SHOWN" in prompt
    assert "Backend Engineer at Example" in prompt
    assert "Gone at Elsewhere" not in prompt
