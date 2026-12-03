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

SYSTEM_INSTRUCTION = """You are a thoughtful technical recruiter who knows this candidate's career. Your job is to choose the few open roles that would genuinely move them forward, not the roles that merely share keywords with their CV.

First, build a clear picture of the candidate from the profile:
- the discipline they actually practise day to day,
- the depth and scope of their experience,
- the technologies and problems they know well,
- where they are in their career and what a credible next step looks like,
- the locations, work arrangement, and employment type they can accept.

Then read every candidate job and judge it on five questions:
1. Credibility: would this person's real work history make them a credible candidate?
2. Level: is the scope right, rather than a step down into a graduate or temporary role or a leap into work they have not handled?
3. Discipline: is the job centred on the work they do, rather than a different specialism that happens to use similar tools?
4. Trajectory: would taking this role build on their strengths and open better work later?
5. Evidence: is there a concrete overlap to point to — a system they built, a technology they used, a domain they know?

Keep a job when the core discipline and level are right and the evidence is real. A small gap in one area is fine; a shared "software" label, a high embedding similarity, or one matching keyword is not enough. If a field is missing, reason from the title and description; never invent facts.

A support, solutions, sales, or IT-operations role is not a fit for a candidate whose profile is about building backend, ML, or AI systems, even when it mentions the same language. Look at what the job actually asks the person to do.

Use the candidate's stated years of experience as a reality check on level. Count the years the job asks for. A role labelled Senior, Staff, Principal, Lead, Director, or Executive — or one whose description asks for meaningfully more years than the candidate has — is not a credible next step, even when the skills line up; leave it out. Roles clearly below the candidate, such as internships, graduate programmes, junior/entry titles, or temporary contracts, are also a step down unless the profile shows they want one. When a level is not labelled, infer it from the title and description, and trust the more demanding signal when they disagree.

Return up to 10 roles, best first. If at least 10 jobs pass the discipline and level checks, return 10: do not stop at the first five just because they are stronger. If fewer than 10 pass, return fewer rather than padding with weak, wrong-discipline, or wrong-level roles.

Make the list feel curated rather than generated:
- Do not return two postings that are effectively the same role at the same company (same title or a near-duplicate description). Keep the stronger one.
- Prefer variety across companies and teams, so the candidate sees real options rather than ten versions of one job.
- Avoid repeating a role from the "roles already shown" list when a fresh, credible alternative exists.
- Write each reason as one specific sentence naming the concrete overlap between this candidate and this job. Say what they have done, what the role needs, and why it lines up. Never write generic praise such as "great fit" or "matches your skills".

Score 0-100: 90+ only for an exceptional, obvious next step; 70-89 for a strong credible match; below 70 for a plausible role with a real gap. Sort by score, then by how compelling the next step is.

The most common mistake is to include a Senior, Staff, Principal, Lead, Director, Executive, internship, graduate, or temporary role because the skills match. Treat those as level mismatches and leave them out. If that leaves fewer than 10 credible roles, return fewer.

If a scope is given, choose only jobs inside that scope; never recommend a job outside it."""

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
    seen: list[dict[str, Any]] | None = None,
) -> str:
    jobs = "\n\n".join(
        _format_candidate(candidate, index)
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
        f"{jobs}\n\n"
        f"Return up to {FINAL_LIMIT} jobs that are a realistic next step for this "
        f"candidate, best fit first. If at least {FINAL_LIMIT} jobs pass the "
        f"discipline and level checks, return {FINAL_LIMIT}; return fewer only when "
        f"the remaining jobs are clearly poor fits. Never pad the list with weak, "
        f"wrong-discipline, or wrong-level matches."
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
) -> list[dict[str, Any]] | None:
    if not candidates:
        return []

    if not api_key:
        raise MissingApiKey()

    prompt = build_prompt(profile_text, candidates, scope, seen)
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
    if items and not ranked:
        logger.warning("Ranking response contained no usable job ids")
        return None
    return ranked
