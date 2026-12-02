"""Internal interview prep endpoints called by the Express backend.

There is no user auth here on purpose. The backend verifies the JWT and sends
the trusted `user_id`; this service should only be reachable from the backend.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

from db.connect import ConnectionDep
from schemas.interview_api import (
    AnswerRequest,
    AnswerResult,
    GenerateRequest,
    GenerateResult,
)
from services import ai_keys
from services.interview_evaluation import (
    AttemptNotFound,
    InvalidAnswer,
    ItemNotFound,
    evaluate_answer,
)
from services.interview_generation import (
    GenerationError,
    JobNotFound,
    generate_assessment,
)

router = APIRouter(prefix="/interview", tags=["interview"])
logger = logging.getLogger(__name__)


@router.post("/generate", response_model=GenerateResult)
def generate(body: GenerateRequest, conn: ConnectionDep) -> GenerateResult:
    try:
        api_key = ai_keys.require_key(conn, body.user_id)
        attempt_id, created = generate_assessment(
            conn,
            user_id=body.user_id,
            job_id=body.job_id,
            new_attempt=body.new_attempt,
            api_key=api_key,
        )
    except ai_keys.MissingApiKey as exc:
        raise HTTPException(status_code=428, detail=str(exc)) from exc
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except GenerationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        # Anything else (for example a rejected Gemini schema) is a provider
        # failure. Return a clean message instead of an opaque 500 page.
        logger.exception("Interview generation failed")
        status = getattr(exc, "status_code", None)
        if status == 429:
            detail = "Gemini rate limit reached. Please wait a minute and try again."
        elif status in (500, 502, 503, 504):
            detail = "Gemini is under heavy demand right now. Please try again in a minute."
        else:
            detail = "Interview generation failed. Please try again."
        raise HTTPException(status_code=502, detail=detail) from exc

    return GenerateResult(attempt_id=attempt_id, created=created)


@router.post("/evaluate", response_model=AnswerResult)
def evaluate(body: AnswerRequest, conn: ConnectionDep) -> AnswerResult:
    try:
        # Only written answers call Gemini. Passing the key softly keeps
        # multiple-choice and practice answers working without one.
        api_key = ai_keys.for_user(conn, body.user_id)
        result = evaluate_answer(
            conn,
            user_id=body.user_id,
            attempt_id=body.attempt_id,
            item_id=body.item_id,
            answer=body.answer,
            api_key=api_key,
        )
    except ai_keys.MissingApiKey as exc:
        raise HTTPException(status_code=428, detail=str(exc)) from exc
    except AttemptNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ItemNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidAnswer as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return AnswerResult(**result)
