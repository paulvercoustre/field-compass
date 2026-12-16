"""
Automatic updates from Kobo: Field Compass reads each survey's new
submissions by itself, so nobody has to know there is a button to press.

How often depends on whether data is still coming in:

- **Active** (a new or edited submission in the last 3 days, or a survey made
  in that time): every submission is read every hour, a pull like the one the
  refresh button starts. A survey whose pull takes long is read less often, so
  it never keeps the worker busy more than a twelfth of the time.
- **Quiet** (nothing new for 3 to 30 days): every hour, one small request asks
  Kobo how many submissions it has and which is the newest; a full pull runs
  when that changed, and once a day anyway, for edits and decisions made in
  Kobo.
- **Dormant** (nothing new for 30 days): a full pull once a day. A pull of
  unchanged submissions checks none of them again, so it costs little, and
  edits and decisions made in Kobo show up within a day.

A survey whose checks or settings change has the submissions already in
checked again seconds after the last change, without Kobo (``update_soon``,
services/rechecks.py): with automatic updates off or stopped too.

One update at a time across the server: Celery beat (``dispatch_updates_task``,
every minute) hands the most overdue survey to the worker, and each update
hands over the next one when it ends. Two beats, or a lost task, are harmless:
the claim is a row update under a lock, and a claim left by a task that died
lapses after ``CLAIM_LEASE``.

An update uses the survey owner's Kobo key, notifies nobody, and runs less AI
work than a pull someone asks for (see ``automatic`` in etl/pipeline.py). When
it fails it tries again later, waiting longer each time. It stops, and tells
the owner once (in the app and by email), when retrying can't help: no key,
a key Kobo refuses twice, a project Kobo can't find twice, or a week of
failures. It starts again when the owner adds a key, refreshes the survey
themself, or turns updates off and on.
"""

from __future__ import annotations

import logging
import random
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from database.models import RUN_ACTIVE, Run, SurveyConfig, UpdateSchedule, User
from services.job_queue import celery_app
from services.notifications import PAUSED, notify
from settings import get_settings

logger = logging.getLogger(__name__)

# How long since the last new or edited submission, for each pace.
ACTIVE_FOR = timedelta(days=3)
DORMANT_AFTER = timedelta(days=30)

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
# A quiet or dormant survey is still read in full this often: edits and
# decisions made in Kobo don't change the count the hourly look reads.
FULL_PULL_EVERY = DAY
# An active survey's pulls take at most a twelfth of the time between them.
PULL_TIME_SHARE = 12
# Spreads surveys that fell due together.
JITTER = timedelta(minutes=5)
# After the project changes or updates start again: soon, after the last of a burst of edits.
SOON = timedelta(minutes=2)
# A claim whose task never started (or died before a pull) lapses after this.
CLAIM_LEASE = timedelta(minutes=15)

# Why updates stopped, or why one try failed.
NO_KEY = "no_key"
KOBO_AUTH = "kobo_auth"
OTHER_SERVER = "other_server"
NOT_FOUND = "not_found"
UNAVAILABLE = "unavailable"
ERROR = "error"
# Causes only the owner's own key can fix: a refresh by someone else, with
# their own key, says nothing about the owner's.
OWNER_KEY_CAUSES = (NO_KEY, KOBO_AUTH, OTHER_SERVER)
# Stop at the first failure (retrying gives the same answer), or at the second
# (a refused key can be Kobo having a bad minute).
STOP_AT_ONCE = (NO_KEY, OTHER_SERVER)
STOP_AT_SECOND = (KOBO_AUTH, NOT_FOUND)
# Anything else: tell the owner after this many tries in a row (about a day
# and a half), and stop after this many (about a week).
WARN_AFTER_FAILURES = 6
STOP_AFTER_FAILURES = 12

ACTIVE = "active"
QUIET = "quiet"
DORMANT = "dormant"


def enabled_on_server() -> bool:
    return get_settings().auto_updates


def _naive(value: datetime | None) -> datetime | None:
    """UTC without a zone: Postgres gives times with one, SQLite and utcnow() without."""
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def retry_delay(failures: int) -> timedelta:
    """How long to wait after ``failures`` tries in a row went wrong: 1 h, 2 h, 4 h … a day."""
    return min(HOUR * 2 ** max(0, failures - 1), DAY)


