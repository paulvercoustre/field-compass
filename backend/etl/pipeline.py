"""
ETL Pipeline
Main orchestrator for fetching, merging, and validating submissions.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from database.models import Run, SubmissionCurrent, SurveyConfig
from etl.audit_processor import download_and_process_audit
from etl.checking import SubmissionChecks
from etl.data_merger import merge_submission, parse_kobo_submission
from etl.kobo_fetcher import KoboFetcher
from services.ai_review_queue import AIReviewQueuer
from services.kobo_form import refresh_stored_form
from services.transcription_queue import TranscriptionQueuer
from services.translation_queue import TranslationQueuer

logger = logging.getLogger(__name__)

# How often (in submissions) a pull reports its progress and checks whether
# someone asked it to stop; and at least this often in time, so the sweep
# knows it is alive (services/runs.py, STALLED_PULL_SILENT).
_PROGRESS_EVERY = 25
_ALIVE_EVERY_SECONDS = 60


def _read_audit(parsed: dict[str, Any], fetcher: KoboFetcher) -> dict[str, Any] | None:
    """
    The submission's audit log, downloaded once and read: its interview times
    go into the answers, where the duration checks read them.
    """
    submission_uuid = parsed["_uuid"]
    audit_url = parsed.get("audit_url")
    if not audit_url:
        logger.debug(f"No audit URL found for submission {submission_uuid}")
        return None
    logger.info(f"Processing audit log for {submission_uuid}: {audit_url}")
    try:
        audit_metrics = download_and_process_audit(
            audit_url=audit_url, uuid=submission_uuid, fetcher=fetcher
        )
    except Exception as e:  # noqa: BLE001 -- one bad audit log must not stop the pull
        logger.warning(f"Failed to process audit log for {submission_uuid}: {e}")
        return None
    if audit_metrics:
        parsed["submission_data"]["active_interview_time"] = audit_metrics.get(
            "active_interview_time"
        )
        parsed["submission_data"]["total_duration"] = audit_metrics.get("total_duration")
        logger.debug(
            f"Added audit metrics for {submission_uuid}: active_time={audit_metrics.get('active_interview_time')} min, total_duration={audit_metrics.get('total_duration')} min"
        )
    return audit_metrics


def _keep_question_seconds(
    submission: SubmissionCurrent, audit_metrics: dict[str, Any] | None
) -> None:
    """
    Seconds on each question, for Data quality's By question. Read again on
    every pull from the audit log kept on disk, so one pulled before gets them.
    """
    seconds = (audit_metrics or {}).get("question_seconds") or None
    if seconds and submission.question_seconds != seconds:
        submission.question_seconds = seconds


@dataclass(frozen=True)
class PipelineTasks:
    """
    The Celery tasks a pull sends its background jobs to. ``None`` is the real
    task, loaded when first needed; tests pass a stand-in with ``apply_async``.
    """

    ai_review: Any = None
    transcription: Any = None
    translation: Any = None


class ETLPipeline:
    """Main ETL pipeline orchestrator."""

    def __init__(
        self,
        db: Session,
        kobo_fetcher: KoboFetcher | None = None,
        kobo_api_token: str | None = None,
        kobo_api_url: str | None = None,
        run: Run | None = None,
        started_by_user_id: UUID | None = None,
        tasks: PipelineTasks | None = None,
        automatic: bool = False,
    ):
        """
        Initialize ETL pipeline.

        Args:
            db: Database session
            kobo_fetcher: Optional KoboFetcher instance
            kobo_api_token: Kobo API token (required if kobo_fetcher not provided)
            kobo_api_url: Optional Kobo API URL (defaults to kf.kobotoolbox.org)
            tasks: Where background jobs are sent (the Celery tasks by default)
            automatic: An automatic update (services/kobo_updates.py): AI
                reviews, transcriptions and translations run for new and
                changed answers only; doing everything again, what someone
                stopped and failures less than a day old wait for a refresh

        Raises:
            ValueError: If neither kobo_fetcher nor kobo_api_token is provided
        """
        self.db = db
        # The run this pull reports to, when started from the app.
        self.run = run
        self.started_by_user_id = started_by_user_id
        self.tasks = tasks or PipelineTasks()
        self.automatic = automatic
        self._alive_at = datetime.utcnow()
        self.kobo_api_token = kobo_api_token
        self.kobo_api_url = kobo_api_url or "https://kf.kobotoolbox.org/api/v2"

        if kobo_fetcher:
            self.kobo_fetcher = kobo_fetcher
        elif kobo_api_token:
            # Create fetcher from provided token
            self.kobo_fetcher = KoboFetcher(api_token=kobo_api_token, api_url=self.kobo_api_url)
        else:
            raise ValueError(
                "Kobo API token is required. Please configure your API key in user settings."
            )

    def run_pipeline(
        self,
        survey_id: str,
        limit: int | None = None,
        start_date: datetime | None = None,
        force_validation: bool = False,
    ) -> dict[str, Any]:
        """
        Run the complete ETL pipeline for a survey.

        Args:
            survey_id: UUID of the survey configuration
            limit: Maximum number of submissions to process (optional)
            start_date: Only process submissions after this date (optional)
            force_validation: Force revalidation of all submissions (default: False)
                            If False, uses incremental validation (only new/edited/rule-changed)

        Returns:
            Dictionary with pipeline statistics
        """
        # Get survey configuration
        try:
            survey_uuid = UUID(survey_id)
        except ValueError:
            raise ValueError(f"Invalid survey_id format: {survey_id}") from None

        survey_config = (
            self.db.query(SurveyConfig).filter(SurveyConfig.survey_id == survey_uuid).first()
        )

        if not survey_config:
            raise ValueError(f"Survey configuration not found: {survey_id}")

        if not survey_config.kobo_asset_id:
            raise ValueError(f"Survey {survey_id} does not have a kobo_asset_id configured")

        logger.info(
            f"Starting ETL pipeline for survey: {survey_config.survey_name} (ID: {survey_id})"
        )

        stats = {
            "fetched": 0,
            "created": 0,
            "updated": 0,
            "edited": 0,
            "hfc_flagged": 0,
            # Checked in this pull and now in the Submissions tab of that name.
            "needs_review": 0,
            "validated": 0,  # NEW: Count of submissions validated
            "skipped": 0,  # NEW: Count of submissions skipped
            "validation_reasons": {},  # NEW: Reasons for validation
            "llm_queued": 0,
            "llm_skipped": 0,
            "llm_paused": 0,
            "llm_not_run_allowance": 0,
            "llm_waiting": 0,
            "transcripts_queued": 0,
            "transcripts_skipped": 0,
            "transcripts_failed": 0,
            "transcripts_paused": 0,
            "errors": 0,
            "start_time": datetime.utcnow(),
        }
        run_id = self.run.run_id if self.run is not None else None

        try:
            # Step 1: Fetch submissions from Kobo
            logger.info("Step 1: Fetching submissions from KoboToolbox...")
            # What was stored after this moment was decided here meanwhile:
            # Kobo's copy, read from now on, may not show it yet.
            fetched_at = datetime.utcnow()
            kobo_submissions = self.kobo_fetcher.get_asset_submissions(
                asset_uid=survey_config.kobo_asset_id,
                start=start_date,
                limit=limit,
                on_page=lambda _count: self._report(),
            )
            stats["fetched"] = len(kobo_submissions)
            ids = [sub["_id"] for sub in kobo_submissions if isinstance(sub.get("_id"), int)]
            # The newest one, for an automatic update's next look (services/kobo_updates.py).
            stats["latest_id"] = max(ids) if ids else None
            logger.info(f"Fetched {stats['fetched']} submissions from Kobo")
            self._report(stage="checking", fetched=stats["fetched"], processed=0)

            # The stored form follows the one in Kobo, so a submission's answers
            # read as the respondent saw them, and the checks use today's skip
            # logic. A form Kobo can't give stays as it was.
            project: dict[str, Any] = {}

            def read_project(asset_uid: str) -> dict[str, Any]:
                project.update(self.kobo_fetcher.get_asset_info(asset_uid) or {})
                return project

            if refresh_stored_form(survey_config, read_project, db=self.db, source="pull"):
                logger.info("The form changed in Kobo; stored the new version")
                self.db.commit()

            # Step 2: The checks, set up once for the whole pull, the way a
            # re-check without Kobo runs them too (etl/checking.py).
            checks = SubmissionChecks(
                self.db,
                survey_config,
                fetch_live_form=self.kobo_fetcher.get_asset_info,
                stats=stats,
            )
            hfc_engine = checks.engine
            logger.info(f"Current validation rule hash: {checks.rule_hash}")
            # AI reviews and transcriptions: decided per submission, sent
            # after each commit so a worker never sees a row before it is pending.
            ai_reviews = AIReviewQueuer(
                self.db, survey_config, hfc_engine, run_id=run_id, automatic=self.automatic
            )
            transcriptions = TranscriptionQueuer(
                self.db,
                survey_config,
                run_id=run_id,
                user_id=self.started_by_user_id,
                automatic=self.automatic,
            )
            # Typed answers and transcripts already made (or taken from Kobo)
            # are translated here, or Kobo's translations taken; new
            # transcripts as soon as each is made.
            translations = TranslationQueuer(
                self.db,
                survey_config,
                run_id=run_id,
                user_id=self.started_by_user_id,
                automatic=self.automatic,
            )

            # Step 3: Process each submission
            logger.info("Step 2: Processing submissions...")
            for index, kobo_sub in enumerate(kobo_submissions):
                if index and (
                    index % _PROGRESS_EVERY == 0
                    or (datetime.utcnow() - self._alive_at).total_seconds() >= _ALIVE_EVERY_SECONDS
                ):
                    if self._stop_requested():
                        logger.info("Pull %s stopped after %s submissions", run_id, index)
                        stats["stopped_after"] = index
                        break
                    self._report(processed=index)
                try:
                    # Parse submission
                    parsed = parse_kobo_submission(kobo_sub)
                    submission_uuid = parsed["_uuid"]
                    parsed["_id"]
                    audit_metrics = _read_audit(parsed, self.kobo_fetcher)

                    # Merge submission (upsert with edit detection)
                    submission, history, is_new = merge_submission(
                        self.db,
                        parsed,
                        survey_id,
                        kobo_asset_id=survey_config.kobo_asset_id,
                        kobo_data=kobo_sub,  # Pass raw Kobo data for deprecatedID detection
                        kobo_api_url=survey_config.kobo_api_url,
                        fetched_at=fetched_at,
                    )

                    _keep_question_seconds(submission, audit_metrics)

                    if is_new:
                        stats["created"] += 1
                    elif history:
                        stats["edited"] += 1
                        stats["updated"] += 1
                    else:
                        stats["updated"] += 1

                    # The checks, where they need to run (or everywhere, forced)
                    checks.check(submission, force=force_validation)

                    # Transcribe new recordings first: an AI review that reads a
                    # transcript waits for it.
                    transcript_rows = transcriptions.consider(submission)
                    if transcript_rows:
                        self.db.flush()
                        transcriptions.queue(transcript_rows)
                    translation_rows = translations.consider_submission(submission)
                    if translation_rows:
                        self.db.flush()
                        translations.queue(translation_rows)

                    # Queue the AI review (independent from deterministic checks)
                    llm_outcome = ai_reviews.consider(submission)
                    logger.debug("AI review for submission %s: %s", submission_uuid, llm_outcome)

                    self.db.commit()
                    ai_reviews.dispatch(self.tasks.ai_review)
                    transcriptions.dispatch(self.tasks.transcription)
                    translations.dispatch(self.tasks.translation)

                except Exception as e:
                    logger.error(f"Error processing submission: {e}", exc_info=True)
                    stats["errors"] += 1
                    self.db.rollback()
                    continue

            for key, value in {
                **ai_reviews.stats,
                **transcriptions.stats,
                **translations.stats,
            }.items():
                stats[key] = stats.get(key, 0) + value

            # Backfill Kobo's deployed form version history now that submissions
            # are stored, so historical mid-collection edits show accurate counts.
            try:
                from services.form_changes import sync_kobo_form_history

                synced_changes = sync_kobo_form_history(
                    self.db, survey_config, self.kobo_fetcher, asset_info=project or None
                )
                self.db.commit()
                if synced_changes:
                    logger.info(
                        "Synced %d historical Kobo form change(s) for survey %s",
                        synced_changes,
                        survey_config.survey_id,
                    )
            except Exception as exc:  # noqa: BLE001 -- history sync must not fail a pull
                logger.warning("Could not sync Kobo form history: %s", exc)
                self.db.rollback()

            stats["end_time"] = datetime.utcnow()
            stats["duration_seconds"] = (stats["end_time"] - stats["start_time"]).total_seconds()

            logger.info(f"ETL pipeline completed. Stats: {stats}")

        except Exception as e:
            logger.error(f"ETL pipeline failed: {e}", exc_info=True)
            stats["errors"] += 1
            stats["end_time"] = datetime.utcnow()
            raise

        return stats

    def _report(self, **values: Any) -> None:
        """Tell the run how far the pull has got, and that it is alive."""
        self._alive_at = datetime.utcnow()
        if self.run is None:
            return
        from services.runs import heartbeat, update_stats

        stage = values.pop("stage", None)
        if stage:
            self.run.stage = stage
        update_stats(self.run, **values)
        heartbeat(self.run)
        self.db.commit()

    def _stop_requested(self) -> bool:
        if self.run is None:
            return False
        from services.runs import stop_requested

        return stop_requested(self.db, self.run.run_id)
