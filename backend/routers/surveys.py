"""
Survey configuration API endpoints.
Provides access to survey configurations with permission-based access control.
"""

import logging
import re
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from database.models import (
    SubmissionCurrent,
    SurveyAccess,
    SurveyConfig,
    SurveyInvitation,
    ValidationRule,
)
from routers.ai_connections import connection_summary
from services import (
    account_emails,
    app_events,
    invitations,
    kobo_form,
    kobo_updates,
    mailer,
    new_surveys,
    open_answers,
    sample_survey,
    suggested_checks,
    survey_settings,
    test_copies,
)
from services.ai_providers import survey_connection
from services.auth import CurrentUser, get_user_by_email
from services.database import DbSession
from services.email_confirmation import require_confirmed_for_ai
from services.permissions import (
    OwnedSurvey,
    ViewableSurvey,
    get_accessible_surveys,
    get_survey_access_list,
    get_user_permission,
    grant_survey_access,
    parse_uuid,
    revoke_survey_access,
)
from services.rate_limit import limiter
from services.runs import run_summary
from services.survey_config import has_checks_on
from services.survey_deletion import delete_survey_and_data
from settings import get_settings

logger = logging.getLogger(__name__)

router = APIRouter()

# config_data keys saved through their own endpoint (and validated there).
OWN_ENDPOINT_KEYS = ("audio_transcription", "translation", "mcp_access_enabled")
# config_data keys only the server writes: a save keeps them as they are.
SERVER_KEYS = (suggested_checks.CONFIG_KEY, open_answers.SETTINGS_KEY, sample_survey.CONFIG_KEY)


def mcp_access_enabled(survey: SurveyConfig) -> bool:
    """True unless the survey owner disabled AI assistant (MCP) access."""
    return (survey.config_data or {}).get("mcp_access_enabled") is not False


def _ai_connection_summary(db: Session, survey: SurveyConfig) -> dict | None:
    connection = survey_connection(db, survey)
    return connection_summary(connection) if connection else None


# =============================================================================
# Pydantic Models
# =============================================================================


class SurveyConfigUpdate(BaseModel):
    survey_name: str | None = None
    kobo_asset_id: str | None = None
    config_data: dict[str, Any] | None = None


class SurveyCreate(BaseModel):
    survey_name: str = Field(..., min_length=1, max_length=255)
    kobo_asset_id: str | None = None
    config_data: dict[str, Any] = Field(default_factory=dict)


class ShareSurveyRequest(BaseModel):
    email: EmailStr
    permission_level: Literal["editor", "viewer"]


class UpdateAccessRequest(BaseModel):
    permission_level: Literal["editor", "viewer"]


class McpAccessUpdate(BaseModel):
    enabled: bool


class KoboUpdatesUpdate(BaseModel):
    enabled: bool


# =============================================================================
# Survey CRUD Endpoints
# =============================================================================