# --- The schedule ---------------------------------------------------------------


def schedule_of(db: Session, survey: SurveyConfig) -> UpdateSchedule:
    """The survey's schedule, made when missing (a survey from before this). Not committed."""
    schedule = db.get(UpdateSchedule, survey.survey_id)
    if schedule is None:
        schedule = UpdateSchedule(
            survey_id=survey.survey_id,
            enabled=True,
            failures=0,
            pull_due=False,
            last_new_at=_naive(survey.created_at) or datetime.utcnow(),
        )
        db.add(schedule)
        db.flush()
    return schedule


def pace(schedule: UpdateSchedule, now: datetime) -> str:
    since = now - (_naive(schedule.last_new_at) or now)
    if since <= ACTIVE_FOR:
        return ACTIVE
    if since <= DORMANT_AFTER:
        return QUIET
    return DORMANT


def plan_next(
    schedule: UpdateSchedule, now: datetime, pull_seconds: float | None = None
) -> datetime:
    """When to look again, after a successful look at ``now``."""
    current = pace(schedule, now)
    if current == ACTIVE:
        wait = max(HOUR, timedelta(seconds=(pull_seconds or 0) * PULL_TIME_SHARE))
    elif current == QUIET:
        wait = HOUR
    else:
        wait = DAY
    return now + wait + timedelta(seconds=random.uniform(0, JITTER.total_seconds()))


def going(schedule: UpdateSchedule) -> bool:
    return schedule.enabled and schedule.stopped_reason is None


def _resume(schedule: UpdateSchedule, now: datetime, delay: timedelta = SOON) -> None:
    schedule.stopped_reason = None
    schedule.stopped_at = None
    schedule.failures = 0
    schedule.last_error = None
    schedule.pull_due = True
    schedule.next_at = now + delay


def update_soon(db: Session, survey: SurveyConfig, now: datetime | None = None) -> None:
    """
    The checks or settings changed: the submissions already in are checked
    again a few seconds after the last change, without Kobo, whether
    automatic updates go on or not (services/rechecks.py). Not committed: the
    re-check starts once the caller commits.
    """
    from services import rechecks

    rechecks.request(db, survey, now)


def project_changed(db: Session, survey: SurveyConfig) -> None:
    """The survey now reads another Kobo project: read it soon, in full, as new. Not committed."""
    now = datetime.utcnow()
    schedule = schedule_of(db, survey)
    schedule.kobo_count = None
    schedule.kobo_latest_id = None
    schedule.last_new_at = now
    schedule.pull_due = True
    if going(schedule):
        schedule.next_at = now + SOON


def start_first_pull(db: Session, survey: SurveyConfig, user: User) -> Run | None:
    """
    A survey was just made: pull it now, as its owner, so its submissions are
    there when they open it. Without a key or a worker, the schedule does it
    in a couple of minutes instead. Not where automatic updates are off on the
    server (``AUTO_UPDATES_ENABLED``, and in development): there the survey
    waits for a refresh, as it always did. Returns the run, or None. Committed.
    """
    from services.auth import get_user_kobo_token
    from services.kobo_servers import on_survey_server
    from services.pull_worker import run_pull_task
    from services.runs import RunAlreadyActive, start_pull

    now = datetime.utcnow()
    schedule = schedule_of(db, survey)
    schedule.last_new_at = now
    schedule.pull_due = True
    schedule.next_at = now + SOON
    db.commit()
    if not enabled_on_server():
        return None
    if not survey.kobo_asset_id or not get_user_kobo_token(user):
        return None
    if not on_survey_server(survey, user):
        return None
    try:
        run = start_pull(db, survey, user)
    except RunAlreadyActive:
        return None
    try:
        result = run_pull_task.apply_async(
            kwargs={"run_id": str(run.run_id), "options": {}}, task_id=str(run.run_id)
        )
    except Exception as exc:  # noqa: BLE001 -- the worker is down: the schedule pulls it later
        logger.warning("Could not start the first pull of %s: %s", survey.survey_id, exc)
        db.delete(run)
        db.commit()
        return None
    run.task_id = result.id
    db.commit()
    return run


