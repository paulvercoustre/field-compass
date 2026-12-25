"""
Pre-testing a survey's form before the pilot: made-up interviews that show what
its skip logic, constraints and quality checks get wrong (``pretest/``).

Two runs. The first is rules only, free, and tries to reach every question and
check. The second has Field Compass's AI write people and interviews them; it
counts as one of the user's AI requests, and each run is kept (``PretestRun``),
apart from submissions. Neither sends anything to Kobo or reads a submission.

Plain ``def`` endpoints, as in ``routers/lint.py``: the work is synchronous and
runs in the thread pool.
"""

import logging
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from database.models import PretestRun, SurveyConfig, User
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

# The most runs listed, newest first.
MAX_LISTED = 100


class RunSummary(BaseModel):
    """A kept run, without its interviews."""

    run_id: uuid.UUID
    created_at: datetime
    created_by: str | None
    people: int
    problems: int


class RunDetail(RunSummary):
    report: dict[str, Any]


def _pretest(db: DbSession, survey: SurveyConfig, user: User, label_column: str | None) -> Pretest:
    form = survey_form_for(survey, user)
    language = language_from_label_column(label_column)
    return Pretest(db, survey, form.schema, logic_missing=form.logic_missing, language=language)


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
    return _pretest(db, survey, current_user, label_column).run().as_dict()


@router.post("/surveys/{survey_id}/pretest/people")
@limiter.limit("20/hour")
def pretest_survey_with_people(
    request: Request,
    survey: EditableSurvey,
    db: DbSession,
    current_user: CurrentUser,
    label_column: str | None = None,
) -> RunDetail:
    """Have the AI write people, interview them, and keep the run. Editor access."""
    provider = provider_for(db, survey, current_user, CHECKS)
    pretest = _pretest(db, survey, current_user, label_column)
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
    report = play(pretest, people)
    run = PretestRun(
        survey_id=survey.survey_id,
        created_by=current_user.user_id,
        people=report["people"],
        problems=len(report["problems"]),
        respondents=[{"who": person.who, "answers": dict(person.answers)} for person in people],
        report=report,
    )
    db.add(run)
    db.commit()
    return _detail(run, current_user.username)


def _detail(run: PretestRun, username: str | None) -> RunDetail:
    return RunDetail(
        run_id=run.run_id,
        created_at=run.created_at,
        created_by=username,
        people=run.people,
        problems=run.problems,
        report=run.report,
    )


@router.get("/surveys/{survey_id}/pretest/runs")
def list_pretest_runs(survey: ViewableSurvey, db: DbSession) -> list[RunSummary]:
    """The runs kept, newest first. Viewer access."""
    rows = (
        db.query(
            PretestRun.run_id,
            PretestRun.created_at,
            User.username,
            PretestRun.people,
            PretestRun.problems,
        )
        .outerjoin(User, User.user_id == PretestRun.created_by)
        .filter(PretestRun.survey_id == survey.survey_id)
        .order_by(PretestRun.created_at.desc())
        .limit(MAX_LISTED)
    )
    return [
        RunSummary(
            run_id=run_id, created_at=at, created_by=username, people=people, problems=problems
        )
        for run_id, at, username, people, problems in rows
    ]


@router.get("/surveys/{survey_id}/pretest/runs/{run_id}")
def get_pretest_run(run_id: uuid.UUID, survey: ViewableSurvey, db: DbSession) -> RunDetail:
    """One run, with its interviews. Viewer access."""
    found = (
        db.query(PretestRun, User.username)
        .outerjoin(User, User.user_id == PretestRun.created_by)
        .filter(PretestRun.run_id == run_id, PretestRun.survey_id == survey.survey_id)
        .first()
    )
    if found is None:
        raise HTTPException(status_code=404, detail="This pre-test run no longer exists.")
    run, username = found
    return _detail(run, username)
