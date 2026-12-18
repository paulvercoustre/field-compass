"""
Open answers: transcription, translation and AI review of a survey's typed
and recorded answers, set up in one place (services/open_answers.py).

- ``GET /surveys/{id}/open-answers``: the settings as one list of questions,
  with who pays for each kind of work and how much of this month is left.
- ``PUT /surveys/{id}/open-answers`` (owner): saves them. The answers already
  in are then done at once when that fits the included usage; otherwise the
  reply says what they need (``backlog``) and nothing starts.
- ``POST /surveys/{id}/open-answers/answers-in`` (owner): the owner's answer
  to that: ``all`` does them now, ``new_only`` leaves them as they are.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database.models import SurveyConfig, User
from routers import transcription as transcription_router
from routers import translation as translation_router
from services import email_confirmation, open_answers
from services.ai_allowance import (
    Account,
    allowance_enabled,
    checks_per_month,
    checks_remaining,
    checks_used,
)
from services.ai_providers import paused_error, survey_connection
from services.auth import CurrentUser
from services.database import DbSession
from services.email_confirmation import AI_NEEDS_CONFIRMED_EMAIL, require_confirmed_for_ai
from services.permissions import OwnedSurvey, ViewableSurvey, get_user_permission
from services.runs import run_summary

router = APIRouter()


def _review(db: Session, survey: SurveyConfig, user: User) -> dict[str, Any]:
    """Who reviews: the owner's own AI key, or Field Compass's within the included reviews."""
    connection = survey_connection(db, survey)
    if connection is not None:
        paused = paused_error(db, survey)
        key = {
            "source": "own",
            "label": connection.label,
            "paused": paused.split(": ", 1)[-1] if paused else None,
        }
    else:
        key = {"source": "operator" if allowance_enabled() else None, "label": None, "paused": None}
    account = Account.of(survey)
    limit = checks_per_month() if allowance_enabled() else 0
    return {
        "available": key["source"] is not None,
        "key": {**key, "viewer_is_owner": survey.user_id == user.user_id},
        "allowance": {
            "limit": limit,
            "used": checks_used(db, account),
            "remaining": checks_remaining(db, account),
        }
        if key["source"] == "operator"
        else None,
    }


def _payload(db: Session, survey: SurveyConfig, user: User) -> dict[str, Any]:
    transcription = transcription_router._settings_payload(db, survey, user)
    translation = translation_router._payload(db, survey, user)
    permission = get_user_permission(db, user, survey.survey_id)
    return {
        **open_answers.read(survey.config_data),
        "can_edit": permission in ("owner", "admin"),
        "viewer_is_owner": survey.user_id == user.user_id,
        "has_audio": bool(transcription["audio_questions"]),
        "languages": translation["languages"],
        "form_languages": transcription["form_languages"],
        "kobo_pause": transcription["settings"]["kobo_pause"],
        "transcription": {
            "available": transcription["available"],
            "key": transcription["key"],
            "allowance": transcription["allowance"]
            if transcription["key"]["source"] == "operator"
            else None,
            "counts": transcription["counts"],
        },
        "translation": {
            "available": translation["available"],
            "key": translation["key"],
            "allowance": translation["allowance"],
            "counts": translation["counts"],
        },
        "review": _review(db, survey, user),
    }


@router.get("/surveys/{survey_id}/open-answers")
def get_open_answers(survey: ViewableSurvey, db: DbSession, current_user: CurrentUser):
    """The survey's open-answer settings, and what the settings page shows with them."""
    return _payload(db, survey, current_user)


class QuestionSteps(BaseModel):
    path: str
    transcribe: bool = False
    translate: bool = False
    review: bool = False


class OpenAnswersUpdate(BaseModel):
    enabled: bool = False
    language: str | None = None
    send_to_kobo: bool = True
    multiple_speakers: bool = False
    recording_language: str | None = None
    questions: list[QuestionSteps] = Field(default_factory=list)
    # Turning this on needs the owner to confirm, once, that respondents'
    # consent allows sending recordings and answers to AI services.
    acknowledge: bool = False
    # When answers already in need more than fits: None checks first (and returns
    # asked=True without saving); "all" saves and does them now; "new_only" saves
    # and leaves them as they are.
    answers_in: Literal["all", "new_only"] | None = None


def _with_config(survey: SurveyConfig, config_data: dict[str, Any]) -> SurveyConfig:
    """An unsaved copy of ``survey`` with proposed ``config_data`` for backlog checks."""
    return SurveyConfig(
        survey_id=survey.survey_id,
        survey_name=survey.survey_name,
        kobo_asset_id=survey.kobo_asset_id,
        kobo_api_url=survey.kobo_api_url,
        user_id=survey.user_id,
        ai_connection_id=survey.ai_connection_id,
        transcription_connection_id=survey.transcription_connection_id,
        translation_connection_id=survey.translation_connection_id,
        config_data=config_data,
    )