def set_enabled(db: Session, survey: SurveyConfig, enabled: bool) -> UpdateSchedule:
    """The owner's switch. Turning it on starts again from a clean slate. Not committed."""
    schedule = schedule_of(db, survey)
    schedule.enabled = enabled
    if enabled:
        _resume(schedule, datetime.utcnow(), delay=timedelta(0))
    return schedule


def resume_for_owner(db: Session, user: User) -> int:
    """The owner saved a Kobo key: their surveys whose updates stopped start again. Not committed."""
    now = datetime.utcnow()
    stopped = (
        db.query(UpdateSchedule)
        .join(SurveyConfig, SurveyConfig.survey_id == UpdateSchedule.survey_id)
        .filter(SurveyConfig.user_id == user.user_id, UpdateSchedule.stopped_reason.isnot(None))
        .all()
    )
    for schedule in stopped:
        _resume(schedule, now)
    return len(stopped)


def note_pull(db: Session, run: Run, stats: dict[str, Any], options: dict[str, Any]) -> None:
    """
    A pull stored its submissions, whoever started it: Kobo was read, and the
    next automatic update is an interval from now. A refresh by the owner
    (or, for causes that aren't the owner's key, by anyone) starts stopped
    updates again. Committed.
    """
    survey = db.get(SurveyConfig, run.survey_id)
    if survey is None:
        return
    now = datetime.utcnow()
    schedule = schedule_of(db, survey)
    read_at = _naive(run.started_at) or now
    schedule.checked_at = read_at
    whole = not options.get("limit") and not options.get("start_date")
    if whole and not stats.get("stopped_after"):
        schedule.pulled_at = read_at
        schedule.kobo_count = stats.get("fetched")
        schedule.kobo_latest_id = stats.get("latest_id")
        schedule.pull_due = False
    if stats.get("created") or stats.get("edited"):
        schedule.last_new_at = now
    if schedule.stopped_reason and (
        schedule.stopped_reason not in OWNER_KEY_CAUSES or run.started_by_user_id == survey.user_id
    ):
        _resume(schedule, now)
    schedule.failures = 0
    schedule.last_error = None
    if going(schedule) and (schedule.next_at is not None or not run.automatic):
        schedule.next_at = plan_next(schedule, now, stats.get("duration_seconds"))
    db.commit()


# --- Claiming the next update -----------------------------------------------------


def _lock(db: Session) -> None:
    """One claimer at a time until the transaction ends: two beats claim one survey, not two."""
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext('kobo-updates'))"))


def _busy(db: Session, now: datetime) -> bool:
    """An update is handed out and not finished: a fresh claim, or an automatic pull under way."""
    claimed = (
        db.query(UpdateSchedule.survey_id)
        .filter(UpdateSchedule.claimed_at >= now - CLAIM_LEASE)
        .first()
    )
    if claimed is not None:
        return True
    return (
        db.query(Run.run_id).filter(Run.automatic.is_(True), Run.status.in_(RUN_ACTIVE)).first()
        is not None
    )


def claim_next(db: Session, now: datetime | None = None) -> UUID | None:
    """
    Claim the most overdue survey, unless an update is already under way.
    Counts the try as failed until it says otherwise, and plans the retry, so
    a task that dies is tried again later, not at once. Committed.
    """
    now = now or datetime.utcnow()
    _lock(db)
    if _busy(db, now):
        db.commit()
        return None
    schedule = (
        db.query(UpdateSchedule)
        .join(SurveyConfig, SurveyConfig.survey_id == UpdateSchedule.survey_id)
        .filter(
            UpdateSchedule.enabled.is_(True),
            UpdateSchedule.stopped_reason.is_(None),
            UpdateSchedule.next_at <= now,
            or_(
                UpdateSchedule.claimed_at.is_(None),
                UpdateSchedule.claimed_at < now - CLAIM_LEASE,
            ),
            SurveyConfig.kobo_asset_id.isnot(None),
            SurveyConfig.user_id.isnot(None),
        )
        .order_by(UpdateSchedule.next_at)
        .first()
    )
    if schedule is None:
        db.commit()
        return None
    schedule.claimed_at = now
    schedule.failures = (schedule.failures or 0) + 1
    schedule.next_at = now + retry_delay(schedule.failures)
    survey_id = schedule.survey_id
    db.commit()
    return survey_id


