"""
A test copy of a survey: its form, settings and checks, filled with made-up
interviews (``pretest/fieldwork.py``), to see before fieldwork how it will look
and what the form gets wrong.

It is a survey of its own, so real and made-up submissions are never counted,
exported or reviewed together. It is a sample survey (services/sample_survey.py)
in every way: no Kobo project, nothing sent to Kobo, left out of the usage
figures. Its mark says which survey it copies and its number. Each one is new:
an earlier copy stays until someone deletes it.

When Field Compass's AI writes the respondents, their interviews are kept with
the copy as a pre-test run (``PretestRun``). They are sample data: what the form
refused them says nothing sure about the form, so none of it is kept as a problem.

A form uploaded on the "Test your form" page gets the same without a survey to
copy: ``make_from_form``. Its mark names no survey.
"""

from __future__ import annotations

import copy
import json
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.models import PretestRun, SubmissionCurrent, SurveyConfig, User, ValidationRule
from forms.schema import FormSchema
from linter.form_source import load_survey_form, schema_from_payload
from linter.models import survey_label_language
from pretest.expressions import names_read
from pretest.fieldwork import ENUMERATORS, Fieldwork, Made
from pretest.interview import TooLong
from pretest.played import Person, play
from pretest.report import Pretest
from schemas import SurveyFormResponse
from services import kobo_updates, new_surveys, open_answers, sample_survey, suggested_checks
from services.kobo_form import refresh_stored_form, stored_form
from services.survey_config import get_core_identifier

# Of one survey, for one person; and as many from uploaded forms.
MAX_COPIES = 10
# An uploaded form as it is stored, in characters.
MAX_FORM = 5_000_000
_NAME_LENGTH = 255
_PERIOD_AFTER_TODAY = timedelta(days=10)
# For the AI's respondents to go through the form again, to keep their interviews.
_PLAY_SECONDS = 10.0


class CantCopy(Exception):
    """Said to the person as it is."""


@dataclass
class Cast:
    """What the AI wrote: people to interview, and more answers to the open questions."""

    people: Sequence[Person] = ()
    words: Mapping[str, Sequence[str]] = field(default_factory=dict)


def mark_of(survey: SurveyConfig) -> dict[str, Any] | None:
    """
    ``{"of": the survey it copies, "number": 2}``, or None for any other survey.
    ``of`` is None when it was made from an uploaded form.
    """
    mark = (survey.config_data or {}).get(sample_survey.CONFIG_KEY)
    if not sample_survey.is_sample(survey) or not isinstance(mark, dict):
        return None
    of = mark.get("of")
    return {"of": str(of) if of else None, "number": mark.get("number")}


def _copies(db: Session, source: SurveyConfig | None, user: User) -> list[int]:
    """The numbers of this person's copies of the survey, or of those from uploaded forms."""
    of = str(source.survey_id) if source else None
    surveys = db.query(SurveyConfig).filter(
        SurveyConfig.user_id == user.user_id, SurveyConfig.kobo_asset_id.is_(None)
    )
    marks = [mark for survey in surveys if (mark := mark_of(survey))]
    return [int(mark["number"] or 0) for mark in marks if mark["of"] == of]


def check_can_copy(db: Session, source: SurveyConfig, user: User) -> None:
    if mark_of(source):
        raise CantCopy("This survey holds test data already. Copy the real survey instead.")
    if len(_copies(db, source, user)) >= MAX_COPIES:
        raise CantCopy(
            f"You have {MAX_COPIES} test copies of this survey. Delete one, then try again."
        )


def check_can_make(db: Session, user: User) -> None:
    if len(_copies(db, None, user)) >= MAX_COPIES:
        raise CantCopy(
            f"You have {MAX_COPIES} surveys made from test forms. Delete one, then try again."
        )


def config_for(schema: FormSchema) -> dict[str, Any]:
    """The settings of a survey made from an uploaded form, with no enumerator's name in it."""
    tool = stored_form(schema)
    if len(json.dumps(tool)) > MAX_FORM:
        raise CantCopy("This form is too large to make a survey from here.")
    config = new_surveys.default_config(
        SurveyFormResponse(
            asset_uid="",
            languages=schema.languages,
            has_audit=schema.has_audit,
            survey=tool["survey"],
            choices=tool["choices"],
        )
    )
    _without_real_names(config)
    return config


