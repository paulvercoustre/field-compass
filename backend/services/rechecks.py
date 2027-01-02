"""
Re-checks without Kobo: the checks run again on the submissions already
stored, seconds after the checks or the settings change.

The checks also run in every pull, but a change to them should not wait for
one: automatic updates may be off or stopped, the survey quiet for weeks, the
Kobo key refused. Saving a check or a setting calls ``request`` (through
``kobo_updates.update_soon``). A few seconds after the last save of a burst
(``DEBOUNCE``), the worker checks again the stored submissions the change
concerns: the pull's own rule (a submission checked under another fingerprint
of the checks and settings), with the pull's own code (etl/checking.py), so
what the AI review and the transcripts found stays.

A re-check is a run (kind "recheck"), shown in the survey's status line, and
the runs table holds one queued or running run per survey: one re-check at a
time, never beside a pull of the same survey. A re-check due meanwhile waits
for that run to end (``after_run``), or for beat's next minute
(``dispatch_due``), which also sends one whose task was lost.

A re-check that fails, or whose worker disappears (services/runs.py,
sweep_runs), is due again after a wait that grows with each failure in a row
(``RETRY_AFTER``); after too many it stays failed, and its run says why.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import event, exists, or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.models import RUN_ACTIVE, Run, SubmissionCurrent, SurveyConfig, UpdateSchedule
from services.job_queue import celery_app

if TYPE_CHECKING:
    from etl.checking import SubmissionChecks

logger = logging.getLogger(__name__)

# After the last save of a burst: toggling five checks is one re-check.
DEBOUNCE = timedelta(seconds=3)
# A task may wake a little before the time it was sent for.
_EARLY = timedelta(seconds=1)
# Due this long ago and not started: its task was lost, or found the survey busy.
OVERDUE = timedelta(seconds=30)
# By then a lost task has been sent again, by a beat that runs every minute, and has started.
_RECOVERED = OVERDUE + timedelta(seconds=90)
# How often a re-check says how far it got and looks for a stop: in
# submissions, and in time, so the sweep knows it is alive
# (services/runs.py, STALLED_PULL_SILENT).
_PROGRESS_EVERY = 25
_ALIVE_EVERY_SECONDS = 30
# A re-check that failed, or lost its worker, is tried again after these
# waits, one per failure in a row; after one more it stays failed, and its run
# says why. A save starts the count again (and a pull checks what is out of
# date itself). One someone stopped is not a failure: it is not tried again.
RETRY_AFTER = (
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=1),
    timedelta(hours=1),
)

# Surveys whose re-check is sent to the worker once the session commits.
_TO_SEND = "rechecks_to_send"


def _naive(value: datetime | None) -> datetime | None:
    """UTC without a zone: Postgres gives times with one, SQLite and utcnow() without."""
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


# --- Asking for one ------------------------------------------------------------------


def request(db: Session, survey: SurveyConfig, now: datetime | None = None) -> None:
    """
    The checks or settings of ``survey`` changed: check its stored submissions
    again a few seconds after the last change. Not committed: the re-check is
    sent to the worker once the caller commits, never for a save rolled back.
    """
    from services.kobo_updates import schedule_of

    now = now or datetime.utcnow()
    schedule = schedule_of(db, survey)
    schedule.recheck_at = now + DEBOUNCE
    schedule.recheck_failures = 0
    db.info.setdefault(_TO_SEND, set()).add(str(survey.survey_id))


def starting(db: Session, survey_ids: list[Any], now: datetime | None = None) -> bool:
    """Whether a re-check of one of these surveys is asked for and about to start."""
    now = now or datetime.utcnow()
    return bool(survey_ids) and bool(
        db.query(
            exists().where(
                UpdateSchedule.survey_id.in_(survey_ids),
                # Neither a retry hours away nor one that never started.
                UpdateSchedule.recheck_at.between(now - _RECOVERED, now + DEBOUNCE),
            )
        ).scalar()
    )


@event.listens_for(Session, "after_commit")
def _send_requested(session: Session) -> None:
    for survey_id in session.info.pop(_TO_SEND, ()):
        send(survey_id, DEBOUNCE)


@event.listens_for(Session, "after_rollback")
def _forget_requested(session: Session) -> None:
    session.info.pop(_TO_SEND, None)


def send(survey_id: UUID | str, delay: timedelta = timedelta(0)) -> None:
    """Hand the survey's re-check to the worker, to start after ``delay``."""
    try:
        recheck_task.apply_async(args=[str(survey_id)], countdown=max(0.0, delay.total_seconds()))
    except Exception as exc:  # noqa: BLE001 -- the broker is down: beat sends it later
        logger.warning("Could not hand the re-check of %s to the worker: %s", survey_id, exc)


