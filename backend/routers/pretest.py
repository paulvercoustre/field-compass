"""
Pre-testing a survey's form before the pilot: made-up interviews that show what
its skip logic, constraints and quality checks get wrong (``pretest/``).

Two runs. The first is rules only, free, and tries to reach every question and
check. The second has Field Compass's AI write people and interviews them; it
counts as one of the user's AI requests. Neither stores an interview, sends
anything to Kobo or reads a submission.

Plain ``def`` endpoints, as in ``routers/lint.py``: the work is synchronous and
runs in the thread pool.
"""

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from database.models import SurveyConfig, User
from linter.models import language_from_label_column
from pretest.played import play
from pretest.report import Pretest
from pretest.writer import write_people
from routers.ai import provider_for
from routers.lint import survey_form_for
from services.ai_errors import AIError
from services.ai_providers import CHECKS
from services.ai_service import ai_service, rule_error_message
from services.ai_usage import PRETEST, usage_recorder
from services.auth import CurrentUser
from services.database import DbSession
from services.permissions import EditableSurvey, ViewableSurvey
from services.rate_limit import limiter

logger = logging.getLogger(__name__)

router = APIRouter()


def _pretest(
    db: DbSession, survey: SurveyConfig, user: User, label_column: str | None
) -> tuple[Pretest, bool]:
    form = survey_form_for(survey, user)
    language = language_from_label_column(label_column)
    return Pretest(db, survey, form.schema, language=language), form.logic_missing


@router.post("/surveys/{survey_id}/pretest")
@limiter.limit("30/minute")
def pretest_survey(
    request: Request,
    survey: ViewableSurvey,
    db: DbSession,
    current_user: CurrentUser,
    label_column: str | None = None,
) -> dict[str, Any]:
    """Interview the form with made-up answers. Viewer access."""
    pretest, logic_missing = _pretest(db, survey, current_user, label_column)
    report = pretest.run()
    report.form_logic_missing = logic_missing
    return report.as_dict()


@router.post("/surveys/{survey_id}/pretest/people")
@limiter.limit("20/hour")
def pretest_survey_with_people(
    request: Request,
    survey: EditableSurvey,
    db: DbSession,
    current_user: CurrentUser,
    label_column: str | None = None,
) -> dict[str, Any]:
    """Have the AI write people, and interview them. Editor access."""
    provider = provider_for(db, survey, current_user, CHECKS)
    pretest, _ = _pretest(db, survey, current_user, label_column)
    try:
        people = write_people(
            ai_service,
            pretest.schema,
            pretest.language,
            record=usage_recorder(
                db,
                survey.survey_id,
                PRETEST,
                provider=provider,
                user_id=current_user.user_id,
                billed_user_id=survey.user_id,
                merge_retries=True,
            ),
            provider=provider,
            end_user=str(current_user.user_id),
        )
    except AIError as error:
        raise HTTPException(status_code=503, detail=rule_error_message(error)) from error
    if not people:
        raise HTTPException(status_code=503, detail="The AI wrote no one to interview. Try again.")
    return play(pretest, people)