def _answers_in(
    db: Session, survey: SurveyConfig, user: User, steps: Collection[str] = open_answers.STEPS
) -> dict[str, Any] | None:
    """
    Do the answers already in, now, for these steps; the run, or None when
    nothing needed doing. "Only new answers" stands for the other steps.
    """
    for step in steps:
        survey.config_data = open_answers.include_step(survey.config_data, step)
    db.commit()
    run_id = open_answers.do_backlog(db, survey, user, steps)
    if run_id is None:
        return None
    from database.models import Run

    run = db.get(Run, run_id)
    return run_summary(db, run, survey) if run else None


@router.put("/surveys/{survey_id}/open-answers")
def update_open_answers(
    body: OpenAnswersUpdate, survey: OwnedSurvey, db: DbSession, current_user: CurrentUser
):
    """
    Save the settings (owner). When the change gives the answers already in
    something new to do, they are checked first: if that fits the included
    usage, the settings save and they start at once. If it doesn't, or the
    owner chose "Only new answers" for that step before, and ``answers_in``
    was not chosen yet, nothing is saved and ``asked`` is True so the owner can
    pick ``all`` or ``new_only`` (or go back and adjust the questions). Any
    other change is saved, and leaves those answers as they are.
    """
    change = open_answers.Change(
        enabled=body.enabled,
        language=body.language,
        send_to_kobo=body.send_to_kobo,
        multiple_speakers=body.multiple_speakers,
        recording_language=body.recording_language,
        questions=[q.model_dump() for q in body.questions],
        acknowledge=body.acknowledge,
    )
    try:
        new_config = open_answers.write(survey.config_data, change, current_user)
    except open_answers.SettingsError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    steps = open_answers.steps_added(survey.config_data, new_config)
    if not steps:
        survey.config_data = new_config
        db.commit()
        db.refresh(survey)
        return {
            "settings": _payload(db, survey, current_user),
            "backlog": None,
            "asked": False,
            "run": None,
            "blocked": None,
        }

    backlog = open_answers.backlog(db, _with_config(survey, new_config), steps)
    waiting = bool(backlog["any"])
    # Never without asking where the owner said "Only new answers".
    fits = bool(backlog["fits"]) and not any(
        open_answers.new_only_since(survey.config_data, step) for step in steps
    )
    blocked = (
        AI_NEEDS_CONFIRMED_EMAIL
        if waiting and email_confirmation.unconfirmed(current_user)
        else None
    )

    if body.answers_in is None and waiting and not fits and not blocked:
        return {
            "settings": _payload(db, survey, current_user),
            "backlog": backlog,
            "asked": True,
            "run": None,
            "blocked": None,
        }

    if body.answers_in == "all" and waiting:
        require_confirmed_for_ai(current_user)

    if body.answers_in == "new_only":
        held = [step for step in steps if backlog[step]["count"]]
        survey.config_data = open_answers.keep_new_only(new_config, held)
        db.commit()
        db.refresh(survey)
        return {
            "settings": _payload(db, survey, current_user),
            "backlog": backlog,
            "asked": False,
            "run": None,
            "blocked": None,
        }

    survey.config_data = new_config
    db.commit()
    db.refresh(survey)
    run = None
    if waiting and (body.answers_in == "all" or (fits and not blocked)):
        run = _answers_in(db, survey, current_user, steps)
    return {
        "settings": _payload(db, survey, current_user),
        "backlog": backlog,
        "asked": False,
        "run": run,
        "blocked": blocked,
    }


class AnswersIn(BaseModel):
    choice: Literal["all", "new_only"]


@router.get("/surveys/{survey_id}/open-answers/answers-in")
def get_answers_in(survey: OwnedSurvey, db: DbSession):
    """What the answers already in still need, whatever was chosen before (owner)."""
    return open_answers.backlog(db, survey)


@router.post("/surveys/{survey_id}/open-answers/answers-in")
def choose_answers_in(
    body: AnswersIn, survey: OwnedSurvey, db: DbSession, current_user: CurrentUser
):
    """
    The answers already in (owner): ``all`` transcribes, translates and
    reviews them now; ``new_only`` leaves them, and only answers stored from
    now on get the work they were missing.
    """
    run = None
    if body.choice == "all":
        require_confirmed_for_ai(current_user)
        run = _answers_in(db, survey, current_user)
    else:
        backlog = open_answers.backlog(db, survey)
        steps = [step for step in open_answers.STEPS if backlog[step]["count"]]
        survey.config_data = open_answers.keep_new_only(survey.config_data, steps)
        db.commit()
        db.refresh(survey)
    return {"settings": _payload(db, survey, current_user), "run": run}
