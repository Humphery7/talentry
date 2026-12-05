from uuid import uuid4

import routes.recommendations as routes
from services.recommendations import (
    READ,
    _build_profile_text,
    _candidates,
    _diversify_candidates,
)


class FakeCursor:
    def __init__(self) -> None:
        self.sql: str | None = None
        self.params: tuple | None = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def execute(self, sql, params=None):
        self.sql = sql
        self.params = params

    def fetchall(self):
        return []


class FakeConn:
    def __init__(self) -> None:
        self.cursor_obj = FakeCursor()

    def cursor(self, **_kwargs):
        return self.cursor_obj


def _capture_refresh(monkeypatch):
    calls: list[dict | None] = []
    monkeypatch.setattr(routes.ai_keys, "require_key", lambda conn, user_id: "key")
    monkeypatch.setattr(
        routes,
        "refresh_recommendations",
        lambda conn, user_id, api_key=None, filters=None: (
            calls.append(filters) or 1
        ),
    )
    return calls


def test_refresh_without_a_body_keeps_the_saved_scope(monkeypatch):
    calls = _capture_refresh(monkeypatch)

    result = routes.refresh_user(uuid4(), FakeConn(), None)

    assert calls == [None]
    assert result.count == 1


def test_refresh_without_a_filters_key_keeps_the_saved_scope(monkeypatch):
    calls = _capture_refresh(monkeypatch)

    routes.refresh_user(uuid4(), FakeConn(), routes.RefreshRequest())

    assert calls == [None]


def test_refresh_with_an_explicit_empty_scope_clears_it(monkeypatch):
    calls = _capture_refresh(monkeypatch)

    routes.refresh_user(uuid4(), FakeConn(), routes.RefreshRequest(filters={}))

    assert calls == [{}]


def test_refresh_with_filters_saves_the_new_scope(monkeypatch):
    calls = _capture_refresh(monkeypatch)

    routes.refresh_user(
        uuid4(), FakeConn(), routes.RefreshRequest(filters={"loc": ["europe"]})
    )

    assert calls == [{"loc": ["europe"]}]


def test_candidates_exclude_the_previous_recommendations():
    conn = FakeConn()

    _candidates(conn, uuid4(), None, exclude=[4, 5])

    assert conn.cursor_obj.sql is not None
    assert "jobs.id <> ALL(%s)" in conn.cursor_obj.sql
    assert [4, 5] in conn.cursor_obj.params


def test_candidates_do_not_exclude_when_there_is_no_previous_list():
    conn = FakeConn()

    _candidates(conn, uuid4(), None)

    assert conn.cursor_obj.sql is not None
    assert "jobs.id <> ALL(%s)" not in conn.cursor_obj.sql


def test_candidates_never_include_jobs_the_user_already_applied_to():
    conn = FakeConn()

    _candidates(conn, uuid4(), None)

    sql = conn.cursor_obj.sql
    assert sql is not None
    # Manual "I applied" rows and every non-cancelled agent run are excluded.
    assert "FROM applications a" in sql
    assert "FROM agent_applications a" in sql
    assert "a.status <> 'cancelled'" in sql


def test_saved_recommendations_hide_jobs_applied_to_after_generation():
    # A list can be generated, then the user applies. The read path must hide
    # that row immediately instead of waiting for the next refresh.
    assert "FROM applications a" in READ
    assert "FROM agent_applications a" in READ
    assert "a.status <> 'cancelled'" in READ


def test_saved_recommendations_hide_jobs_that_have_closed():
    # A job can close between refreshes; a saved list must not keep offering
    # a dead apply link.
    assert "j.status = 'open'" in READ


def test_candidates_do_not_hard_filter_on_seniority():
    # Seniority belongs to the ranking prompt, where the model can weigh the
    # whole profile. The similarity stage must not remove jobs by label alone.
    conn = FakeConn()

    _candidates(conn, uuid4(), None)

    sql = conn.cursor_obj.sql
    assert sql is not None
    assert "years_experience" not in sql
    assert "seniority ~*" not in sql


def _candidate(job_id: int, title: str, company: str) -> dict:
    return {"id": job_id, "title": title, "company": company}


def test_candidate_pool_drops_duplicate_postings_and_caps_one_employer():
    candidates = [
        _candidate(1, "Backend Engineer", "Esri"),
        _candidate(2, "Backend Engineer", "Esri"),
        _candidate(3, "Software Engineer II", "Esri"),
        _candidate(4, "Software Engineer III", "Esri"),
        _candidate(5, "Software Engineer IV", "Esri"),
        _candidate(6, "ML Engineer", "Lassie"),
        _candidate(7, "Backend Engineer", "Lassie"),
    ]

    kept = _diversify_candidates(candidates)

    assert [item["id"] for item in kept] == [1, 3, 4, 6, 7]
    assert sum(1 for item in kept if item["company"] == "Esri") == 3


def test_profile_text_states_the_career_stage_without_hard_rules():
    text = _build_profile_text(
        {
            "headline": "Backend and AI engineer",
            "current_title": "Software Engineer",
            "years_experience": 2,
            "location": "Lagos",
            "summary": None,
            "cv_data": "Python, FastAPI, LLMs",
        }
    )

    assert "Years of experience: 2" in text
    assert "Career stage: early-career" in text
    assert "Do not recommend" not in text
