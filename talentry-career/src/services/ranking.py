import json
import logging
import re
from typing import Any

from config.settings import settings
from services.ai_keys import MissingApiKey
from services.gemini import get_client

logger = logging.getLogger(__name__)

FINAL_LIMIT = 10
MAX_DESCRIPTION = 600

SYSTEM_INSTRUCTION = """You are a technical recruiter choosing jobs for one candidate. Use only the profile and jobs provided.

Read the candidate's discipline, years of experience, skills, and location. Decide what a credible next step looks like for this person.

For each job, check:
- Discipline: does it centre on the work the candidate does, such as backend, ML, or AI? A support, solutions, sales, or IT-operations role is not a fit even if it mentions Python. Look at what the job actually asks the person to do.
- Level: is it right for their years? Leave out Senior, Staff, Principal, Lead, Director, or Executive roles, roles asking for meaningfully more years, and internships, graduate, junior/entry, or temporary roles unless the profile says they want one. If the level is not labelled, infer it from the title and description and trust the more demanding signal.
- Evidence: is there a concrete overlap with something the candidate built, shipped, or used?
- Freshness: do not return two postings that are effectively the same role at one company. Prefer a different company when two roles are similar, and avoid a role from the "roles already shown" list when a fresh alternative exists.

Choose the 10 strongest credible jobs. If at least 10 pass the discipline and level checks, return 10 — do not stop at the first five. If fewer than 10 pass, return the ones that do. Never include a job that fails discipline or level just to reach 10.

For each job, give a score (90+ exceptional, 70-89 strong, below 70 plausible) and one specific sentence naming the concrete overlap. Never write generic praise such as "great fit" or "matches your skills". Sort best first.

If a scope is given, choose only jobs inside that scope."""

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "integer"},
                    "score": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["job_id", "score", "reason"],
            },
        }
    },
    "required": ["recommendations"],
}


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


_ABOVE = re.compile(
    r"(^|[^a-z])(senior|staff|principal|lead|director|executive|head)([^a-z]|$)",
    re.I,
)
_ABOVE_STRICT = re.compile(
    r"(^|[^a-z])(staff|principal|lead|director|executive|head)([^a-z]|$)",
    re.I,
)
_BELOW = re.compile(
    r"(^|[^a-z])(intern|internship|graduate|junior|entry|trainee|apprentice)([^a-z]|$)",
    re.I,
)
_TEMPORARY = re.compile(
    r"(^|[^a-z])(temporary|contract|freelance)([^a-z]|$)", re.I
)


def _level_note(candidate: dict[str, Any], years: int | None) -> str | None:
    """A plain-language hint, not a filter, so the model can weigh level."""
    if years is None:
        return None

    text = " ".join(
        str(candidate.get(key) or "")
        for key in ("title", "seniority", "employment_type")
    )
    if years < 3:
        above = _ABOVE.search(text)
    elif years < 6:
        above = _ABOVE_STRICT.search(text)
    else:
        above = None
    below = _BELOW.search(text) or _TEMPORARY.search(text)

    if above:
        return (
            f"Level: looks above the candidate's {years} years; include only if "
            "the description shows a smaller scope."
        )
    if below and years >= 2:
        return (
            f"Level: looks below the candidate's {years} years; include only if "
            "the description shows more scope."
        )
    return "Level: matches the candidate's experience."


def _format_candidate(
    candidate: dict[str, Any], index: int, years: int | None = None
) -> str:
    locations = ", ".join(candidate["locations"]) or "Unspecified"
    technologies = ", ".join(candidate["technologies"]) or "Unspecified"
    lines = [
        f"[{index}] Job ID: {candidate['id']}",
        f"Title: {candidate['title']}",
        f"Company: {candidate['company'] or 'Unspecified'}",
        f"Location: {locations}",
        f"Seniority: {candidate['seniority'] or 'Unspecified'}",
        f"Occupation: {candidate['occupation'] or 'Unspecified'}",
        f"Employment type: {candidate['employment_type'] or 'Unspecified'}",
        f"Workplace: {candidate['workplace_type'] or 'Unspecified'}",
        f"Technologies: {technologies}",
        f"Semantic similarity: {candidate['similarity']:.3f}",
    ]
    level = _level_note(candidate, years)
    if level:
        lines.append(level)
    description = _strip_html(candidate["description"] or "")
    if description:
        lines.append(f"Description: {description[:MAX_DESCRIPTION]}")
    return "\n".join(lines)


