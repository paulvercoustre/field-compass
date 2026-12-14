"""
Suggested checks: the checks a survey has off, with limits read from its data
and what each would flag, and turning them on (services/suggested_checks.py).
Editors and owners, who can write checks.

The endpoints are plain ``def``: counting runs the checks over the stored
submissions, and FastAPI runs ``def`` endpoints in a thread pool.
"""

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from database.models import SurveyConfig, User
from etl.kobo_fetcher import KoboFetcher
from services import suggested_checks
from services.auth import CurrentUser, get_user_kobo_token
from services.database import DbSession
from services.kobo_servers import on_survey_server, survey_server
from services.permissions import EditableSurvey
from services.survey_config import has_checks_on

router = APIRouter()


class ApplyRequest(BaseModel):
    keys: list[str] = Field(..., min_length=1, max_length=50)


def _fetch_live(survey: SurveyConfig, user: User) -> Callable[[str], Any] | None:
    """The live form, for a survey stored before forms kept their logic (as the linter reads it)."""
    token = get_user_kobo_token(user)
    if token and on_survey_server(survey, user):
        return KoboFetcher(api_token=token, api_url=survey_server(survey)).get_asset_info
    return None


@router.get("/surveys/{survey_id}/suggested-checks")
def get_suggested_checks(
    survey: EditableSurvey, db: DbSession, current_user: CurrentUser, count: bool = True
):
    """
    The checks this survey has off that its data supports: each with why, the
    settings it would use, how many of the stored submissions it would flag,
    and whether it starts ticked (it flags a tenth of them or fewer).
    ``count=false``: the settings only, without checking the submissions.
    """
    found = suggested_checks.suggest(db, survey, _fetch_live(survey, current_user), count=count)
    return {
        "submissions": found.submissions,
        "truncated": found.truncated,
        "checks_on": has_checks_on(survey),
        **suggested_checks.public_state(survey),
        "suggestions": [item.as_dict() for item in found.items],
    }


@router.post("/surveys/{survey_id}/suggested-checks/apply")
def apply_suggested_checks(
    payload: ApplyRequest, survey: EditableSurvey, db: DbSession, current_user: CurrentUser
):
    """
    Turn on the suggested checks named, with the settings read from the data
    now; the submissions already in are checked again soon after.
    """
    found = suggested_checks.suggest(db, survey, _fetch_live(survey, current_user))
    known = found.by_key()
    keys = [key for key in dict.fromkeys(payload.keys) if key in known]
    if not keys:
        raise HTTPException(
            status_code=409,
            detail="These checks can't be turned on any more: they are on already, "
            "or the data no longer supports them. Reload the page to see the suggestions.",
        )
    suggested_checks.turn_on(db, survey, found, keys, user=current_user)
    db.commit()
    db.refresh(survey)
    return {
        **suggested_checks.public_state(survey),
        "checks_on": has_checks_on(survey),
        "config_data": survey.config_data,
    }


@router.post("/surveys/{survey_id}/suggested-checks/undo")
def undo_suggested_checks(survey: EditableSurvey, db: DbSession, current_user: CurrentUser):
    """Turn off what the last turn-on turned on, automatic or not."""
    del current_user
    if not suggested_checks.undo(db, survey):
        raise HTTPException(status_code=409, detail="There is nothing to undo.")
    db.commit()
    db.refresh(survey)
    return {
        **suggested_checks.public_state(survey),
        "checks_on": has_checks_on(survey),
        "config_data": survey.config_data,
    }


@router.post("/surveys/{survey_id}/suggested-checks/skip")
def skip_suggested_checks(survey: EditableSurvey, db: DbSession, current_user: CurrentUser):
    """Skip for now: remembered, and the survey won't turn checks on by itself."""
    suggested_checks.skip(survey, current_user)
    db.commit()
    db.refresh(survey)
    return {**suggested_checks.public_state(survey), "config_data": survey.config_data}
