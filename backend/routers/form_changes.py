"""
Form change log API endpoints.

Lets survey viewers inspect detected Kobo form changes (questions added,
removed, or modified, choice list changes, and affected checks), lets
editors/owners refresh the form and backfill Kobo's deployed version history,
and lets them acknowledge changes to dismiss the mid-collection alert banner.
"""

from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, HTTPException
from sqlalchemy import func

from database.models import FormChange, SubmissionCurrent, SurveyConfig, User
from etl.kobo_fetcher import KoboFetcher
from services import kobo_updates
from services.auth import CurrentUser, get_user_kobo_token
from services.database import DbSession
from services.form_changes import (
    list_form_changes,
    submission_counts_by_version,
    sync_kobo_form_history,
)
from services.kobo_form import refresh_stored_form
from services.kobo_servers import on_survey_server, survey_server
from services.permissions import EditableSurvey, ViewableSurvey

logger = logging.getLogger(__name__)

router = APIRouter()


def _kobo_fetcher_for_survey(
    db: DbSession, survey: SurveyConfig, current_user: User
) -> KoboFetcher:
    """Resolve a KoboFetcher on the survey's server using the caller's key or the owner's."""
    candidates: list[User | None] = [current_user]
    if survey.user_id and survey.user_id != current_user.user_id:
        candidates.append(db.query(User).filter(User.user_id == survey.user_id).first())
    for user in candidates:
        if not user:
            continue
        token = get_user_kobo_token(user)
        if token and on_survey_server(survey, user):
            return KoboFetcher(api_token=token, api_url=survey_server(survey))
    raise HTTPException(
        status_code=400,
        detail="Connect a Kobo API key in Account settings to refresh the form and its version history.",
    )


def _serialize_change(row: FormChange, counts_by_version: dict[str, int]) -> dict:
    return {
        "change_id": row.change_id,
        "detected_at": row.detected_at.isoformat() if row.detected_at else None,
        "source": row.source,
        "kobo_version_id": row.kobo_version_id,
        "previous_version_id": row.previous_version_id,
        "submissions_before": row.submissions_before,
        "submissions_on_version": (
            counts_by_version.get(row.kobo_version_id, 0) if row.kobo_version_id else None
        ),
        "mid_collection": row.submissions_before > 0,
        "summary": row.summary or {},
        "changes": row.changes or [],
        "affected_checks": row.affected_checks or [],
        "acknowledged_at": row.acknowledged_at.isoformat() if row.acknowledged_at else None,
    }


def _changes_payload(db: DbSession, survey: SurveyConfig) -> dict:
    rows = list_form_changes(db, survey.survey_id)
    counts_by_version = submission_counts_by_version(db, survey.survey_id)
    total_submissions = (
        db.query(func.count(SubmissionCurrent._id))
        .filter(SubmissionCurrent.survey_id == survey.survey_id)
        .scalar()
        or 0
    )
    unacknowledged = sum(1 for r in rows if r.acknowledged_at is None)
    unacknowledged_mid = sum(
        1 for r in rows if r.acknowledged_at is None and r.submissions_before > 0
    )
    kobo_tool = (survey.config_data or {}).get("kobo_tool") or {}
    return {
        "survey_id": str(survey.survey_id),
        "current_version_id": kobo_tool.get("version_id"),
        "total_submissions": int(total_submissions),
        "submission_counts_by_version": counts_by_version,
        "unacknowledged_count": unacknowledged,
        "unacknowledged_mid_collection": unacknowledged_mid,
        "changes": [_serialize_change(r, counts_by_version) for r in rows],
    }


@router.get("/surveys/{survey_id}/form-changes")
def get_survey_form_changes(
    survey: ViewableSurvey,
    db: DbSession,
):
    """List detected Kobo form changes for a survey, newest first."""
    return _changes_payload(db, survey)


@router.post("/surveys/{survey_id}/form-changes/sync")
def sync_survey_form_and_history(
    survey: EditableSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Refresh the survey's stored Kobo form from KoboToolbox and backfill any
    unrecorded deployed form versions from Kobo's version history API.
    """
    if not survey.kobo_asset_id:
        raise HTTPException(status_code=400, detail="This survey is not linked to a Kobo project.")

    fetcher = _kobo_fetcher_for_survey(db, survey, current_user)
    try:
        asset = fetcher.get_asset_info(survey.kobo_asset_id)
    except Exception as exc:
        logger.warning("Could not read Kobo project %s: %s", survey.kobo_asset_id, exc)
        raise HTTPException(
            status_code=502,
            detail="Could not read this project from KoboToolbox. Try again in a moment.",
        ) from exc

    synced_count = sync_kobo_form_history(db, survey, fetcher, asset_info=asset)
    # Flush so any versions recorded from Kobo's deployment history are visible
    # to refresh_stored_form and won't be duplicated.
    db.flush()
    form_updated = refresh_stored_form(
        survey,
        lambda _uid: asset,
        db=db,
        source="manual_refresh",
    )
    if form_updated:
        # The checks read the form: what is stored is checked again with it.
        kobo_updates.update_soon(db, survey)
    db.commit()
    db.refresh(survey)

    payload = _changes_payload(db, survey)
    payload["form_updated"] = form_updated
    payload["synced_count"] = synced_count
    return payload


@router.post("/surveys/{survey_id}/form-changes/acknowledge")
def acknowledge_form_changes(
    survey: EditableSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """Mark all unacknowledged form changes for this survey as acknowledged."""
    now = datetime.utcnow()
    updated = (
        db.query(FormChange)
        .filter(
            FormChange.survey_id == survey.survey_id,
            FormChange.acknowledged_at.is_(None),
        )
        .update(
            {
                FormChange.acknowledged_at: now,
                FormChange.acknowledged_by: current_user.user_id,
            },
            synchronize_session=False,
        )
    )
    db.commit()
    return {"acknowledged": int(updated)}
