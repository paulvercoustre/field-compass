"""
What people do in the app, recorded for the admin usage figures
(routers/admin.py). Each helper adds a row to the caller's session; the
caller's own commit saves it, so an event is never recorded for something
that was rolled back.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from database.models import AppEvent, SurveyConfig, User, ValidationRule
from services.survey_config import built_in_checks
from settings import get_settings

logger = logging.getLogger(__name__)

SIGNUP = "signup"
LOGIN = "login"
ACTIVE_DAY = "active_day"  # first authenticated request of a (UTC) day
KOBO_CONNECTED = "kobo_connected"
SURVEY_CREATED = "survey_created"
SURVEY_DELETED = "survey_deleted"
SURVEY_SHARED = "survey_shared"
# The first time a survey has a check on, built-in or a rule of its own
CHECKS_ON = "checks_on"
# A reviewer's first decision of the (UTC) day on a survey: approved, not
# approved or on hold, one at a time or all the clean ones at once
REVIEW_DECISION = "review_decision"
# A survey shared with an address with no confirmed account, and its acceptance
INVITE_SENT = "invite_sent"
INVITE_ACCEPTED = "invite_accepted"
ACCOUNT_DELETED = "account_deleted"
# An admin opened a survey only their admin rights let them see, once a day
STAFF_SURVEY_ACCESS = "staff_survey_access"
# The usage admins were emailed about the monthly AI budget (services/ai_budget.py)
AI_BUDGET_ALERT = "ai_budget_alert"
# An AI assistant connected over MCP (mcp_server/): a personal token made, a
# token's first use, and checks the assistant saved
MCP_TOKEN_CREATED = "mcp_token_created"
MCP_FIRST_USE = "mcp_first_use"
MCP_CHECKS_CREATED = "mcp_checks_created"
# Someone added the sample survey, to try Field Compass without Kobo
# (services/sample_survey.py)
SAMPLE_SURVEY_ADDED = "sample_survey_added"

# The campaign tags the marketing site forwards to the signup form. Anything
# else in the payload is dropped, and values are cut short, so a crafted
# request cannot store arbitrary data.
SIGNUP_SOURCE_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "ref")
SIGNUP_SOURCE_MAX_LENGTH = 100


def can_view_usage(user: User) -> bool:
    """
    Whether this person sees the usage figures: their email is listed in
    USAGE_ADMIN_EMAILS (comma-separated). Deliberately separate from
    is_admin, which also opens every survey on the instance.
    """
    return bool(user.email) and user.email.strip().lower() in get_settings().usage_admins


def record(
    db: Session,
    kind: str,
    user: User | None = None,
    survey_id: UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(
        AppEvent(
            kind=kind,
            user_id=user.user_id if user is not None else None,
            survey_id=survey_id,
            details=details or None,
        )
    )


def record_checks_on(
    db: Session, user: User | None, survey: SurveyConfig, *, automatic: bool = False
) -> None:
    """
    Record the first time a survey has a check on. Called after any change
    that can turn one on; records nothing while the survey has none, or once
    it has been recorded. ``automatic``: the survey turned suggested checks on
    by itself (services/suggested_checks.py), with no one to name. Joins the
    caller's commit, like record.
    """
    db.flush()  # sessions don't autoflush: the query must see the rule just added or turned on
    has_rule = (
        db.query(ValidationRule.rule_id)
        .filter(ValidationRule.survey_id == survey.survey_id, ValidationRule.is_active.is_(True))
        .first()
    )
    if has_rule is None and not any(on for _, on in built_in_checks(survey.config_data)):
        return
    seen = (
        db.query(AppEvent.event_id)
        .filter(AppEvent.kind == CHECKS_ON, AppEvent.survey_id == survey.survey_id)
        .first()
    )
    if seen is None:
        record(
            db,
            CHECKS_ON,
            user=user,
            survey_id=survey.survey_id,
            details={"automatic": True} if automatic else None,
        )


def record_review_decision(db: Session, user: User, survey_id: UUID) -> None:
    """
    Record that this person decided on a submission of this survey: once a
    (UTC) day, so a reviewer working through 500 submissions adds one row,
    and the figures can still say which surveys were reviewed each week.
    Joins the caller's commit, like record.
    """
    start_of_day = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    seen = (
        db.query(AppEvent.event_id)
        .filter(
            AppEvent.kind == REVIEW_DECISION,
            AppEvent.user_id == user.user_id,
            AppEvent.survey_id == survey_id,
            AppEvent.created_at >= start_of_day,
        )
        .first()
    )
    if seen is None:
        record(db, REVIEW_DECISION, user=user, survey_id=survey_id)


def clean_signup_source(source: dict[str, Any] | None) -> dict[str, str] | None:
    if not source:
        return None
    cleaned = {
        key: str(source[key]).strip()[:SIGNUP_SOURCE_MAX_LENGTH]
        for key in SIGNUP_SOURCE_KEYS
        if source.get(key) and str(source[key]).strip()
    }
    return cleaned or None


def mark_active(db: Session, user: User) -> None:
    """
    Record the first authenticated request of each day as an active day.

    Called on every authenticated request, so the common case -- already
    seen today -- is decided from the loaded user row with no query. A
    failure here must never fail the request it rides on.
    """
    now = datetime.utcnow()
    last_seen = user.last_seen_at
    if last_seen is not None and last_seen.tzinfo is not None:
        # Postgres hands back timestamptz in the session's zone
        last_seen = last_seen.astimezone(UTC).replace(tzinfo=None)
    if last_seen is not None and last_seen.date() == now.date():
        return
    try:
        user.last_seen_at = now
        record(db, ACTIVE_DAY, user=user)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not record an active day for user %s", user.user_id)


def record_staff_access(db: Session, user: User, survey_id: UUID) -> None:
    """
    Record that an admin opened a survey that is neither theirs nor shared
    with them: the first time each (UTC) day, so the record says on which
    days staff looked at a customer's data, not every request they made.

    Committed here, like mark_active, because a read-only request never
    commits; the access check calls it before the request changes anything.
    A failure here must never fail the request it rides on.
    """
    start_of_day = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        seen = (
            db.query(AppEvent.event_id)
            .filter(
                AppEvent.kind == STAFF_SURVEY_ACCESS,
                AppEvent.user_id == user.user_id,
                AppEvent.survey_id == survey_id,
                AppEvent.created_at >= start_of_day,
            )
            .first()
        )
        if seen is None:
            record(db, STAFF_SURVEY_ACCESS, user=user, survey_id=survey_id)
            db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not record staff access to survey %s", survey_id)