def _unclaim(db: Session, survey_id: UUID, *, tried: bool) -> None:
    schedule = db.get(UpdateSchedule, survey_id)
    if schedule is None:
        return
    schedule.claimed_at = None
    if not tried:
        schedule.failures = max(0, (schedule.failures or 0) - 1)
    db.commit()


def dispatch_next(task=None, now: datetime | None = None) -> UUID | None:
    """Hand the next due survey to the worker. Returns it, or None."""
    from services.database import SessionLocal

    if not enabled_on_server():
        return None
    with SessionLocal() as db:
        survey_id = claim_next(db, now)
        if survey_id is None:
            return None
        try:
            (task or update_survey_task).apply_async(args=[str(survey_id)])
        except Exception as exc:  # noqa: BLE001 -- the broker is down: try at the next tick
            logger.warning("Could not hand the update of %s to the worker: %s", survey_id, exc)
            schedule = db.get(UpdateSchedule, survey_id)
            if schedule is not None:
                schedule.claimed_at = None
                schedule.failures = max(0, (schedule.failures or 0) - 1)
                schedule.next_at = datetime.utcnow() + timedelta(minutes=5)
                db.commit()
            return None
        return survey_id


# --- One update ---------------------------------------------------------------------


def cause_of(exc: BaseException) -> str:
    """Why a read from Kobo failed, as one of the causes above."""
    import requests

    from services.kobo_servers import KoboAddressBlocked

    status = getattr(exc, "status", None)
    if status is None and isinstance(exc, requests.HTTPError) and exc.response is not None:
        status = exc.response.status_code
    if status in (401, 403):
        return KOBO_AUTH
    if status == 404:
        return NOT_FOUND
    if status == 429 or (status is not None and status >= 500):
        return UNAVAILABLE
    for cause in (exc, exc.__cause__):
        if isinstance(cause, KoboAddressBlocked):
            return ERROR
        if isinstance(cause, requests.ConnectionError | requests.Timeout):
            return UNAVAILABLE
    return ERROR


def owner_fetcher(db: Session, survey: SurveyConfig):
    """
    A fetcher on the survey's server with its owner's key, or (cause, message)
    when there is none. The same rules as a pull (services/pull_worker.py).
    """
    from etl.kobo_fetcher import KoboFetcher
    from services.auth import get_user_kobo_token
    from services.kobo_servers import KoboAccessError, require_survey_server, survey_server

    owner = db.get(User, survey.user_id) if survey.user_id else None
    token = get_user_kobo_token(owner) if owner else None
    if owner is None or not token:
        return NO_KEY, "The survey owner has no Kobo API key."
    try:
        require_survey_server(survey, owner)
    except KoboAccessError as exc:
        return OTHER_SERVER, str(exc)
    return KoboFetcher(api_token=token, api_url=survey_server(survey))


def _failed(
    db: Session, schedule: UpdateSchedule, survey: SurveyConfig, cause: str, message: str | None
) -> str:
    """Record a failed try (already counted when claimed); stop or warn when it's time. Committed."""
    failures = schedule.failures or 1
    schedule.last_error = (message or "The update failed.")[:1000]
    stop = (
        cause in STOP_AT_ONCE
        or (cause in STOP_AT_SECOND and failures >= 2)
        or failures >= STOP_AFTER_FAILURES
    )
    email_to_send = None
    if stop:
        schedule.stopped_reason = cause
        schedule.stopped_at = datetime.utcnow()
        schedule.next_at = None
        email_to_send = _tell_owner_stopped(db, survey, cause)
    elif failures == WARN_AFTER_FAILURES:
        _tell_owner_failing(db, survey, schedule.last_error)
    db.commit()
    if email_to_send is not None:
        from services import mailer

        mailer.send(email_to_send)
    logger.info(
        "Automatic update of %s failed (%s, %s in a row)%s",
        survey.survey_id,
        cause,
        failures,
        ": stopped" if stop else "",
    )
    return "stopped" if stop else "failed"


