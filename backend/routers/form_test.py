"""
Testing a form that is not a survey: the "Test your form" page.

Open to anyone: the form check (``linter/``) and the rule-made interviews
(``pretest/``), on the rows of an XLSForm the browser has read. With an
account: AI respondents, counted as one of the user's AI requests. The form is
read for the reply and not stored.

The open endpoint does a few seconds of work for people we don't know, so the
form's size, the time spent and how many run at once are all limited.
"""

import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import accumulate
from threading import BoundedSemaphore
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from database.models import SurveyConfig
from forms.schema import FormSchema
from linter.engine import run_lint
from linter.form_source import LOGIC_COLUMNS, schema_from_payload
from linter.models import LintContext, survey_label_language
from linter.questions import iter_answerable
from pretest.interview import TooLong
from pretest.played import play
from pretest.report import Pretest
from pretest.writer import write_people
from routers.ai import require_included_ai
from services.ai_errors import AIError
from services.ai_service import ai_service, rule_error_message
from services.ai_usage import PRETEST, usage_recorder
from services.auth import CurrentUser
from services.database import DbSession
from services.email_confirmation import require_confirmed_for_ai
from services.rate_limit import limiter

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_ROWS = 3_000
MAX_CHOICES = 30_000
# Its conditions, constraints and calculations, in characters: one, and all together.
MAX_EXPRESSION = 10_000
MAX_LOGIC = 400_000
# Groups in groups, and brackets in brackets: reading either slows with its depth.
MAX_DEPTH = 50
# As many as the AI is shown (ai_service.describe_questions).
MAX_AI_QUESTIONS = 400

# The interviews stop looking for more after the first, and end at the second.
_SECONDS = 6.0
_STOP_AFTER = 10.0
_AT_ONCE = 2
_WAIT = 15.0
_running = BoundedSemaphore(_AT_ONCE)

Cell = str | int | float | bool | None


class UploadedForm(BaseModel):
    """An XLSForm's survey and choices sheets, one dict per row, by column."""

    survey: list[dict[str, Cell]] = Field(..., max_length=MAX_ROWS)
    choices: list[dict[str, Cell]] = Field(default_factory=list, max_length=MAX_CHOICES)
    has_audit: bool | None = None


class FormTestRequest(BaseModel):
    form: UploadedForm


def _brackets(expression: str) -> int:
    """How deep its brackets go."""
    steps = ((char == "(") - (char == ")") for char in expression)
    return max(accumulate(steps), default=0)


def _too_much(form: UploadedForm) -> bool:
    columns = (*LOGIC_COLUMNS, "choice_filter", "repeat_count")
    logic = [str(row[name]) for row in form.survey for name in columns if row.get(name)]
    lengths = [len(expression) for expression in logic]
    if max(lengths, default=0) > MAX_EXPRESSION or sum(lengths) > MAX_LOGIC:
        return True
    return any(_brackets(expression) > MAX_DEPTH for expression in logic)


def _schema(form: UploadedForm) -> FormSchema:
    too_large = HTTPException(status_code=413, detail="This form is too large to test here.")
    if _too_much(form):
        raise too_large
    schema = schema_from_payload(form.model_dump())
    paths = [path for q in schema.questions for path in (q.group_path, q.raw.get("group_path"))]
    if any(str(path or "").count("/") >= MAX_DEPTH for path in paths):
        raise too_large
    if not any(True for _ in iter_answerable(schema)):
        raise HTTPException(
            status_code=422,
            detail="No questions found. The survey sheet needs a type and a name column.",
        )
    return schema


def _pretest(db: DbSession, schema: FormSchema) -> Pretest:
    # Never added to the session: the pre-test reads a survey's settings and
    # checks, and this form has none.
    survey = SurveyConfig(survey_id=uuid.uuid4(), survey_name="", config_data={})
    return Pretest(db, survey, schema, seconds=_SECONDS)


@contextmanager
def _turn() -> Iterator[None]:
    """One of the few tests under way at once, so they can't crowd out the app."""
    if not _running.acquire(timeout=_WAIT):
        raise HTTPException(
            status_code=503, detail="Many forms are being tested right now. Try again in a minute."
        )
    try:
        yield
    finally:
        _running.release()


@router.post("/form-test")
@limiter.limit("10/minute;60/hour")
def test_form(request: Request, payload: FormTestRequest, db: DbSession) -> dict[str, Any]:
    """The form check and the rule-made interviews. No account needed."""
    schema = _schema(payload.form)
    with _turn():
        language = survey_label_language(None, schema.languages)
        lint = run_lint(schema, ctx=LintContext(language=language))
        pretest = _pretest(db, schema)
        pretest.interviewer.deadline = time.monotonic() + _STOP_AFTER
        try:
            interviews = pretest.run().as_dict()
        except TooLong:
            # The form check stands on its own.
            interviews = None
    return {"lint": lint.as_dict(), "pretest": interviews}


@router.post("/form-test/people")
@limiter.limit("20/hour")
def test_form_with_people(
    request: Request, payload: FormTestRequest, db: DbSession, current_user: CurrentUser
) -> dict[str, Any]:
    """Have the AI write respondents, and interview them. Counts as one AI request."""
    require_confirmed_for_ai(current_user)
    schema = _schema(payload.form)
    if sum(1 for _ in iter_answerable(schema)) > MAX_AI_QUESTIONS:
        raise HTTPException(
            status_code=413,
            detail=f"Simulated respondents can take forms of up to {MAX_AI_QUESTIONS} questions here.",
        )
    require_included_ai(db, current_user)
    pretest = _pretest(db, schema)
    try:
        people = write_people(
            ai_service,
            schema,
            pretest.language,
            record=usage_recorder(
                db,
                None,
                PRETEST,
                user_id=current_user.user_id,
                billed_user_id=current_user.user_id,
                merge_retries=True,
            ),
            end_user=str(current_user.user_id),
        )
    except AIError as error:
        raise HTTPException(status_code=503, detail=rule_error_message(error)) from error
    if not people:
        raise HTTPException(status_code=503, detail="The AI wrote no one to interview. Try again.")
    with _turn():
        pretest.interviewer.deadline = time.monotonic() + _STOP_AFTER
        try:
            return play(pretest, people)
        except TooLong:
            raise HTTPException(
                status_code=422, detail="This form is too complex to interview people with here."
            ) from None
