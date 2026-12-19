"""
A person's Kobo projects, and a project's form, read with their own Kobo key.

For the New survey page (routers/kobo.py) and for an assistant setting a
survey up (mcp_server/setup_tools.py). The key never leaves the backend, so
these reads happen here rather than in the browser or the assistant.
"""

from __future__ import annotations

import logging
import re

from sqlalchemy.orm import Session

from database.models import User
from etl.kobo_fetcher import KoboFetcher
from forms import load_form_schema
from schemas import KoboProject, SurveyFormResponse
from services.auth import get_user_kobo_token
from services.kobo_form import stored_form
from services.kobo_servers import user_server
from services.permissions import get_accessible_surveys

logger = logging.getLogger(__name__)

# Kobo asset UIDs are an "a" followed by base62. Validated rather than trusted
# because the value is interpolated into the upstream request path.
ASSET_UID_PATTERN = re.compile(r"^a[A-Za-z0-9]{6,40}$")
# A project's link in Kobo: .../#/forms/<uid>/... or .../api/v2/assets/<uid>/...
_UID_IN_LINK = re.compile(r"/(?:forms|assets)/(a[A-Za-z0-9]{6,40})")

# Order of the picker's groups: projects collecting data first.
PROJECT_STATUS_ORDER = {"deployed": 0, "draft": 1, "archived": 2}


class KoboProjectError(Exception):
    """What went wrong, in words for the person, with the HTTP status that goes with it."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def asset_uid_from(text: str) -> str | None:
    """The project ID in a Kobo project link, or the ID itself (frontend/utils/koboUrl.ts)."""
    text = (text or "").strip()
    found = _UID_IN_LINK.search(text)
    if found:
        return found.group(1)
    return text if ASSET_UID_PATTERN.match(text) else None


def _project_status(asset: dict) -> str:
    """Kobo's own deployment status, derived from older fields when it is absent."""
    status = asset.get("deployment_status")
    if status in PROJECT_STATUS_ORDER:
        return status
    if not asset.get("has_deployment"):
        return "draft"
    return "deployed" if asset.get("deployment__active") else "archived"


def list_projects(db: Session, user: User) -> list[KoboProject]:
    """
    The survey projects in the person's Kobo account: deployed first, then
    drafts, then archived, newest first in each; each says which survey of
    theirs already reads it.
    """
    kobo_token = get_user_kobo_token(user)
    if not kobo_token:
        raise KoboProjectError(
            "Add your Kobo API key in your account settings to see your Kobo projects.", 400
        )
    try:
        assets = KoboFetcher(api_token=kobo_token, api_url=user_server(user)).list_survey_assets()
    except Exception as exc:  # any upstream failure becomes a message
        logger.warning("Kobo project list failed for user %s: %s", user.user_id, exc)
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (401, 403):
            message = (
                "Kobo did not accept your API key. Check it in your account settings, "
                "or paste a project link instead."
            )
        else:
            message = "Could not load your projects from Kobo. Try again, or paste a project link instead."
        raise KoboProjectError(message, 502) from exc

    existing = {
        survey.kobo_asset_id: survey.survey_name
        for survey in get_accessible_surveys(db, user)
        if survey.kobo_asset_id
    }
    projects = [
        KoboProject(
            uid=asset["uid"],
            name=asset.get("name") or asset["uid"],
            status=_project_status(asset),
            submission_count=asset.get("deployment__submission_count"),
            owner_username=asset.get("owner__username"),
            date_modified=asset.get("date_modified"),
            existing_survey_name=existing.get(asset["uid"]),
        )
        for asset in assets
        if ASSET_UID_PATTERN.match(asset.get("uid") or "")
    ]
    # Newest first within each group: two passes, as the sort is stable.
    projects.sort(key=lambda project: project.date_modified or "", reverse=True)
    projects.sort(key=lambda project: PROJECT_STATUS_ORDER[project.status])
    return projects


def read_form(user: User, asset_uid: str) -> SurveyFormResponse:
    """
    A Kobo project's form, in the shape a survey stores it. Each pull later
    keeps the stored copy in step (services/kobo_form.py).
    """
    if not ASSET_UID_PATTERN.match(asset_uid or ""):
        raise KoboProjectError(
            "That does not look like a Kobo project ID. Paste the link to your "
            "project in Kobo, or the project ID itself.",
            400,
        )
    kobo_token = get_user_kobo_token(user)
    if not kobo_token:
        raise KoboProjectError(
            "Add your Kobo API key in user settings so Field Compass can read your project.", 400
        )
    try:
        asset = KoboFetcher(api_token=kobo_token, api_url=user_server(user)).get_asset_info(
            asset_uid
        )
    except Exception as exc:  # any upstream failure becomes a message
        # The upstream failure is the interesting part and belongs in the log;
        # the caller gets something they can act on.
        logger.warning("Kobo asset fetch failed for %s: %s", asset_uid, exc)
        raise KoboProjectError(
            "Could not read that project from Kobo. Check the project ID, and that "
            "your Kobo account has access to it.",
            502,
        ) from exc

    schema = load_form_schema(asset)
    if schema.is_empty:
        raise KoboProjectError(
            "That Kobo project has no form questions yet. Deploy the form in Kobo, then try again.",
            404,
        )
    form = stored_form(schema)
    return SurveyFormResponse(
        asset_uid=asset_uid,
        asset_name=asset.get("name"),
        deployed_version_id=asset.get("deployed_version_id"),
        languages=schema.languages,
        has_audit=schema.has_audit,
        survey=form["survey"],
        choices=form["choices"],
    )