def _quick_look(db: Session, schedule: UpdateSchedule, survey: SurveyConfig, now: datetime) -> str:
    """Ask Kobo for its count and newest submission. 'unchanged', 'changed', or a failure's outcome."""
    from etl.kobo_fetcher import KoboFetchError, describe_kobo_error

    fetcher = owner_fetcher(db, survey)
    if isinstance(fetcher, tuple):
        return _failed(db, schedule, survey, *fetcher)
    try:
        count, latest = fetcher.submission_marker(survey.kobo_asset_id or "")
    except KoboFetchError as exc:
        return _failed(db, schedule, survey, cause_of(exc), describe_kobo_error(exc))
    if count == schedule.kobo_count and latest == schedule.kobo_latest_id:
        schedule.checked_at = now
        schedule.failures = 0
        schedule.last_error = None
        schedule.next_at = plan_next(schedule, now)
        db.commit()
        return "unchanged"
    return "changed"


def _needs_full_pull(schedule: UpdateSchedule, now: datetime) -> bool:
    pulled = _naive(schedule.pulled_at)
    current = pace(schedule, now)
    return (
        schedule.pull_due
        or current == ACTIVE
        or pulled is None
        or schedule.kobo_count is None
        or pulled < now - FULL_PULL_EVERY
    )


def run_update(
    survey_id: UUID | str, now: datetime | None = None, task_id: str | None = None
) -> str:
    """
    One automatic update of one survey: a small look, then a pull if Kobo has
    something new. Returns what happened. Always releases the claim.
    """
    from services.database import SessionLocal
    from services.pull_worker import execute_pull
    from services.runs import RECHECK, RunAlreadyActive, start_pull

    survey_uuid = survey_id if isinstance(survey_id, UUID) else UUID(str(survey_id))
    now = now or datetime.utcnow()
    with SessionLocal() as db:
        schedule = db.get(UpdateSchedule, survey_uuid)
        survey = db.get(SurveyConfig, survey_uuid)
        if schedule is None or survey is None:
            return "gone"
        if not going(schedule) or not survey.kobo_asset_id or not enabled_on_server():
            _unclaim(db, survey_uuid, tried=False)
            return "skipped"
        try:
            if not _needs_full_pull(schedule, now):
                looked = _quick_look(db, schedule, survey, now)
                if looked != "changed":
                    return looked
            try:
                run = start_pull(db, survey, None, automatic=True)
            except RunAlreadyActive as busy:
                # Someone's refresh is under way; it plans the next update when
                # it ends. A re-check takes seconds: try again soon after.
                schedule.failures = max(0, (schedule.failures or 0) - 1)
                schedule.next_at = now + (SOON if busy.run.kind == RECHECK else HOUR)
                db.commit()
                return "busy"
            run.task_id = task_id
            db.commit()
            run_id = run.run_id
            stats = execute_pull(run_id)
            db.expire_all()
            if stats is not None:
                return "pulled"
            failed = db.get(Run, run_id)
            schedule = db.get(UpdateSchedule, survey_uuid)
            if schedule is None:
                return "gone"
            cause = ((failed.stats if failed else None) or {}).get("cause") or ERROR
            return _failed(db, schedule, survey, cause, failed.error if failed else None)
        finally:
            db.rollback()
            _unclaim(db, survey_uuid, tried=True)


# Not acks_late: a task lost with its worker is not delivered again an hour
# later, beside the one its lapsed claim starts (CLAIM_LEASE).
@celery_app.task(bind=True, name="services.kobo_updates.update_survey_task", acks_late=False)
def update_survey_task(self, survey_id: str) -> str:
    try:
        return run_update(survey_id, task_id=self.request.id)
    finally:
        dispatch_next()


@celery_app.task(name="services.kobo_updates.dispatch_updates_task")
def dispatch_updates_task() -> str | None:
    """On beat, every minute: start the next update if none is under way."""
    survey_id = dispatch_next()
    return str(survey_id) if survey_id else None


# --- Telling the owner ------------------------------------------------------------


