from services.ranking import _normalize, build_prompt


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
    assert "Aim for 10" in prompt
    assert "Never pad" in prompt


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