def latest_form(source: SurveyConfig, fetch_asset: Callable[[str], Any] | None) -> dict[str, Any]:
    """
    The survey's settings with its form as it is in Kobo now, or as stored when
    Kobo can't be read, and no enumerator's name in it. The survey itself is
    left alone.
    """
    draft = SurveyConfig(
        kobo_asset_id=source.kobo_asset_id, config_data=copy.deepcopy(source.config_data or {})
    )
    if fetch_asset is not None and source.kobo_asset_id:
        refresh_stored_form(draft, fetch_asset)
    config: dict[str, Any] = draft.config_data
    _without_real_names(config)
    return config


def _without_real_names(config: dict[str, Any]) -> None:
    """
    The enumerators to pick from become "Enumerator 1", "Enumerator 2"...: one
    of them rushes in the made-up data, which must not carry a colleague's name.
    """
    tool = config.get("kobo_tool") or {}
    name = get_core_identifier(config, "enumerator")
    schema = schema_from_payload(tool)
    question = next((q for q in schema.questions if q.name == name), None)
    if question is None or not question.list_name:
        return
    # A code the form's logic names has to stay.
    logic = [
        text
        for q in schema.questions
        for text in (
            q.relevant,
            q.constraint,
            q.calculation,
            (q.raw or {}).get("choice_filter"),
            (q.raw or {}).get("repeat_count"),
            *((q.raw or {}).get("group_relevant") or []),
        )
        if text
    ]
    keep_codes = any(name in names_read(str(text)) for text in logic)
    number = 0
    choices = []
    for row in tool.get("choices") or []:
        if row.get("list_name") == question.list_name:
            number += 1
            if number > ENUMERATORS and not keep_codes:
                continue
            renamed = {
                key: f"Enumerator {number}" if key.startswith("label") else value
                for key, value in row.items()
            }
            if not keep_codes:
                renamed["name"] = f"enumerator_{number}"
            choices.append(renamed)
        else:
            choices.append(row)
    config["kobo_tool"] = {**tool, "choices": choices}


def _settings(config: dict[str, Any], source: SurveyConfig, number: int) -> dict[str, Any]:
    """The copy's settings: the survey's own, but for what costs money."""
    config[sample_survey.CONFIG_KEY] = {"of": str(source.survey_id), "number": number}
    # AI review, transcription and translation run by themselves on what comes
    # in, and are paid for: not on a hundred made-up interviews.
    config.pop(open_answers.SETTINGS_KEY, None)
    config.pop("audio_transcription", None)
    checks = config.get("quality_checks")
    if isinstance(checks, dict):
        config["quality_checks"] = {**checks, "flag_llm_qualitative": False}
    if suggested_checks.turns_on_by_itself(source):
        return suggested_checks.mark_new(config)
    config.pop(suggested_checks.CONFIG_KEY, None)
    return config


def _name(db: Session, user: User, name: str, number: int | None) -> str:
    """The copy's name; of an uploaded form (no number), the form's own. Never one already taken."""
    taken = {
        name
        for (name,) in db.query(SurveyConfig.survey_name).filter(
            SurveyConfig.user_id == user.user_id
        )
    }
    extra = 1
    while True:
        parts = [f"test {number}"] if number else []
        parts += [str(extra)] if extra > 1 else []
        ending = f" ({', '.join(parts)})" if parts else ""
        candidate = name[: _NAME_LENGTH - len(ending)] + ending
        if candidate not in taken:
            return candidate
        extra += 1


def _add(
    db: Session, user: User, name: tuple[str, int | None], config: dict[str, Any]
) -> SurveyConfig:
    """The survey, under the next free name: another tab can take one meanwhile."""
    for tries_left in range(4, -1, -1):
        survey = SurveyConfig(
            survey_name=_name(db, user, *name),
            kobo_asset_id=None,
            kobo_api_url=None,
            config_data=config,
            user_id=user.user_id,
        )
        try:
            with db.begin_nested():
                db.add(survey)
        except IntegrityError:
            if not tries_left:
                raise
        else:
            return survey
    raise AssertionError("unreachable")