@router.get("/surveys")
def get_surveys(
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Get list of surveys the user has access to.
    Returns surveys the user owns plus surveys shared with them.
    Admins can see all surveys.
    """
    surveys = get_accessible_surveys(db, current_user)

    result = []
    for survey in surveys:
        permission = get_user_permission(db, current_user, survey.survey_id)
        result.append(
            {
                "survey_id": str(survey.survey_id),
                "survey_name": survey.survey_name,
                "kobo_asset_id": survey.kobo_asset_id,
                "permission": permission,
                "owner_id": str(survey.user_id) if survey.user_id else None,
                "is_owner": survey.user_id == current_user.user_id,
                # Made-up submissions, to try the app (services/sample_survey.py).
                "is_sample": sample_survey.is_sample(survey),
                # The survey it is a made-up copy of (services/test_copies.py), or null.
                "test_copy": test_copies.mark_of(survey),
            }
        )

    return result


@router.get("/surveys/{survey_id}")
def get_survey(
    survey: ViewableSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Get a specific survey by ID with full configuration.
    Requires at least viewer access.
    """
    permission = get_user_permission(db, current_user, survey.survey_id)

    return {
        "survey_id": str(survey.survey_id),
        "survey_name": survey.survey_name,
        "kobo_asset_id": survey.kobo_asset_id,
        "config_data": survey.config_data,
        "permission": permission,
        "owner_id": str(survey.user_id) if survey.user_id else None,
        "is_owner": survey.user_id == current_user.user_id,
        # Which AI provider the survey uses; null is the operator's key.
        "ai_connection": _ai_connection_summary(db, survey),
        "created_at": survey.created_at.isoformat() if survey.created_at else None,
        "updated_at": updated_at.isoformat() if (updated_at := survey.updated_at) else None,
        # Custom checks' names by check id, so every page can name a flag.
        "check_names": _check_names(db, survey.survey_id),
    }


_LINTER_RULE_RE = re.compile(r"^linter:([^:]+):(.*)$")


def _friendly_rule_name(rule_name: str, source: str | None) -> str:
    if source == "linter" or rule_name.startswith("linter:"):
        match = _LINTER_RULE_RE.match(rule_name)
        if match:
            what = match.group(1).replace("_", " ")
            question = match.group(2).rsplit("/", 1)[-1]
            prefix = f"{what[:1].upper()}{what[1:]}"
            if question and question != "_form":
                return f"{prefix}: {question}"
            return prefix
    return rule_name


def _check_names(db: Session, survey_id: UUID) -> dict[str, str]:
    rules = db.query(ValidationRule).filter(ValidationRule.survey_id == survey_id).all()
    return {
        str((rule.rule_data or {}).get("check_id") or rule.rule_name): _friendly_rule_name(
            rule.rule_name, (rule.rule_data or {}).get("source")
        )
        for rule in rules
    }


@router.post("/surveys", status_code=201)
def create_survey(
    survey_data: SurveyCreate,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Create a new survey configuration.
    The current user becomes the owner of the survey.
    """
    try:
        survey, first_pull = new_surveys.create_survey(
            db,
            current_user,
            survey_data.survey_name,
            survey_data.kobo_asset_id,
            # Keys only the server writes are not the caller's to set, here as on a save.
            {k: v for k, v in survey_data.config_data.items() if k not in SERVER_KEYS},
        )
    except new_surveys.SurveyNameTaken as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc

    return {
        "survey_id": str(survey.survey_id),
        "survey_name": survey.survey_name,
        "kobo_asset_id": survey.kobo_asset_id,
        "config_data": survey.config_data,
        "permission": "owner",
        "owner_id": str(survey.user_id),
        "is_owner": True,
        "created_at": survey.created_at.isoformat() if survey.created_at else None,
        "first_pull": run_summary(db, first_pull, survey) if first_pull else None,
    }


@router.post("/surveys/sample")
def add_sample_survey(db: DbSession, current_user: CurrentUser):
    """
    The user's sample survey, a household survey with made-up submissions,
    made now if they have none (services/sample_survey.py). No Kobo needed.
    """
    survey, created = sample_survey.add(db, current_user)
    return {
        "survey_id": str(survey.survey_id),
        "survey_name": survey.survey_name,
        "kobo_asset_id": None,
        "config_data": survey.config_data,
        "permission": "owner",
        "owner_id": str(survey.user_id),
        "is_owner": True,
        "created_at": survey.created_at.isoformat() if survey.created_at else None,
        "created": created,
    }


@router.put("/surveys/{survey_id}")
def update_survey(
    survey_update: SurveyConfigUpdate,
    survey: OwnedSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Update an existing survey configuration.
    Requires owner access (or admin).
    """

    # Update fields if provided
    if survey_update.survey_name is not None:
        # Check if new name conflicts with existing survey
        existing = (
            db.query(SurveyConfig)
            .filter(
                SurveyConfig.user_id == survey.user_id,
                SurveyConfig.survey_name == survey_update.survey_name,
                SurveyConfig.survey_id != survey.survey_id,
            )
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=400,
                detail=f"You already have a survey named '{survey_update.survey_name}'",
            )
        survey.survey_name = survey_update.survey_name

    other_project = False
    if survey_update.kobo_asset_id and sample_survey.is_sample(survey):
        raise HTTPException(
            status_code=400,
            detail="A sample survey can't be linked to Kobo: its submissions are samples, not real answers. "
            "Add a survey for your Kobo project instead.",
        )
    if survey_update.kobo_asset_id is not None:
        other_project = survey_update.kobo_asset_id != survey.kobo_asset_id
        if other_project:
            kobo_updates.project_changed(db, survey)
        survey.kobo_asset_id = survey_update.kobo_asset_id

    if survey_update.config_data is not None:
        incoming = dict(survey_update.config_data)
        existing_config = survey.config_data or {}
        # Saved through their own endpoints: a settings page that does not
        # know about them must not wipe them by saving the rest.
        for key in OWN_ENDPOINT_KEYS:
            if key not in incoming and key in existing_config:
                incoming[key] = existing_config[key]
        for key in SERVER_KEYS:
            if key in existing_config:
                incoming[key] = existing_config[key]
            else:
                incoming.pop(key, None)
        if survey.user_id != current_user.user_id:
            if "mcp_access_enabled" in existing_config:
                incoming["mcp_access_enabled"] = existing_config["mcp_access_enabled"]
            else:
                incoming.pop("mcp_access_enabled", None)
        old_tool = existing_config.get("kobo_tool")
        new_tool = incoming.get("kobo_tool")
        # The checks may have changed: they apply to what is in already.
        survey_settings.save(db, survey, current_user, incoming)
        if (
            not other_project
            and isinstance(old_tool, dict)
            and isinstance(new_tool, dict)
            and old_tool != new_tool
        ):
            from services.form_changes import record_form_change

            record_form_change(
                db,
                survey,
                old_tool,
                new_tool,
                source="manual_refresh",
                kobo_version_id=new_tool.get("version_id"),
                previous_version_id=old_tool.get("version_id"),
            )

    if other_project:
        kobo_form.project_changed(survey)
    survey.updated_at = datetime.utcnow()

    db.commit()
    db.refresh(survey)

    logger.info(f"User {current_user.user_id} updated survey {survey.survey_id}")

    return {
        "survey_id": str(survey.survey_id),
        "survey_name": survey.survey_name,
        "kobo_asset_id": survey.kobo_asset_id,
        "config_data": survey.config_data,
        "permission": "owner",
        "updated_at": updated_at.isoformat() if (updated_at := survey.updated_at) else None,
    }


@router.get("/surveys/{survey_id}/setup")
def get_setup(survey: ViewableSurvey, db: DbSession, current_user: CurrentUser) -> dict[str, Any]:
    """
    How far a survey is through its first run, for the steps the app shows
    until they are done: Kobo connected, submissions in, a check on, and a
    first decision. The milestones the usage figures count (routers/admin.py).

    ``automatic_checks``: the checks the survey turned on by itself, for the
    notice that says so; None for viewers, who can't change them.
    """
    in_survey = SubmissionCurrent.survey_id == survey.survey_id
    permission = get_user_permission(db, current_user, survey.survey_id)
    turned_on = suggested_checks.public_state(survey)["turned_on"]
    automatic = (
        turned_on
        if turned_on and turned_on.get("automatic") and permission not in (None, "viewer")
        else None
    )
    return {
        "kobo_connected": bool(current_user.kobo_api_token_encrypted),
        "has_submissions": db.query(SubmissionCurrent._id).filter(in_survey).first() is not None,
        "checks_on": has_checks_on(survey),
        "decided": db.query(SubmissionCurrent._id)
        .filter(in_survey, SubmissionCurrent.kobo_validation_status.is_not(None))
        .first()
        is not None,
        "automatic_checks": automatic,
    }


@router.put("/surveys/{survey_id}/mcp-access")
def set_mcp_access(
    payload: McpAccessUpdate,
    survey: OwnedSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """Allow or block AI assistant (MCP) access on this survey. Survey owner only."""
    if survey.user_id != current_user.user_id:
        raise HTTPException(
            status_code=403,
            detail="Only the survey owner can change AI assistant access.",
        )
    config = dict(survey.config_data or {})
    config["mcp_access_enabled"] = payload.enabled
    survey.config_data = config
    survey.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(survey)
    logger.info(
        "User %s set mcp_access_enabled=%s on survey %s",
        current_user.user_id,
        payload.enabled,
        survey.survey_id,
    )
    return {
        "survey_id": str(survey.survey_id),
        "mcp_access_enabled": mcp_access_enabled(survey),
        "config_data": survey.config_data,
    }


@router.get("/surveys/{survey_id}/kobo-updates")
def get_kobo_updates(survey: ViewableSurvey, db: DbSession, current_user: CurrentUser):
    """When the survey was last updated from Kobo, and whether it updates by itself."""
    permission = get_user_permission(db, current_user, survey.survey_id)
    return kobo_updates.status(db, survey, current_user, permission)


@router.put("/surveys/{survey_id}/kobo-updates")
def set_kobo_updates(
    payload: KoboUpdatesUpdate,
    survey: OwnedSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Turn automatic updates from Kobo on or off for this survey. The owner's
    choice: off, it updates only when someone refreshes it. Turning it on
    updates it now, and starts again updates that had stopped.
    """
    kobo_updates.set_enabled(db, survey, payload.enabled)
    db.commit()
    logger.info(
        "User %s set automatic updates %s on survey %s",
        current_user.user_id,
        "on" if payload.enabled else "off",
        survey.survey_id,
    )
    permission = get_user_permission(db, current_user, survey.survey_id)
    return kobo_updates.status(db, survey, current_user, permission)


@router.delete("/surveys/{survey_id}")
def delete_survey(
    survey: OwnedSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Delete a survey and all associated data.
    Requires owner access (or admin).

    WARNING: This will permanently delete:
    - All submissions (submissions_current and submissions_history)
    - All validation rules
    - All shared access entries
    - The survey configuration itself

    This operation cannot be undone.
    """
    survey_name = survey.survey_name

    try:
        submissions_count, rules_count = delete_survey_and_data(db, survey)
        app_events.record(
            db, app_events.SURVEY_DELETED, user=current_user, survey_id=survey.survey_id
        )
        db.commit()

        logger.info(
            f"User {current_user.user_id} deleted survey {survey.survey_id}: "
            f"{submissions_count} submissions, {rules_count} validation rules"
        )

        return {
            "message": f"Survey '{survey_name}' has been deleted successfully",
            "deleted_submissions": submissions_count,
            "deleted_validation_rules": rules_count,
        }

    except Exception as e:
        db.rollback()
        logger.error(f"Error deleting survey {survey.survey_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to delete survey: {e!s}") from e


# =============================================================================
# Survey Sharing Endpoints
# =============================================================================


@router.post("/surveys/{survey_id}/ai-checks/rerun")
def rerun_ai_checks(
    survey: OwnedSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Run every submission's AI check again, now: a pull as the caller.

    A pull re-queues a check when the stored rules hash no longer matches, so
    clearing it is enough. For checks recorded as successful while the AI
    provider was in fact failing -- which they were, until failures were
    stored as such -- and for any time the owner wants a fresh pass.
    Requires owner access: re-running spends AI credit.

    ``started`` is false when the pull could not start (another is under way,
    or no Kobo key): the next refresh runs them. An automatic update doesn't:
    it reviews new and changed answers only (services/automatic_work.py).
    """
    require_confirmed_for_ai(current_user)

    count = (
        db.query(SubmissionCurrent)
        .filter(SubmissionCurrent.survey_id == survey.survey_id)
        .update({SubmissionCurrent.llm_rules_hash: None}, synchronize_session=False)
    )
    # Every submission, those held back by "Only new answers" too.
    survey.config_data = open_answers.include_step(survey.config_data, open_answers.REVIEW)
    db.commit()
    logger.info("AI checks reset for %s submissions of survey %s", count, survey.survey_id)
    run = _start_pull_now(db, survey, current_user)
    return {
        "submissions": count,
        "started": run is not None,
        "run": run_summary(db, run, survey) if run else None,
    }


def _start_pull_now(db: Session, survey: SurveyConfig, user) -> Any:
    """A pull as ``user``, queued now; None when one is under way or it can't start."""
    from services.auth import get_user_kobo_token
    from services.kobo_servers import on_survey_server
    from services.pull_worker import run_pull_task
    from services.runs import RunAlreadyActive, fail_run, start_pull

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
    except Exception as exc:  # noqa: BLE001 -- the worker is down: say so on the run
        logger.error("Could not queue pull %s: %s", run.run_id, exc)
        fail_run(db, run, "The pull could not start: the background worker is unavailable.")
        return None
    run.task_id = result.id
    db.commit()
    return run


@router.get("/surveys/{survey_id}/access")
def get_survey_access(
    survey: OwnedSurvey,
    db: DbSession,
):
    """
    Get list of users who have access to this survey.
    Requires owner access (or admin).
    """

    return get_survey_access_list(db, survey.survey_id)


@router.post("/surveys/{survey_id}/access")
# Per address: a training shares one office connection between many owners.
@limiter.limit("100/hour")
def share_survey(
    request: Request,
    share_request: ShareSurveyRequest,
    survey: OwnedSurvey,
    db: DbSession,
    current_user: CurrentUser,
    background_tasks: BackgroundTasks,
):
    """
    Share the survey with someone by email. Requires owner access (or admin).

    An account whose address is confirmed gets access at once, and an email
    saying so. Anyone else is sent an invitation: someone with no account
    yet, or an account that never confirmed its address -- which might not
    belong to the person whose address it registered. Without email, sharing
    reaches existing accounts only, at once, as it always did.
    """
    email = invitations.normalise_email(share_request.email)
    email_enabled = get_settings().email_enabled
    target_user = get_user_by_email(db, email)

    if target_user is not None and target_user.user_id == current_user.user_id:
        raise HTTPException(status_code=400, detail="Cannot share survey with yourself")
    if target_user is not None and survey.user_id and target_user.user_id == survey.user_id:
        raise HTTPException(status_code=400, detail="This user is already the owner of the survey")

    if target_user is not None and (target_user.email_verified_at or not email_enabled):
        had_access = (
            db.query(SurveyAccess)
            .filter(
                SurveyAccess.survey_id == survey.survey_id,
                SurveyAccess.user_id == target_user.user_id,
            )
            .first()
            is not None
        )
        access = grant_survey_access(
            db=db,
            survey_id=survey.survey_id,
            user_id=target_user.user_id,
            permission_level=share_request.permission_level,
            granted_by=current_user.user_id,
        )
        app_events.record(
            db,
            app_events.SURVEY_SHARED,
            user=current_user,
            survey_id=survey.survey_id,
            details={"permission_level": share_request.permission_level},
        )
        db.commit()
        if email_enabled and not had_access:
            background_tasks.add_task(
                mailer.send,
                account_emails.shared_with_you_email(
                    user=target_user,
                    inviter=current_user,
                    survey=survey,
                    permission_level=access.permission_level,
                ),
            )
        logger.info(
            f"User {current_user.user_id} shared survey {survey.survey_id} with user {target_user.user_id} as {share_request.permission_level}"
        )
        return {
            "status": "shared",
            "message": f"Survey shared with {email}",
            "user_id": str(target_user.user_id),
            "email": target_user.email,
            "username": target_user.username,
            "permission_level": access.permission_level,
            "granted_at": access.granted_at.isoformat() if access.granted_at else None,
        }

    if not email_enabled:
        raise HTTPException(
            status_code=404,
            detail=f"No account uses {email}. Ask them to create one, then share the survey again.",
        )
    if current_user.email_verified_at is None:
        # Invitations go out under Field Compass's name to any address typed
        # here, so only from someone who has shown they read their own mail.
        raise HTTPException(
            status_code=403,
            detail="Confirm your email address before inviting people.",
        )

    invitation, token = invitations.invite(
        db, survey, email, share_request.permission_level, current_user
    )
    app_events.record(
        db,
        app_events.INVITE_SENT,
        user=current_user,
        survey_id=survey.survey_id,
        details={"permission_level": share_request.permission_level},
    )
    db.commit()
    background_tasks.add_task(mailer.send, _invitation_email(invitation, token, survey))
    logger.info(
        f"User {current_user.user_id} invited someone to survey {survey.survey_id} (invitation {invitation.invitation_id})"
    )
    return {
        "status": "invited",
        "message": f"Invitation sent to {email}",
        **_invitation_response(invitation),
    }


def _invitation_email(invitation: SurveyInvitation, token: str, survey: SurveyConfig):
    return account_emails.invitation_email(
        to=invitation.email,
        invitation_id=invitation.invitation_id,
        inviter=invitation.inviter,
        survey=survey,
        permission_level=invitation.permission_level,
        token=token,
        valid_for=invitations.INVITATION_LIFETIME,
    )


def _invitation_response(invitation: SurveyInvitation) -> dict:
    return {
        "invitation_id": str(invitation.invitation_id),
        "email": invitation.email,
        "permission_level": invitation.permission_level,
        "invited_by": account_emails.person_name(invitation.inviter)
        if invitation.inviter
        else None,
        "sent_at": invitation.sent_at.isoformat() if invitation.sent_at else None,
        "expires_at": invitation.expires_at.isoformat() if invitation.expires_at else None,
        "expired": invitations.is_expired(invitation),
    }


def _pending_invitation(db: Session, survey: SurveyConfig, invitation_id: str) -> SurveyInvitation:
    invitation = (
        db.query(SurveyInvitation)
        .filter(
            SurveyInvitation.invitation_id == parse_uuid(invitation_id, "invitation_id"),
            SurveyInvitation.survey_id == survey.survey_id,
            SurveyInvitation.accepted_at.is_(None),
        )
        .first()
    )
    if invitation is None:
        raise HTTPException(status_code=404, detail="No such invitation is waiting")
    return invitation


@router.get("/surveys/{survey_id}/invitations")
def list_invitations(survey: OwnedSurvey, db: DbSession):
    """Invitations to the survey not yet accepted, expired ones included. Owner access."""
    return [_invitation_response(i) for i in invitations.pending(db, survey.survey_id)]


@router.post("/surveys/{survey_id}/invitations/{invitation_id}/resend")
@limiter.limit("30/hour")
def resend_invitation(
    request: Request,
    invitation_id: str,
    survey: OwnedSurvey,
    db: DbSession,
    current_user: CurrentUser,
    background_tasks: BackgroundTasks,
):
    """Email the invitation again with a new link, good for another 14 days. Owner access."""
    if not get_settings().email_enabled:
        raise HTTPException(status_code=503, detail="This server can't send email.")
    invitation = _pending_invitation(db, survey, invitation_id)
    token = invitations.new_link(invitation)
    db.commit()
    background_tasks.add_task(mailer.send, _invitation_email(invitation, token, survey))
    logger.info(f"User {current_user.user_id} resent invitation {invitation.invitation_id}")
    return _invitation_response(invitation)


@router.delete("/surveys/{survey_id}/invitations/{invitation_id}", status_code=204)
def withdraw_invitation(
    invitation_id: str, survey: OwnedSurvey, db: DbSession, current_user: CurrentUser
):
    """Withdraw an invitation not yet accepted: its link stops working. Owner access."""
    invitation = _pending_invitation(db, survey, invitation_id)
    db.delete(invitation)
    db.commit()
    logger.info(f"User {current_user.user_id} withdrew invitation {invitation_id}")


@router.put("/surveys/{survey_id}/access/{user_id}")
def update_survey_access(
    user_id: str,
    update_request: UpdateAccessRequest,
    survey: OwnedSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Update a user's access level for a survey.
    Requires owner access (or admin).
    """
    target_user_uuid = parse_uuid(user_id, "user_id")

    # Cannot change owner's access
    if survey.user_id and target_user_uuid == survey.user_id:
        raise HTTPException(
            status_code=400, detail="Cannot modify owner's access. Transfer ownership instead."
        )

    # Update access
    access = grant_survey_access(
        db=db,
        survey_id=survey.survey_id,
        user_id=target_user_uuid,
        permission_level=update_request.permission_level,
        granted_by=current_user.user_id,
    )

    logger.info(
        f"User {current_user.user_id} updated access for user {user_id} on survey {survey.survey_id} to {update_request.permission_level}"
    )

    return {
        "message": "Access updated",
        "user_id": str(target_user_uuid),
        "permission_level": access.permission_level,
    }


@router.delete("/surveys/{survey_id}/access/{user_id}")
def revoke_survey_access_endpoint(
    user_id: str,
    survey: OwnedSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Revoke a user's access to a survey.
    Requires owner access (or admin).
    """
    target_user_uuid = parse_uuid(user_id, "user_id")

    # Cannot revoke owner's access
    if survey.user_id and target_user_uuid == survey.user_id:
        raise HTTPException(
            status_code=400, detail="Cannot revoke owner's access. Transfer ownership instead."
        )

    # Revoke access
    revoked = revoke_survey_access(db, survey.survey_id, target_user_uuid)

    if not revoked:
        raise HTTPException(
            status_code=404, detail="User does not have shared access to this survey"
        )

    logger.info(
        f"User {current_user.user_id} revoked access for user {user_id} on survey {survey.survey_id}"
    )

    return {"message": "Access revoked", "user_id": str(target_user_uuid)}