def build_prompt(
    profile_text: str,
    candidates: list[dict[str, Any]],
    scope: str = "",
    seen: list[dict[str, Any]] | None = None,
    years: int | None = None,
) -> str:
    jobs = "\n\n".join(
        _format_candidate(candidate, index, years)
        for index, candidate in enumerate(candidates, start=1)
    )
    scope_block = f"\n\nSCOPE\n{scope}" if scope else ""
    # Only mention previous roles that are actually back in the pool (the caller
    # re-adds them when the fresh window is too small). Listing absent roles
    # would just invite the model to chase jobs it cannot choose.
    present = {candidate["id"] for candidate in candidates}
    repeated = [
        item for item in (seen or []) if item.get("id") in present
    ][:FINAL_LIMIT]
    seen_block = ""
    if repeated:
        shown = "\n".join(
            f"- {item['title']} at {item['company'] or 'an unnamed company'}"
            for item in repeated
        )
        seen_block = (
            "\n\nROLES ALREADY SHOWN TO THIS CANDIDATE\n"
            f"{shown}\n"
            "Prefer fresh, credible alternatives over these unless one of them is "
            "clearly the strongest next step."
        )
    return (
        f"CANDIDATE PROFILE\n{profile_text}{scope_block}{seen_block}\n\n"
        f"CANDIDATE JOBS ({len(candidates)} jobs, pre-ranked by semantic similarity)\n\n"
        f"Each job includes a Level line. Treat an 'above' or 'below' note as a "
        f"strong warning unless the description clearly contradicts it.\n\n"
        f"{jobs}\n\n"
        f"Return up to {FINAL_LIMIT} jobs that are a realistic next step for this "
        f"candidate, best fit first. If at least {FINAL_LIMIT} jobs pass the "
        f"discipline and level checks, return {FINAL_LIMIT}; return fewer only when "
        f"the remaining jobs are clearly poor fits. Never include a job that fails "
        f"the discipline or level checks just to reach {FINAL_LIMIT}."
    )


def _normalize(
    payload: Any, candidates: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    items = payload.get("recommendations") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return []

    by_id = {candidate["id"]: candidate for candidate in candidates}
    seen: set[int] = set()
    ranked: list[dict[str, Any]] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            job_id = int(item["job_id"])
            score = float(item["score"])
        except (KeyError, TypeError, ValueError):
            continue
        if job_id not in by_id or job_id in seen:
            continue

        reason = str(item.get("reason") or "").strip()[:300]
        seen.add(job_id)
        ranked.append(
            {
                "job": by_id[job_id],
                "score": max(0.0, min(100.0, score)),
                "reason": reason,
            }
        )
        if len(ranked) >= FINAL_LIMIT:
            break

    return ranked


def rank_candidates(
    profile_text: str,
    candidates: list[dict[str, Any]],
    api_key: str | None = None,
    scope: str = "",
    seen: list[dict[str, Any]] | None = None,
    years: int | None = None,
) -> list[dict[str, Any]] | None:
    if not candidates:
        return []

    if not api_key:
        raise MissingApiKey()

    prompt = build_prompt(profile_text, candidates, scope, seen, years)
    models = list(
        dict.fromkeys(
            [settings.RANKING_MODEL]
            + [
                model.strip()
                for model in settings.RANKING_FALLBACK_MODELS.split(",")
                if model.strip()
            ]
        )
    )

    payload: Any = None
    for model in models:
        try:
            # Reuse the cached client. A temporary `genai.Client(...)` is
            # collected as soon as `.interactions` is read, and its __del__
            # closes the HTTP client mid-request ("Cannot send a request, as
            # the client has been closed").
            interaction = get_client(api_key).interactions.create(
                model=model,
                input=prompt,
                system_instruction=SYSTEM_INSTRUCTION,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": RESPONSE_SCHEMA,
                },
                response_mime_type="application/json",
                store=False,
            )
            payload = json.loads(interaction.output_text or "")
            break
        except Exception:
            # A demand spike on one model should not fail the refresh while
            # another capable model is available.
            logger.exception("Could not rank jobs with %s", model)

    if payload is None:
        return None

    # A malformed response must not look like "the model found no matches":
    # saving an empty list would wipe a good previous recommendation set.
    items = payload.get("recommendations") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        logger.warning("Ranking response had an unexpected shape")
        return None

    ranked = _normalize(payload, candidates)
    if not ranked:
        # An empty list from a non-empty pool is far more likely to be a model
        # miss than a true "nothing fits". Treat it as a failure so a refresh
        # never wipes a good previous list.
        logger.warning("Ranking returned no usable jobs")
        return None
    return ranked