def _store(db: Session, survey: SurveyConfig, made: Sequence[Made]) -> None:
    for number, interview in enumerate(made, start=1):
        identity = str(uuid.uuid4())
        received = interview.visit.end + timedelta(minutes=5)
        db.add(
            SubmissionCurrent(
                _id=number,
                survey_id=survey.survey_id,
                _uuid=identity,
                _submission_time=received,
                end=interview.visit.end,
                submission_data={
                    "_id": number,
                    "_uuid": identity,
                    "_submission_time": received.strftime("%Y-%m-%dT%H:%M:%S"),
                    **interview.data,
                },
                data_quality_issues=[],
                qa_status="PENDING_APPROVAL",
            )
        )


def make(
    db: Session,
    source: SurveyConfig,
    user: User,
    config: dict[str, Any],
    cast: Cast | None = None,
    *,
    today: date | None = None,
) -> SurveyConfig:
    """
    The copy, owned by ``user``, with its interviews and checks, and a re-check
    of them to come seconds after the commit. ``config``: from ``latest_form``.
    Committed.
    """
    check_can_copy(db, source, user)
    number = max(_copies(db, source, user), default=0) + 1
    config = _settings(copy.deepcopy(config), source, number)
    rules = db.query(ValidationRule).filter(ValidationRule.survey_id == source.survey_id)
    return _fill(db, user, (source.survey_name, number), config, cast, rules.all(), today)


def make_from_form(
    db: Session, user: User, name: str, config: dict[str, Any], cast: Cast
) -> SurveyConfig:
    """
    The same from an uploaded form, with no survey behind it: suggested checks
    on, as in any new survey. ``config``: from ``config_for``. Committed.
    """
    check_can_make(db, user)
    number = max(_copies(db, None, user), default=0) + 1
    config = suggested_checks.mark_new(copy.deepcopy(config))
    config[sample_survey.CONFIG_KEY] = {"of": None, "number": number}
    return _fill(db, user, (name, None), config, cast)


def _fill(
    db: Session,
    user: User,
    name: tuple[str, int | None],
    config: dict[str, Any],
    cast: Cast | None,
    rules: Sequence[ValidationRule] = (),
    today: date | None = None,
) -> SurveyConfig:
    today = today or datetime.now(UTC).date()
    form = schema_from_payload(config.get("kobo_tool"))
    fieldwork = Fieldwork(
        form,
        config,
        today,
        people=cast.people if cast else (),
        words=cast.words if cast else None,
    )
    made = fieldwork.run()
    if not made:
        raise CantCopy(
            "This form took too long to fill in, so no survey was made. Check its repeats and "
            "calculations."
        )
    config["global_parameters"] = {
        **(config.get("global_parameters") or {}),
        "data_collection_start_date": fieldwork.days[0].isoformat(),
        "data_collection_end_date": (today + _PERIOD_AFTER_TODAY).isoformat(),
    }
    survey = _add(db, user, name, config)
    for rule in rules:
        db.add(
            ValidationRule(
                survey_id=survey.survey_id,
                rule_name=rule.rule_name,
                rule_data=copy.deepcopy(rule.rule_data),
                is_active=rule.is_active,
                created_at=rule.created_at,
            )
        )
    _store(db, survey, made)
    db.flush()

    if suggested_checks.turns_on_by_itself(survey):
        found = suggested_checks.suggest(db, survey)
        ticked = [item.key for item in found.items if item.ticked]
        suggested_checks.turn_on(db, survey, found, ticked, user=None, automatic=True)
    if cast and cast.people:
        _keep_run(db, survey, user, cast.people)
    kobo_updates.update_soon(db, survey)
    db.commit()
    db.refresh(survey)
    return survey


def _keep_run(db: Session, survey: SurveyConfig, user: User, people: Sequence[Person]) -> None:
    """The interviews of the AI's respondents, as the form took them."""
    db.flush()  # sessions don't autoflush: the checks just added are read back
    stored = load_survey_form(survey)
    language = survey_label_language(survey.config_data, stored.schema.languages)
    pretest = Pretest(
        db, survey, stored.schema, logic_missing=stored.logic_missing, language=language
    )
    pretest.interviewer.deadline = time.monotonic() + _PLAY_SECONDS
    try:
        report = play(pretest, people)
    except TooLong:
        # The interviews stand on their own.
        return
    db.add(
        PretestRun(
            survey_id=survey.survey_id,
            created_by=user.user_id,
            people=report["people"],
            problems=0,
            respondents=[{"who": person.who, "answers": dict(person.answers)} for person in people],
            report={**report, "problems": []},
        )
    )
