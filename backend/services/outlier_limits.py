"""
What the outlier check would do on each question, for the settings page: the
limits its answers give under these settings, saved or not, how many of the
stored submissions are outside them, and how many are flagged in all.
"""

from __future__ import annotations

import copy
import time
from collections import Counter
from typing import Any

from sqlalchemy.orm import Session

from database.models import SubmissionCurrent, SurveyConfig
from etl.hfc_engine import EARLY_OUTLIER_ANSWERS, HFCEngine

# As suggested checks and "Test on my data": the newest 20,000 submissions,
# and 8 seconds of counting.
MAX_ROWS = 20_000
DEADLINE_SECONDS = 8.0


def preview(db: Session, survey: SurveyConfig, settings: dict[str, Any]) -> dict[str, Any]:
    """``settings``: the quality_checks keys of the outlier check, laid over the survey's."""
    config = copy.deepcopy(survey.config_data or {})
    stored = config.get("quality_checks")
    config["quality_checks"] = {
        **(stored if isinstance(stored, dict) else {}),
        **settings,
        "flag_outliers": True,
    }
    shadow = SurveyConfig(
        survey_id=survey.survey_id,
        survey_name=survey.survey_name,
        kobo_asset_id=survey.kobo_asset_id,
        config_data=config,
    )
    rows = (
        db.query(SubmissionCurrent.submission_data, SubmissionCurrent.kobo_validation_status)
        .filter(SubmissionCurrent.survey_id == survey.survey_id)
        .order_by(SubmissionCurrent._submission_time.desc(), SubmissionCurrent._id.desc())
        .limit(MAX_ROWS + 1)
        .all()
    )
    truncated = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    engine = HFCEngine(db, shadow)
    # The baseline a pull uses: all but Not Approved, oldest first.
    engine.precompute_outlier_statistics(
        data or {} for data, status in reversed(rows) if status != "Not Approved"
    )

    flagged: Counter[str] = Counter()
    deadline = time.monotonic() + DEADLINE_SECONDS
    checked = submissions_flagged = 0
    for data, _ in rows:
        if checked and time.monotonic() > deadline:
            truncated = True
            break
        checked += 1
        outliers = engine.outliers_in(data or {})
        flagged.update(outliers)
        submissions_flagged += bool(outliers)

    questions = []
    for name in settings["outlier_variables"]:
        limits = engine.outlier_limits(name)
        smallest = engine.smallest_answer(name)
        questions.append(
            {
                "name": name,
                # None: nothing can be flagged on that side. A limit under zero
                # says nothing about answers that are all zero or more.
                "lower": None
                if limits is None or (limits.lower <= 0 and smallest is not None and smallest >= 0)
                else limits.lower,
                "upper": None if limits is None else limits.upper,
                # 0 is never flagged, though it may be under the lower limit.
                "zero_allowed": limits is not None and limits.long_tailed,
                "flagged": flagged[name],
                # From too few answers to have settled.
                "early": limits is not None
                and engine.outlier_answers(name) < EARLY_OUTLIER_ANSWERS,
                # Why there are no limits: "few_answers" or "same_answers".
                "no_limits": None
                if limits is not None
                else ("few_answers" if smallest is None else "same_answers"),
            }
        )
    return {
        "questions": questions,
        "submissions": checked,
        "submissions_flagged": submissions_flagged,
        "truncated": truncated,
    }
