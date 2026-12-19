"""
Kobo project endpoints that are not tied to an existing survey.

Survey creation needs the form before a survey row exists, so these are keyed
on the Kobo asset UID rather than a survey_id. The browser cannot call Kobo
itself -- the API token is encrypted server-side and never leaves the backend
-- so the fetch happens on the server (services/kobo_projects.py).
"""

from fastapi import APIRouter, HTTPException, Request

from schemas import KoboProject, SurveyFormResponse
from services import kobo_projects
from services.auth import CurrentUser
from services.database import DbSession
from services.rate_limit import limiter

router = APIRouter()


@router.get("/kobo/assets", response_model=list[KoboProject])
@limiter.limit("30/minute")
def list_kobo_projects(
    request: Request,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    The survey projects in the user's Kobo account, for picking one by name.
    Saves the user finding the project in Kobo and copying its link across.
    """
    try:
        return kobo_projects.list_projects(db, current_user)
    except kobo_projects.KoboProjectError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


@router.get("/kobo/assets/{asset_uid}/form", response_model=SurveyFormResponse)
@limiter.limit("30/minute")
def get_kobo_asset_form(
    request: Request,
    asset_uid: str,
    current_user: CurrentUser,
):
    """
    Fetch a Kobo project's form, in the shape a survey stores it.

    Lets a user configure a survey straight from their Kobo project instead of
    exporting the XLSForm and uploading it by hand.
    """
    try:
        return kobo_projects.read_form(current_user, asset_uid)
    except kobo_projects.KoboProjectError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
