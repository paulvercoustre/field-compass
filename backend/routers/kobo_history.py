"""
Importing Kobo's version history of a survey's transcripts and translations.

Kobo keeps every transcript and translation saved for an answer; a pull
reads only the current ones. This reads each submission's history once, in
the background, so earlier versions show in Field Compass and translations
made from an earlier transcript are told apart. See
docs/specs/version-history.md.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

from etl.audio import audio_questions
from services.auth import CurrentUser
from services.database import DbSession
from services.kobo_history import active_import, import_kobo_history_task
from services.permissions import OwnedSurvey
from services.runs import KOBO_HISTORY, run_summary, start_background_run

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/surveys/{survey_id}/kobo-history/import", status_code=202)
def import_history_from_kobo(survey: OwnedSurvey, db: DbSession, current_user: CurrentUser):
    """
    Read every transcript and translation Kobo has saved for the survey's
    audio answers (owner). Writes nothing to Kobo and translates nothing.
    """
    if not survey.kobo_asset_id:
        raise HTTPException(status_code=400, detail="This survey is not linked to a Kobo project.")
    if not audio_questions(survey.config_data):
        raise HTTPException(status_code=400, detail="This form has no audio questions.")
    running = active_import(db, survey.survey_id)
    if running is not None:
        raise HTTPException(
            status_code=409, detail="Kobo's history is already being imported for this survey."
        )
    run = start_background_run(
        db,
        survey,
        KOBO_HISTORY,
        current_user,
        stats={"history_total": 0, "history_checked": 0},
    )
    db.commit()
    try:
        import_kobo_history_task.apply_async(args=[str(run.run_id)])
    except Exception as error:  # noqa: BLE001 -- broker down: the run says so
        logger.error("Could not queue the Kobo history import: %s", error)
        run.status = "failed"
        run.stage = "done"
        run.error = "The import could not start: the background worker is not running."
        db.commit()
    db.refresh(run)
    return run_summary(db, run, survey)
