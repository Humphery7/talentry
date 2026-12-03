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

SYSTEM_INSTRUCTION = """You are a strict technical recruiter deciding which jobs one candidate should apply to.

Use only the candidate profile and the candidate jobs provided. Judge fit on role
discipline, skills and technologies, seniority, location, and workplace type. Do not
invent facts that are not in the profile or the job. If a field is unknown, treat it
as unknown rather than a reason to reject.

Rules:
- Only recommend a job when the candidate's actual background supports it. A backend
  or AI engineer is not a fit for a frontend or full-stack role unless the profile
  shows that kind of work. A shared "software" label is not enough.
- Respect seniority. A candidate with under 3 years of experience is early-career:
  do not recommend senior, staff, principal, lead, director or executive roles. A
  candidate with under 6 years should not get staff, principal, lead, director or
  executive roles. If the profile does not state a number, infer it from the CV
  dates and apply the same rule.
- A job that is merely similar by embedding, or merely in tech, must not be included.
- Return up to 10 jobs. When at least 10 jobs are genuinely plausible, return 10: do
  not stop early just because the top few are stronger. Return fewer only when the
  remaining jobs fail a concrete test (wrong discipline, wrong seniority, or no
  overlap with the candidate's core skills). Never pad the list with weak or
  wrong-discipline matches.
- Sort the results best fit first and give each a score from 0 to 100, where 90+ is an
  exceptional match. The reason must be one short sentence grounded in the candidate
  and the job.
- If a scope is given, choose only jobs inside that scope; never recommend a job
  outside it."""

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


def _format_candidate(candidate: dict[str, Any], index: int) -> str:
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
    description = _strip_html(candidate["description"] or "")
    if description:
        lines.append(f"Description: {description[:MAX_DESCRIPTION]}")
    return "\n".join(lines)


def build_prompt(
    profile_text: str,
    candidates: list[dict[str, Any]],
    scope: str = "",
) -> str:
    jobs = "\n\n".join(
        _format_candidate(candidate, index)
        for index, candidate in enumerate(candidates, start=1)
    )
    scope_block = f"\n\nSCOPE\n{scope}" if scope else ""
    return (
        f"CANDIDATE PROFILE\n{profile_text}{scope_block}\n\n"
        f"CANDIDATE JOBS ({len(candidates)} jobs, pre-ranked by semantic similarity)\n\n"
        f"{jobs}\n\n"
        f"Return up to {FINAL_LIMIT} jobs that are a realistic next step for this "
        f"candidate, best fit first. Aim for {FINAL_LIMIT} when that many realistic "
        f"matches exist; return fewer only when the remaining jobs are clearly poor "
        f"fits. Never pad the list with weak or wrong-discipline matches."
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
) -> list[dict[str, Any]] | None:
    if not candidates:
        return []

    if not api_key:
        raise MissingApiKey()

    try:
        # Reuse the cached client. A temporary `genai.Client(...)` is collected
        # as soon as `.interactions` is read, and its __del__ closes the HTTP
        # client mid-request ("Cannot send a request, as the client has been
        # closed"), silently dropping every ranking to the similarity fallback.
        interaction = get_client(api_key).interactions.create(
            model=settings.GEMINI_MODEL,
            input=build_prompt(profile_text, candidates, scope),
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
    except Exception:
        logger.exception("Could not rank jobs with the LLM")
        return None

    # A malformed response must not look like "the model found no matches":
    # saving an empty list would wipe a good previous recommendation set.
    items = payload.get("recommendations") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        logger.warning("Ranking response had an unexpected shape")
        return None

    ranked = _normalize(payload, candidates)
    if items and not ranked:
        logger.warning("Ranking response contained no usable job ids")
        return None
    return ranked
