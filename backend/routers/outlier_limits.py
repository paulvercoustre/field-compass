"""
The limits of the outlier check on each question, for the settings page
(services/outlier_limits.py). Saves nothing: it takes the settings as they
are on the page, so they can be seen before they are saved.

A plain ``def``: it reads the stored submissions, and FastAPI runs ``def``
endpoints in a thread pool.
"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from services import outlier_limits
from services.database import DbSession
from services.permissions import ViewableSurvey

router = APIRouter()


class OutlierSettings(BaseModel):
    outlier_variables: list[str] = Field(..., min_length=1, max_length=500)
    outlier_method: Literal["auto", "iqr", "mad", "zscore"] = "auto"
    outlier_threshold: float = Field(3, gt=0, le=100)
    outlier_log_transform_variables: list[str] = Field(default_factory=list, max_length=500)


@router.post("/surveys/{survey_id}/outlier-limits")
def get_outlier_limits(payload: OutlierSettings, survey: ViewableSurvey, db: DbSession):
    """Each question's limits under these settings, and how many submissions they flag."""
    return outlier_limits.preview(db, survey, payload.model_dump())