def after_run(db: Session, survey_id: UUID) -> None:
    """A pull or a re-check of the survey ended: send the re-check due meanwhile."""
    db.expire_all()
    schedule = db.get(UpdateSchedule, survey_id)
    due = _naive(schedule.recheck_at) if schedule is not None else None
    if due is not None:
        send(survey_id, due - datetime.utcnow())


def _wait_text(wait: timedelta) -> str:
    minutes = round(wait.total_seconds() / 60)
    return f"{minutes} minutes" if minutes < 60 else "an hour"


def retry_later(
    db: Session, survey_id: UUID, claimed: datetime | None, now: datetime | None = None
) -> str:
    """
    A re-check of the survey failed, or lost its worker: due again after a
    wait that grows with each failure in a row, or not at all after too many.
    ``claimed`` is the time it was due when it started; another one there now
    is a save made meanwhile, which goes first, afresh. Returns what the
    failed run adds to say so. Not committed.
    """
    now = now or datetime.utcnow()
    schedule = db.get(UpdateSchedule, survey_id)
    if schedule is None:
        return ""
    pending = _naive(schedule.recheck_at)
    if pending is not None and pending != _naive(claimed):
        return " A change saved meanwhile is checked first."
    failures = (schedule.recheck_failures or 0) + 1
    schedule.recheck_failures = failures
    if failures > len(RETRY_AFTER):
        schedule.recheck_at = None
        logger.warning(
            "Re-check of %s failed %s times in a row: not tried again", survey_id, failures
        )
        return (
            f" Not tried again after {failures} failures in a row: the next change to the "
            "checks, or the next update from Kobo, checks the rest."
        )
    wait = RETRY_AFTER[failures - 1]
    schedule.recheck_at = now + wait
    return f" Next try in {_wait_text(wait)}."


def dispatch_due(now: datetime | None = None) -> int:
    """On beat: send the re-checks overdue on surveys with nothing running. Returns how many."""
    from services.database import SessionLocal

    now = now or datetime.utcnow()
    with SessionLocal() as db:
        busy = exists().where(Run.survey_id == UpdateSchedule.survey_id, Run.status.in_(RUN_ACTIVE))
        due = [
            survey_id
            for (survey_id,) in db.query(UpdateSchedule.survey_id)
            .filter(UpdateSchedule.recheck_at <= now - OVERDUE, ~busy)
            .limit(50)
        ]
    for survey_id in due:
        send(survey_id)
    return len(due)


# --- Running one ------------------------------------------------------------------------


def _out_of_date(rule_hash: str):
    """Submissions needs_validation may want checked: the SQL side of its rule."""
    return or_(
        SubmissionCurrent.last_validated_at.is_(None),
        SubmissionCurrent.validation_rule_hash.is_(None),
        SubmissionCurrent.validation_rule_hash != rule_hash,
        SubmissionCurrent.kobo_changed_at > SubmissionCurrent.last_validated_at,
    )


def run_recheck(survey_id: UUID | str, now: datetime | None = None) -> str:
    """
    The survey's re-check, if it is due: 'rechecked', 'stopped' or 'failed'
    when it ran; 'up_to_date', 'nothing', 'later', 'busy' or 'gone' when not.
    """
    from services.database import SessionLocal

    survey_uuid = survey_id if isinstance(survey_id, UUID) else UUID(str(survey_id))
    with SessionLocal() as db:
        outcome = recheck(db, survey_uuid, now)
        if outcome in ("rechecked", "stopped", "failed"):
            after_run(db, survey_uuid)
        return outcome


