import json
import logging
import re
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from services import ai_keys, job_filters
from services.ranking import FINAL_LIMIT, rank_candidates

logger = logging.getLogger(__name__)

TOP_N = 150
# Read a wider similarity window so near-duplicate postings can be dropped
# without leaving the model with a thin or single-company pool.
FETCH_N = TOP_N * 2
MAX_PER_COMPANY = 3
MAX_CV_TEXT = 8_000


class RankingUnavailable(RuntimeError):
    """The model could not rank the candidate's jobs.

    Returning similarity-ordered jobs here used to look like a successful
    refresh while quietly replacing thoughtful matches with generic software
    roles. A user-triggered refresh now fails visibly instead.
    """


PROFILES = """
SELECT user_id, headline, current_title, years_experience, location, summary, cv_data
FROM candidate_profiles
WHERE profile_embedding IS NOT NULL
  AND (%s::uuid IS NULL OR user_id = %s)
ORDER BY user_id
"""

CANDIDATES = r"""
SELECT j.id, j.title, j.description, j.locations_json, j.employment_type,
       j.workplace_type, j.seniority, j.occupation, j.technologies_json,
       c.name AS company_name, j.distance, 1 - j.distance AS similarity
FROM candidate_profiles p
CROSS JOIN LATERAL (
  SELECT jobs.id, jobs.title, jobs.description, jobs.locations_json,
         jobs.employment_type, jobs.workplace_type, jobs.seniority,
         jobs.occupation, jobs.technologies_json, jobs.company_slug,
         jobs.embedding <=> p.profile_embedding AS distance
  FROM jobs
  WHERE jobs.status = 'open' AND jobs.embedding IS NOT NULL
    -- Never suggest a job the candidate already applied to, whether the
    -- application was made by hand or by the agent. A cancelled run did not
    -- submit anything, so it is allowed back into the pool.
    AND NOT EXISTS (
      SELECT 1 FROM applications a
      WHERE a.user_id = p.user_id AND a.job_id = jobs.id
    )
    AND NOT EXISTS (
      SELECT 1 FROM agent_applications a
      WHERE a.user_id = p.user_id AND a.job_id = jobs.id
        AND a.status <> 'cancelled'
    )
    -- Seniority is a judgement call, not a filter. The embedding stage only
    -- narrows by meaning and scope; the ranking prompt reasons about whether
    -- the level is a credible next step for this particular candidate.
    {filters}
  ORDER BY jobs.embedding <=> p.profile_embedding
  LIMIT %s
) j
LEFT JOIN companies c ON c.slug = j.company_slug
WHERE p.user_id = %s
ORDER BY j.distance
"""

READ = """
SELECT r.job_id, r.rank, r.score, r.similarity, r.reason,
       j.title, j.url, j.locations_json, j.employment_type,
       j.workplace_type, j.seniority, j.occupation,
       c.name AS company_name
FROM job_recommendations r
JOIN jobs j ON j.id = r.job_id
LEFT JOIN companies c ON c.slug = j.company_slug
WHERE r.user_id = %s
  -- A job can close between refreshes. Showing it would hand the candidate a
  -- dead apply link (and the agent would reject it as "closed").
  AND j.status = 'open'
  -- A list can be generated before an application is made. Hide those rows
  -- immediately instead of waiting for the next refresh.
  AND NOT EXISTS (
    SELECT 1 FROM applications a
    WHERE a.user_id = r.user_id AND a.job_id = r.job_id
  )
  AND NOT EXISTS (
    SELECT 1 FROM agent_applications a
    WHERE a.user_id = r.user_id AND a.job_id = r.job_id
      AND a.status <> 'cancelled'
  )
ORDER BY r.rank
"""

UPSERT_FILTERS = """
INSERT INTO recommendation_filters (user_id, filters, updated_at)
VALUES (%s, %s::jsonb, now())
ON CONFLICT (user_id) DO UPDATE
  SET filters = EXCLUDED.filters, updated_at = now()
"""

LOAD_FILTERS = """
SELECT filters FROM recommendation_filters WHERE user_id = %s
"""

PREVIOUS = """
SELECT r.job_id, j.title, c.name AS company_name
FROM job_recommendations r
JOIN jobs j ON j.id = r.job_id
LEFT JOIN companies c ON c.slug = j.company_slug
WHERE r.user_id = %s
ORDER BY r.rank
"""


def _json_array(value: Any) -> list[str]:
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


