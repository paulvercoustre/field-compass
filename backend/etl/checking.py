"""
The checks on stored submissions: the one way a pull (etl/pipeline.py) and a
re-check without Kobo (services/rechecks.py) run them, so the two can't
diverge.

Which submissions are checked again is HFCEngine.needs_validation's call: the
ones never checked, checked under another fingerprint of the checks and
settings, or changed in Kobo since. What the AI review and the transcripts
found stays: only the checks' own findings are replaced.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from database.models import SubmissionCurrent, SurveyConfig
from etl.audio import is_transcription_issue
from etl.hfc_engine import HFCEngine
from services.review_queue import NEEDS_REVIEW, review_state

logger = logging.getLogger(__name__)


def _is_llm_qual_issue(issue: dict[str, Any]) -> bool:
    """Identify stored qualitative LLM issues in mixed issue lists."""
    metadata = issue.get("metadata", {}) or {}
    return bool(
        issue.get("check", "").startswith("qual_") or metadata.get("source") == "llm_qualitative_v1"
    )


def is_background_issue(issue: dict[str, Any]) -> bool:
    """Findings added after the checks (AI review, transcripts): kept when checking again."""
    return _is_llm_qual_issue(issue) or is_transcription_issue(issue)


def new_stats() -> dict[str, Any]:
    return {
        "validated": 0,
        "skipped": 0,
        "validation_reasons": {},
        "hfc_flagged": 0,
        # Checked here and now in the Submissions tab of that name.
        "needs_review": 0,
    }


class SubmissionChecks:
    """
    The checks of one survey, set up once for a pass over its submissions:
    the outlier limits drawn from what is stored, the custom checks read, and
    the fingerprint (``rule_hash``) a submission is checked under.
    """

    def __init__(
        self,
        db: Session,
        survey_config: SurveyConfig,
        *,
        fetch_live_form: Callable[[str], Any] | None = None,
        stats: dict[str, Any] | None = None,
    ):
        self.engine = HFCEngine(db, survey_config, fetch_live_form=fetch_live_form)
        # Outlier limits from every stored submission, the same for the whole pass.
        self.engine.precompute_outlier_statistics()
        # The custom checks, read once for the whole pass.
        self.engine.preload_rules()
        self.rule_hash = self.engine.compute_validation_hash()
        # Counted into the caller's stats when given (the pull's).
        self.stats = stats if stats is not None else new_stats()
        for key, value in new_stats().items():
            self.stats.setdefault(key, value)

    def check(self, submission: SubmissionCurrent, *, force: bool = False) -> bool:
        """
        Run the checks on the submission if it needs them (or ``force``):
        its findings, DK rate, status and fingerprint are updated, not
        committed. Returns whether it was checked.
        """
        engine = self.engine
        needs_check, reason = engine.needs_validation(submission, self.rule_hash)
        if force and not needs_check:
            needs_check, reason = True, "forced"
        if not needs_check:
            logger.debug("Skipping validation for submission %s: %s", submission._uuid, reason)
            self.stats["skipped"] += 1
            return False

        logger.info("Running validation for submission %s: %s", submission._uuid, reason)
        # Duration checks use the audit log (active_interview_time) or the
        # form's start/end, never Kobo's metadata timestamps.
        issues = engine.run_checks(
            submission_data=submission.submission_data,
            submission_uuid=submission._uuid,
        )

        dk_count, dk_eligible_count, dk_percentage = engine.compute_dk_metrics(
            submission.submission_data
        )
        submission.dk_count = dk_count
        submission.dk_eligible_count = dk_eligible_count
        submission.dk_percentage = (
            Decimal(str(round(dk_percentage, 2))) if dk_percentage is not None else None
        )

        # The checks' findings are replaced; the AI review's and the
        # transcripts' stay.
        existing_issues = submission.data_quality_issues or []
        background_issues = [issue for issue in existing_issues if is_background_issue(issue)]
        check_issues = [
            {
                "check": issue.check,
                "field": issue.field,
                "value": issue.value,
                "message": issue.message,
                "metadata": issue.metadata,
            }
            for issue in issues
        ]
        # A check left out because it was too slow hasn't cleared what it
        # flagged before: it looks again next time.
        skipped_rules = engine.skipped_rules
        waiting_issues = [
            issue
            for issue in existing_issues
            if (issue.get("metadata") or {}).get("rule_id") in skipped_rules
        ]
        submission.data_quality_issues = check_issues + waiting_issues + background_issues

        # The status from every stored finding, the AI's included, and Kobo's
        # validation status. None (On Hold) keeps the current one.
        new_status = engine.determine_qa_status(
            submission.data_quality_issues,
            kobo_validation_status=submission.kobo_validation_status,
        )
        if new_status is not None:
            submission.qa_status = new_status

        submission.last_validated_at = datetime.utcnow()
        submission.validation_rule_hash = None if skipped_rules else self.rule_hash

        # Checked since its edit in Kobo: not again until it is edited again.
        if submission.is_edited and reason == "submission_edited":
            submission.is_edited = False

        self.stats["validated"] += 1
        reasons = self.stats["validation_reasons"]
        reasons[reason] = reasons.get(reason, 0) + 1
        if submission.qa_status == "FLAGGED":
            self.stats["hfc_flagged"] += 1
        if review_state(submission) == NEEDS_REVIEW:
            self.stats["needs_review"] += 1
        return True
