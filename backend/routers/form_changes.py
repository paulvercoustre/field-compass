"""
Form change log API endpoints.

Lets survey viewers inspect detected Kobo form changes (questions added,
removed, or modified, choice list changes, and affected checks) and lets
editors/owners acknowledge changes to dismiss the mid-collection alert banner.
"""

from datetime import datetime

from fastapi import APIRouter

from database.models import FormChange
from services.auth import CurrentUser
from services.database import DbSession
from services.form_changes import list_form_changes
from services.permissions import EditableSurvey, ViewableSurvey

router = APIRouter()


def _serialize_change(row: FormChange) -> dict:
    return {
        "change_id": row.change_id,
        "detected_at": row.detected_at.isoformat() if row.detected_at else None,
        "source": row.source,
        "kobo_version_id": row.kobo_version_id,
        "previous_version_id": row.previous_version_id,
        "submissions_before": row.submissions_before,
        "mid_collection": row.submissions_before > 0,
        "summary": row.summary or {},
        "changes": row.changes or [],
        "affected_checks": row.affected_checks or [],
        "acknowledged_at": row.acknowledged_at.isoformat() if row.acknowledged_at else None,
    }


@router.get("/surveys/{survey_id}/form-changes")
def get_survey_form_changes(
    survey: ViewableSurvey,
    db: DbSession,
):
    """List detected Kobo form changes for a survey, newest first."""
    rows = list_form_changes(db, survey.survey_id)
    unacknowledged = sum(1 for r in rows if r.acknowledged_at is None)
    unacknowledged_mid = sum(
        1 for r in rows if r.acknowledged_at is None and r.submissions_before > 0
    )
    kobo_tool = (survey.config_data or {}).get("kobo_tool") or {}
    return {
        "survey_id": str(survey.survey_id),
        "current_version_id": kobo_tool.get("version_id"),
        "unacknowledged_count": unacknowledged,
        "unacknowledged_mid_collection": unacknowledged_mid,
        "changes": [_serialize_change(r) for r in rows],
    }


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