def _build_profile_text(profile: dict[str, Any]) -> str:
    parts: list[str] = []

    def add(label: str, value: str | None) -> None:
        text = (value or "").strip()
        if text:
            parts.append(f"{label}: {text}")

    add("Headline", profile["headline"])
    add("Current title", profile["current_title"])
    years = profile["years_experience"]
    if years is not None:
        parts.append(f"Years of experience: {years}")
        if years < 3:
            parts.append("Career stage: early-career.")
            parts.append(
                "Level check: with this little experience, a Senior, Staff, "
                "Principal, Lead, Director, or Executive title, a role asking for "
                "meaningfully more years, or an internship/graduate/temporary "
                "contract is usually a level mismatch. Include one only if the "
                "profile gives a concrete reason it is still the right next step."
            )
        elif years < 6:
            parts.append("Career stage: mid-level.")
            parts.append(
                "Level check: a Staff, Principal, Lead, Director, or Executive "
                "title, or a role asking for many more years, is usually a level "
                "mismatch. Include one only if the profile gives a concrete "
                "reason it is still the right next step."
            )
        else:
            parts.append("Career stage: experienced.")
    add("Location", profile["location"])
    add("Summary", profile["summary"])

    cv_text = (profile["cv_data"] or "").strip()
    if cv_text:
        parts.append(f"CV:\n{cv_text[:MAX_CV_TEXT]}")

    return "\n\n".join(parts)


def _to_candidate(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "title": row["title"] or "",
        "company": row["company_name"] or "",
        "locations": _json_array(row["locations_json"]),
        "employment_type": row["employment_type"],
        "workplace_type": row["workplace_type"],
        "seniority": row["seniority"],
        "occupation": row["occupation"],
        "technologies": _json_array(row["technologies_json"]),
        "description": row["description"] or "",
        "similarity": float(row["similarity"] or 0.0),
    }


def _previous(conn: psycopg.Connection, user_id: UUID) -> list[dict[str, Any]]:
    """The roles the candidate saw last time, for freshness and de-duplication."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(PREVIOUS, (user_id,))
        return [
            {
                "id": int(row["job_id"]),
                "title": row["title"] or "",
                "company": row["company_name"] or "",
            }
            for row in cur.fetchall()
        ]


def _title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def _diversify_candidates(
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Drop near-duplicate postings so the model sees real options.

    Crawls often produce several copies of the same role at one employer. That
    is a similarity-stage artefact, not a useful choice for the candidate, and
    it makes a shortlist look repetitive. Keep the strongest copy of each title
    and cap how many roles one employer can contribute.
    """
    out: list[dict[str, Any]] = []
    per_company: dict[str, int] = {}
    seen_titles: set[tuple[str, str]] = set()

    for candidate in candidates:
        company = (candidate["company"] or "").strip().lower()
        title = _title_key(candidate["title"])
        title_key = (company, title)
        if title_key in seen_titles:
            continue
        if company and per_company.get(company, 0) >= MAX_PER_COMPANY:
            continue

        seen_titles.add(title_key)
        if company:
            per_company[company] = per_company.get(company, 0) + 1
        out.append(candidate)
        if len(out) >= TOP_N:
            break

    return out


def _candidates(
    conn: psycopg.Connection,
    user_id: UUID,
    filters: dict[str, Any] | None = None,
    exclude: list[int] | None = None,
) -> list[dict[str, Any]]:
    # Resolve region slugs to exact location strings once; the regex fallback is
    # only used if the index cannot be built.
    region_locations: dict[str, list[str]] | None = None
    all_locations: list[str] | None = None
    if filters and filters.get("loc"):
        try:
            region_locations, all_locations = job_filters.location_index(conn)
        except Exception:
            logger.exception("Could not build the location index; using regex")

    conditions, params = job_filters.build_where(
        filters, region_locations, all_locations
    )
    params = list(params)
    # A refresh should offer something new, not the same ten jobs. Excluding
    # the previous list moves the similarity window down by one page; when the
    # eligible pool is small the caller tops it back up without this clause.
    if exclude:
        conditions = (
            f"{conditions} AND jobs.id <> ALL(%s)"
            if conditions
            else "jobs.id <> ALL(%s)"
        )
        params.append(exclude)
    sql = CANDIDATES.replace(
        "{filters}", f"AND {conditions}" if conditions else ""
    )
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, (*params, FETCH_N, user_id))
        return _diversify_candidates(
            [_to_candidate(row) for row in cur.fetchall()]
        )