def stopped_text(cause: str | None, survey: SurveyConfig, *, owner: bool) -> str:
    """Why automatic updates stopped, for the owner or for someone else on the survey."""
    from services.kobo_servers import server_host, survey_server

    whose = "your" if owner else "the survey owner's"
    host = server_host(survey_server(survey))
    if cause == NO_KEY:
        return (
            "Automatic updates need your Kobo API key. Add it in Account settings."
            if owner
            else "Automatic updates need the survey owner's Kobo API key."
        )
    if cause == KOBO_AUTH:
        return f"Kobo refused {whose} API key, or the account can no longer see this project." + (
            " Update the key in Account settings." if owner else ""
        )
    if cause == OTHER_SERVER:
        return (
            f"This survey's project is on {host}, and your Kobo account is on another server. "
            f"Connect your {host} account in Account settings."
            if owner
            else f"This survey's project is on {host}, and the owner's Kobo account is on another server."
        )
    if cause == NOT_FOUND:
        return "Kobo can't find this survey's project any more." + (
            " Check the project in Survey settings." if owner else ""
        )
    return "Updates from Kobo kept failing for a week. Refresh to try again."


def _stopped_action(cause: str | None) -> tuple[str, dict[str, Any] | None]:
    """Where the owner fixes it: the email's path and the notification's link."""
    if cause in OWNER_KEY_CAUSES:
        return "/account/kobo", {"view": "userSettings", "tab": "kobo"}
    return "", None


def _tell_owner_stopped(db: Session, survey: SurveyConfig, cause: str) -> Any:
    from services import account_emails

    owner = db.get(User, survey.user_id) if survey.user_id else None
    if owner is None:
        return None
    message = stopped_text(cause, survey, owner=True)
    path, link = _stopped_action(cause)
    if cause == NOT_FOUND:
        path = f"/surveys/{survey.survey_id}/settings"
        link = {"view": "settings", "survey_id": str(survey.survey_id)}
    notify(
        db,
        [owner.user_id],
        kind=PAUSED,
        title=f"{survey.survey_name}: automatic updates from Kobo stopped",
        body=message,
        severity="warning",
        survey_id=survey.survey_id,
        link=link or {"view": "dashboard", "survey_id": str(survey.survey_id)},
        dedupe_key=f"kobo_updates:{survey.survey_id}",
    )
    if get_settings().email_enabled and owner.email:
        path = path or f"/surveys/{survey.survey_id}/submissions"
        return account_emails.updates_stopped_email(owner, survey, message, path)
    return None


def _tell_owner_failing(db: Session, survey: SurveyConfig, error: str | None) -> None:
    if not survey.user_id:
        return
    notify(
        db,
        [survey.user_id],
        kind=PAUSED,
        title=f"{survey.survey_name}: couldn't update from Kobo for a day",
        body=(error or "The update failed.") + " Field Compass keeps trying.",
        severity="warning",
        survey_id=survey.survey_id,
        link={"view": "dashboard", "survey_id": str(survey.survey_id)},
        dedupe_key=f"kobo_updates:{survey.survey_id}",
    )


# --- What the page shows ------------------------------------------------------------


def _iso(value: datetime | None) -> str | None:
    value = _naive(value)
    return value.replace(tzinfo=UTC).isoformat() if value else None


def status(db: Session, survey: SurveyConfig, user: User, permission: str | None) -> dict[str, Any]:
    """When the survey was last updated from Kobo, and whether updates go on by themselves."""
    schedule = db.get(UpdateSchedule, survey.survey_id)
    owner = survey.user_id == user.user_id
    on_server = enabled_on_server()
    stopped = None
    if schedule is not None and schedule.enabled and schedule.stopped_reason:
        stopped = {
            "reason": schedule.stopped_reason,
            "text": stopped_text(schedule.stopped_reason, survey, owner=owner),
            "action": "open_kobo_settings"
            if owner and schedule.stopped_reason in OWNER_KEY_CAUSES
            else None,
        }
    enabled = bool(schedule.enabled) if schedule is not None else True
    return {
        "automatic": on_server and enabled,
        "enabled": enabled,
        "can_change": permission in ("owner", "admin"),
        "checked_at": _iso(schedule.checked_at) if schedule else None,
        "next_at": _iso(schedule.next_at)
        if schedule is not None and on_server and going(schedule)
        else None,
        "failing": (schedule.last_error if schedule and schedule.failures else None),
        "stopped": stopped,
    }