def recheck(db: Session, survey_id: UUID, now: datetime | None = None) -> str:
    """``run_recheck`` on this session."""
    from etl.checking import SubmissionChecks
    from services.runs import RECHECK, active_pull, heartbeat

    now = now or datetime.utcnow()
    schedule = db.get(UpdateSchedule, survey_id)
    survey = db.get(SurveyConfig, survey_id)
    if schedule is None or survey is None:
        return "gone"
    due = _naive(schedule.recheck_at)
    if due is None:
        return "nothing"
    if due - now > _EARLY:
        return "later"  # a later save moved it on: the task it sent comes then
    if active_pull(db, survey_id) is not None:
        return "busy"  # after_run sends it again when that run ends

    claimed = schedule.recheck_at
    # The checks as they are now: a save from here on moves recheck_at on, so
    # the claim below leaves it due, for its own pass.
    try:
        checks = SubmissionChecks(db, survey)
        ids = [
            kobo_id
            for (kobo_id,) in db.query(SubmissionCurrent._id)
            .filter(SubmissionCurrent.survey_id == survey_id, _out_of_date(checks.rule_hash))
            .order_by(SubmissionCurrent._id)
        ]
    except Exception as exc:  # noqa: BLE001 -- logged, shown and tried again by _failed
        return _failed(db, survey_id, None, claimed, exc)
    claim = (
        update(UpdateSchedule)
        .where(UpdateSchedule.survey_id == survey_id, UpdateSchedule.recheck_at == claimed)
        .values(recheck_at=None)
        .execution_options(synchronize_session=False)
    )
    if not ids:
        db.execute(claim)
        _succeeded(db, survey_id)
        db.commit()
        return "up_to_date"

    run = Run(
        survey_id=survey_id,
        kind=RECHECK,
        status="running",
        stage="checking",
        started_at=datetime.utcnow(),
        stats={"total": len(ids), "processed": 0},
    )
    heartbeat(run)
    db.add(run)
    db.execute(claim)
    try:
        db.commit()
    except IntegrityError:
        # A pull (or another re-check) started meanwhile: it sends this one when it ends.
        db.rollback()
        return "busy"

    try:
        return _check(db, run, survey_id, ids, checks)
    except Exception as exc:  # noqa: BLE001 -- logged, shown and tried again by _failed
        return _failed(db, survey_id, run.run_id, claimed, exc)


def _succeeded(db: Session, survey_id: UUID) -> None:
    """Failures in a row end with a re-check that ran through. Not committed."""
    db.query(UpdateSchedule).filter(UpdateSchedule.survey_id == survey_id).update(
        {UpdateSchedule.recheck_failures: 0}, synchronize_session=False
    )


def _failed(
    db: Session, survey_id: UUID, run_id: UUID | None, claimed: datetime | None, exc: Exception
) -> str:
    """The re-check failed: its run says why, and when it is tried again (retry_later)."""
    from services.runs import RECHECK, fail_run

    logger.error("Re-check of %s failed: %s", survey_id, exc, exc_info=True)
    db.rollback()
    note = retry_later(db, survey_id, claimed)
    run = db.get(Run, run_id) if run_id else None
    if run is None:
        # Failed before it started: a run all the same, to say why.
        run = Run(survey_id=survey_id, kind=RECHECK, started_at=datetime.utcnow(), stats={})
        db.add(run)
    elif run.status != "running":
        db.commit()
        return "failed"
    fail_run(db, run, f"The re-check failed: {exc}"[:400] + note)
    return "failed"


def _check(db: Session, run: Run, survey_id: UUID, ids: list[int], checks: SubmissionChecks) -> str:
    from services.runs import heartbeat, stop_requested, update_stats

    started = time.monotonic()
    alive = started
    errors = 0
    processed = len(ids)
    for index, kobo_id in enumerate(ids):
        if index and (
            index % _PROGRESS_EVERY == 0 or time.monotonic() - alive >= _ALIVE_EVERY_SECONDS
        ):
            if stop_requested(db, run.run_id):
                processed = index
                break
            update_stats(run, processed=index, **_counts(checks.stats, errors))
            heartbeat(run)
            db.commit()
            alive = time.monotonic()
        try:
            submission = db.get(SubmissionCurrent, (survey_id, kobo_id))
            if submission is not None:
                checks.check(submission)
            db.commit()
        except Exception as exc:  # one submission must not stop the rest
            logger.error("Re-check of submission %s failed: %s", kobo_id, exc, exc_info=True)
            db.rollback()
            errors += 1

    stopped = processed < len(ids)
    update_stats(
        run,
        processed=processed,
        duration_seconds=round(time.monotonic() - started, 2),
        **_counts(checks.stats, errors),
    )
    run.status = "stopped" if stopped else "finished"
    run.stage = "done"
    run.finished_at = datetime.utcnow()
    if not stopped:
        _succeeded(db, survey_id)
    db.commit()
    logger.info("Re-check of %s: %s", survey_id, run.stats)
    return "stopped" if stopped else "rechecked"


def _counts(stats: dict[str, Any], errors: int) -> dict[str, Any]:
    return {
        "validated": stats["validated"],
        "skipped": stats["skipped"],
        "validation_reasons": dict(stats["validation_reasons"]),
        "hfc_flagged": stats["hfc_flagged"],
        "needs_review": stats["needs_review"],
        "errors": errors,
    }


# --- Tasks --------------------------------------------------------------------------------


# Not acks_late: a task lost with its worker is sent again by beat (dispatch_due).
@celery_app.task(name="services.rechecks.recheck_task", acks_late=False)
def recheck_task(survey_id: str) -> str:
    return run_recheck(survey_id)


@celery_app.task(name="services.rechecks.dispatch_rechecks_task")
def dispatch_rechecks_task() -> int:
    """On beat, every minute: the re-checks whose task was lost or found the survey busy."""
    return dispatch_due()
