"""
Pre-testing a survey's form before the pilot: made-up interviews that show what
its skip logic, constraints and quality checks get wrong (``pretest/``).

Two ways. The first is rules only, free, and tries to reach every question and
check. The second is a test copy of the survey, filled with interviews
(services/test_copies.py): Field Compass's AI writes the people when asked,
which counts as one of the user's AI requests, and what the form made of them is
kept with the copy (``PretestRun``). Neither sends anything to Kobo or reads a
submission.

Plain ``def`` endpoints, as in ``routers/lint.py``: the work is synchronous and
runs in the thread pool.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from database.models import PretestRun, SurveyConfig, User
from forms.schema import FormSchema
from linter.form_source import schema_from_payload
from linter.models import language_from_label_column, survey_label_language
from pretest.report import Pretest
from pretest.writer import write_people, write_words
from routers.ai import provider_for
from routers.lint import survey_form_for
from services import suggested_checks, test_copies
from services.ai_client import CallUsage, ResolvedProvider
from services.ai_errors import AIError
from services.ai_providers import CHECKS
from services.ai_service import ai_service, rule_error_message
from services.ai_usage import PRETEST, usage_recorder
from services.auth import CurrentUser
from services.database import DbSession
from services.permissions import EditableSurvey, ViewableSurvey
from services.rate_limit import limiter
from services.survey_config import get_core_identifier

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


class TestCopyRequest(BaseModel):
    # Have the AI write the respondents and their open answers: one AI request.
    with_ai: bool = True


class TestCopy(BaseModel):
    survey_id: uuid.UUID
    survey_name: str


@router.post("/surveys/{survey_id}/test-copies", status_code=201)
@limiter.limit("20/hour")
def make_test_copy(
    request: Request,
    payload: TestCopyRequest,
    survey: EditableSurvey,
    db: DbSession,
    current_user: CurrentUser,
) -> TestCopy:
    """
    A test copy of the survey, filled with made-up interviews and owned by the
    caller (services/test_copies.py). Editor access.
    """
    made = copy_for_testing(db, survey, current_user, with_ai=payload.with_ai)
    return TestCopy(survey_id=made.survey_id, survey_name=made.survey_name)


def copy_for_testing(
    db: DbSession, survey: SurveyConfig, current_user: User, *, with_ai: bool
) -> SurveyConfig:
    """The copy, for the app and for an assistant (mcp_server/copy_tools.py)."""
    try:
        test_copies.check_can_copy(db, survey, current_user)
        provider = provider_for(db, survey, current_user, CHECKS) if with_ai else None
        config = test_copies.latest_form(survey, suggested_checks.live_form(survey, current_user))
        schema = schema_from_payload(config.get("kobo_tool"))
        if schema.is_empty:
            raise test_copies.CantCopy(
                "This survey has no form yet. Read the form from the Kobo project first."
            )
        cast = None
        if with_ai:
            cast = cast_for(db, current_user, schema, config, survey=survey, provider=provider)
        return test_copies.make(db, survey, current_user, config, cast)
    except test_copies.CantCopy as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


def cast_for(
    db: DbSession,
    user: User,
    schema: FormSchema,
    config: dict[str, Any],
    *,
    survey: SurveyConfig | None = None,
    provider: ResolvedProvider | None = None,
) -> test_copies.Cast:
    """
    The AI's respondents and open answers, written side by side and counted as
    one request. ``survey``: the one copied, None for an uploaded form.
    """
    record = usage_recorder(
        db,
        survey.survey_id if survey else None,
        PRETEST,
        provider=provider,
        user_id=user.user_id,
        billed_user_id=survey.user_id if survey else user.user_id,
        merge_retries=True,
    )
    language = survey_label_language(config, schema.languages)
    # Written down here, on this thread: a session isn't shared.
    calls: list[CallUsage] = []
    shared: dict[str, Any] = {
        "record": calls.append,
        "provider": provider,
        "end_user": str(user.user_id),
    }
    enumerator = get_core_identifier(config, "enumerator")
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            words = pool.submit(
                write_words,
                ai_service,
                schema,
                language,
                skip=[enumerator] if enumerator else [],
                **shared,
            )
            people = write_people(ai_service, schema, language, **shared)
            cast = test_copies.Cast(people, words.result())
    except AIError as error:
        raise HTTPException(status_code=503, detail=rule_error_message(error)) from error
    finally:
        for call in calls:
            record(call)
    if not cast.people:
        raise HTTPException(status_code=503, detail="The AI wrote no one to interview. Try again.")
    return cast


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