def save_filters(
    conn: psycopg.Connection, user_id: UUID, filters: dict[str, Any]
) -> None:
    conn.execute(UPSERT_FILTERS, (user_id, json.dumps(filters)))


def load_filters(conn: psycopg.Connection, user_id: UUID) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(LOAD_FILTERS, (user_id,))
        row = cur.fetchone()
    return job_filters.normalize((row or {}).get("filters"))


def _save(
    conn: psycopg.Connection, user_id: UUID, ranked: list[dict[str, Any]]
) -> int:
    rows = [
        (
            user_id,
            item["job"]["id"],
            rank,
            item["score"],
            item["job"]["similarity"],
            item["reason"],
        )
        for rank, item in enumerate(ranked, start=1)
    ]

    with conn.transaction():
        conn.execute("DELETE FROM job_recommendations WHERE user_id = %s", (user_id,))
        if rows:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO job_recommendations
                      (user_id, job_id, rank, score, similarity, reason)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    rows,
                )

    return len(rows)


def refresh_recommendations(
    conn: psycopg.Connection,
    user_id: UUID | None = None,
    api_key: str | None = None,
    filters: dict[str, Any] | None = None,
) -> int:
    # A user-triggered refresh may carry new filters; saving them first means a
    # crash during ranking still leaves the choice remembered for next time.
    # `None` means "keep whatever is saved", `{}` means "clear the filters".
    saved: dict[str, Any] | None = None
    if user_id is not None and filters is not None:
        saved = job_filters.normalize(filters)
        save_filters(conn, user_id, saved)

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(PROFILES, (user_id, user_id))
        profiles = cur.fetchall()

    # A person pressing Refresh expects to see something new, so skip the jobs
    # they just saw. The scheduled all-users sweep re-ranks the best current
    # jobs instead, so it does not walk everyone down the similarity list.
    explore = user_id is not None

    total = 0
    for profile in profiles:
        owner = profile["user_id"]
        user_filters = saved if saved is not None else load_filters(conn, owner)
        previous = _previous(conn, owner) if explore else []
        candidates = _candidates(
            conn,
            owner,
            user_filters,
            exclude=[item["id"] for item in previous],
        )
        # If the fresh window is too small to fill a list, add the previously
        # shown jobs back rather than returning a short page.
        if previous and len(candidates) < FINAL_LIMIT:
            seen = {candidate["id"] for candidate in candidates}
            for extra in _candidates(conn, owner, user_filters):
                if extra["id"] not in seen:
                    candidates.append(extra)
                    seen.add(extra["id"])
                if len(candidates) >= TOP_N:
                    break
        if not candidates:
            _save(conn, owner, [])
            continue

        # A user-triggered refresh must fail with a prompt when the key is
        # missing. The all-users sweep (crawler/cron) skips that user instead
        # of failing everyone else's refresh.
        key = api_key if user_id is not None else ai_keys.for_user(conn, owner)
        if not key:
            if user_id is not None:
                raise ai_keys.MissingApiKey()
            logger.warning(
                "Skipping recommendations for user %s: no Gemini key.", owner
            )
            continue

        ranked = rank_candidates(
            _build_profile_text(profile),
            candidates,
            api_key=key,
            scope=job_filters.describe(user_filters),
            seen=previous,
            years=profile["years_experience"],
        )
        if ranked is None:
            if user_id is not None:
                raise RankingUnavailable(
                    "We could not rank your matches right now. Please try again."
                )
            # A scheduled sweep must never replace a good list with generic
            # similarity results. Leave the previous list in place.
            logger.warning(
                "Skipping recommendations for user %s: ranking failed.", owner
            )
            continue

        total += _save(conn, owner, ranked)

    return total


def list_for_user(conn: psycopg.Connection, user_id: UUID) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(READ, (user_id,))
        rows = cur.fetchall()

    return [
        {
            "jobId": int(row["job_id"]),
            "rank": row["rank"],
            "score": row["score"],
            "similarity": row["similarity"],
            "reason": row["reason"],
            "title": row["title"],
            "url": row["url"],
            "locations": _json_array(row["locations_json"]),
            "employmentType": row["employment_type"],
            "workplaceType": row["workplace_type"],
            "seniority": row["seniority"],
            "occupation": row["occupation"],
            "company": row["company_name"],
        }
        for row in rows
    ]
