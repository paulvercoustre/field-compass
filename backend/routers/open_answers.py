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


def _answers_in(db: Session, survey: SurveyConfig, user: User) -> dict[str, Any] | None:
    """Do the answers already in, now; the run, or None when nothing needed doing."""
    survey.config_data = open_answers.include_all(survey.config_data)
    db.commit()
    run_id = open_answers.do_backlog(db, survey, user)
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
    Save the settings (owner). Answers already in that the change concerns
    are done now when it fits the included usage; otherwise ``backlog`` says
    what they need, for the owner to choose (``answers-in``).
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
        survey.config_data = open_answers.write(survey.config_data, change, current_user)
    except open_answers.SettingsError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    db.commit()
    db.refresh(survey)

    backlog = open_answers.backlog(db, survey) if body.enabled else None
    waiting = bool(backlog and backlog["any"])
    fits = bool(backlog and backlog["fits"])
    run = None
    # Saved either way: the answers already in wait for a confirmed address.
    blocked = (
        AI_NEEDS_CONFIRMED_EMAIL
        if waiting and email_confirmation.unconfirmed(current_user)
        else None
    )
    if waiting and fits and not blocked:
        run = _answers_in(db, survey, current_user)
    return {
        "settings": _payload(db, survey, current_user),
        "backlog": backlog,
        "asked": waiting and not fits and not blocked,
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
