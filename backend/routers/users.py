"""
User management and authentication API endpoints.
Provides user registration, login, profile management, and Kobo API key management.
"""

import logging
from datetime import datetime, timedelta
from typing import Annotated
from urllib.parse import urlparse

import requests
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm

from database.models import SurveyConfig, User
from services import (
    account_emails,
    api_tokens,
    app_events,
    email_tokens,
    invitations,
    kobo_updates,
    mailer,
)
from services.auth import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    MAX_FULL_NAME,
    MAX_USERNAME,
    TERMS_VERSION,
    CurrentUser,
    EmailVerification,
    KoboApiKeyUpdate,
    KoboConnectionUpdate,
    PasswordChange,
    PasswordResetConfirm,
    PasswordResetRequest,
    Token,
    UserCreate,
    UserLogin,
    UserResponse,
    UserUpdate,
    authenticate_user,
    create_access_token,
    encrypt_api_key,
    get_password_hash,
    get_user_by_email,
    get_user_by_username,
    get_user_kobo_token,
    user_preferences,
    user_to_response,
    verify_password,
)
from services.database import DbSession
from services.kobo_servers import (
    KoboServerRejected,
    check_kobo_server,
    kobo_session,
    user_server,
)
from services.rate_limit import limiter
from services.sign_in import unique_username
from services.survey_deletion import delete_survey_and_data
from settings import get_settings

logger = logging.getLogger(__name__)

NO_EMAIL = "This server can't send email, so this isn't available. Ask the person who runs it."

router = APIRouter()


# =============================================================================
# Authentication Endpoints
# =============================================================================


@router.get("/auth/options")
def auth_options():
    """
    What the sign-in page can offer: resetting a password needs email, and
    the buttons for Google and Microsoft show only for those set up.
    """
    settings = get_settings()
    return {
        "email_enabled": settings.email_enabled,
        "sign_in_providers": settings.sign_in_providers,
    }


def _clean_username(username: str) -> str:
    """The username as it is stored: compare this one with those already taken."""
    username = username.strip()
    if not username:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter a username")
    if len(username) > MAX_USERNAME:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Use a username of {MAX_USERNAME} characters or fewer",
        )
    return username


def _check_full_name(full_name: str | None) -> None:
    if full_name and len(full_name) > MAX_FULL_NAME:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Use a full name of {MAX_FULL_NAME} characters or fewer",
        )


@router.post("/auth/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/hour")
def register(
    request: Request, user_data: UserCreate, db: DbSession, background_tasks: BackgroundTasks
):
    """
    Register a new user account, and email a link to confirm its address.

    Signing up from an invitation sent to the same address confirms it
    instead: the link reached that mailbox. The invitations waiting for it
    are accepted.
    """
    if not user_data.accept_terms:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Accept the terms of service and the data processing agreement to create an account",
        )

    # Check if email already exists
    if get_user_by_email(db, user_data.email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered"
        )

    if user_data.username is None:
        username = unique_username(db, user_data.email)
    else:
        username = _clean_username(user_data.username)
    _check_full_name(user_data.full_name)

    # Check if username already exists
    if get_user_by_username(db, username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Username already taken"
        )

    # Validate password strength
    if len(user_data.password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters long",
        )

    # Create new user
    user = User(
        email=user_data.email.lower().strip(),
        username=username,
        password_hash=get_password_hash(user_data.password),
        full_name=user_data.full_name,
        terms_accepted_at=datetime.utcnow(),
        terms_version=TERMS_VERSION,
    )

    db.add(user)
    db.flush()
    source = app_events.clean_signup_source(user_data.signup_source)

    invitation = invitations.find(db, user_data.invite_token or "")
    from_invitation = (
        invitation is not None
        and invitation.accepted_at is None
        and not invitations.is_expired(invitation)
        and invitation.email == user.email
    )
    verification = None
    if from_invitation:
        user.email_verified_at = datetime.utcnow()
        invitations.accept_waiting(db, user)
        source = {"ref": "invite", **(source or {})}
    elif get_settings().email_enabled:
        token = email_tokens.issue(db, user, email_tokens.VERIFY_EMAIL)
        verification = account_emails.verification_email(
            user, token, email_tokens.LIFETIMES[email_tokens.VERIFY_EMAIL]
        )

    app_events.record(db, app_events.SIGNUP, user=user, details=source)
    db.commit()
    db.refresh(user)
    if verification is not None:
        background_tasks.add_task(mailer.send, verification)

    logger.info(f"New user registered: {user.user_id}")

    return user_to_response(user)


@router.post("/auth/password-reset", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("10/hour")
def request_password_reset(
    request: Request,
    payload: PasswordResetRequest,
    db: DbSession,
    background_tasks: BackgroundTasks,
):
    """
    Email a link to choose a new password. The answer is the same whether or
    not an account uses the address, so it tells nobody who has one.
    """
    if not get_settings().email_enabled:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NO_EMAIL)
    user = get_user_by_email(db, payload.email)
    if user is not None and user.is_active:
        token = email_tokens.issue(db, user, email_tokens.RESET_PASSWORD)
        db.commit()
        background_tasks.add_task(
            mailer.send,
            account_emails.password_reset_email(
                user, token, email_tokens.LIFETIMES[email_tokens.RESET_PASSWORD]
            ),
        )
        logger.info(f"Password reset link issued for user: {user.user_id}")
    return {"message": "If an account uses this address, we've sent it a reset link."}


@router.post("/auth/password-reset/confirm")
@limiter.limit("10/hour")
def reset_password(
    request: Request,
    payload: PasswordResetConfirm,
    db: DbSession,
    background_tasks: BackgroundTasks,
):
    """
    Set a new password from a reset link, and sign out every session made
    before it. The link works once, and confirms the address.
    """
    # Checked before the link is used, so a short password doesn't spend it.
    if len(payload.new_password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters long",
        )
    user = email_tokens.redeem(db, payload.token, email_tokens.RESET_PASSWORD)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This link has expired or was already used. Request a new one from the sign-in page.",
        )
    now = datetime.utcnow()
    user.password_hash = get_password_hash(payload.new_password)
    user.updated_at = now
    # Whoever knew the old password is signed out everywhere.
    user.sessions_valid_after = now
    email_tokens.revoke_unused(db, user, email_tokens.RESET_PASSWORD)
    if user.email_verified_at is None:
        user.email_verified_at = now
        invitations.accept_waiting(db, user)
    db.commit()
    if get_settings().email_enabled:
        background_tasks.add_task(mailer.send, account_emails.password_changed_email(user, now))
    logger.info(f"Password reset for user: {user.user_id}")
    return {"message": "Your password has been changed."}


@router.post("/auth/verify-email")
@limiter.limit("30/hour")
def verify_email(
    request: Request,
    payload: EmailVerification,
    db: DbSession,
    background_tasks: BackgroundTasks,
):
    """
    Confirm an address from the emailed link; no sign-in needed, as the link
    may be opened on another device. Accepts the invitations waiting for it.
    The first confirmation brings a welcome email; opening the link again
    doesn't.
    """
    user = email_tokens.redeem(db, payload.token, email_tokens.VERIFY_EMAIL)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This link has expired. Sign in to get a new one.",
        )
    first_time = user.email_verified_at is None
    if first_time:
        user.email_verified_at = datetime.utcnow()
    accepted = invitations.accept_waiting(db, user)
    db.commit()
    if first_time and get_settings().email_enabled:
        background_tasks.add_task(mailer.send, account_emails.welcome_email(user))
    logger.info(f"Email confirmed for user: {user.user_id}")
    return {"email": user.email, "surveys_added": len(accepted)}


@router.post("/users/me/verification-email")
@limiter.limit("5/hour")
def send_verification_email(
    request: Request,
    current_user: CurrentUser,
    db: DbSession,
    background_tasks: BackgroundTasks,
):
    """Email a new link to confirm the signed-in user's address."""
    if current_user.email_verified_at is not None:
        return {"email_verified": True}
    if not get_settings().email_enabled:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NO_EMAIL)
    token = email_tokens.issue(db, current_user, email_tokens.VERIFY_EMAIL)
    db.commit()
    background_tasks.add_task(
        mailer.send,
        account_emails.verification_email(
            current_user, token, email_tokens.LIFETIMES[email_tokens.VERIFY_EMAIL]
        ),
    )
    return {"email_verified": False, "sent_to": current_user.email}


@router.post("/auth/login", response_model=Token)
@limiter.limit("10/minute")
def login(
    request: Request,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: DbSession,
):
    """
    Login with email and password.

    Returns a JWT access token for authenticating subsequent requests.
    The token should be included in the Authorization header as: Bearer <token>
    """
    user = authenticate_user(db, form_data.username, form_data.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled")

    # Update last login timestamp
    user.last_login_at = datetime.utcnow()
    app_events.record(db, app_events.LOGIN, user=user)
    db.commit()

    # Create access token
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": str(user.user_id), "email": user.email}, expires_delta=access_token_expires
    )

    logger.info(f"User logged in: {user.user_id}")

    return {"access_token": access_token, "token_type": "bearer"}


@router.post("/auth/login/json", response_model=Token)
@limiter.limit("10/minute")
def login_json(request: Request, credentials: UserLogin, db: DbSession):
    """
    Alternative login endpoint accepting JSON body.
    Useful for frontend applications that prefer JSON over form data.
    """
    email = credentials.email
    password = credentials.password
    user = authenticate_user(db, email, password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled")

    # Update last login timestamp
    user.last_login_at = datetime.utcnow()
    app_events.record(db, app_events.LOGIN, user=user)
    db.commit()

    # Create access token
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": str(user.user_id), "email": user.email}, expires_delta=access_token_expires
    )

    return {"access_token": access_token, "token_type": "bearer"}


# =============================================================================
# User Profile Endpoints
# =============================================================================


@router.get("/users/me", response_model=UserResponse)
def get_current_user_profile(current_user: CurrentUser):
    """
    Get the current authenticated user's profile.
    """
    return user_to_response(current_user)


@router.put("/users/me", response_model=UserResponse)
def update_current_user_profile(
    user_update: UserUpdate,
    current_user: CurrentUser,
    db: DbSession,
):
    """
    Update the current user's profile.
    """
    # Check username uniqueness if being changed
    username = current_user.username
    if user_update.username is not None and user_update.username != username:
        username = _clean_username(user_update.username)
        existing = get_user_by_username(db, username)
        if existing and existing.user_id != current_user.user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Username already taken"
            )
    _check_full_name(user_update.full_name)
    current_user.username = username

    if user_update.full_name is not None:
        current_user.full_name = user_update.full_name

    if user_update.preferences is not None:
        changes = user_update.preferences.model_dump(exclude_none=True)
        # A new dict, so SQLAlchemy sees the JSON column change.
        current_user.preferences = {**user_preferences(current_user).model_dump(), **changes}

    current_user.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(current_user)

    return user_to_response(current_user)


@router.delete("/users/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_current_user(current_user: CurrentUser, db: DbSession):
    """
    Delete the current user's account, and every survey they own with all its
    data, for the people it was shared with too. Surveys others shared with
    them stay; they only lose access.

    WARNING: This action is permanent and cannot be undone.
    """
    owned = db.query(SurveyConfig).filter(SurveyConfig.user_id == current_user.user_id).all()
    for survey in owned:
        delete_survey_and_data(db, survey)
        app_events.record(db, app_events.SURVEY_DELETED, survey_id=survey.survey_id)
    app_events.record(db, app_events.ACCOUNT_DELETED)
    user_id = current_user.user_id
    db.delete(current_user)
    db.commit()
    logger.info(f"User account deleted: {user_id}, with the {len(owned)} surveys it owned")
    return


# =============================================================================
# Kobo API Key Management Endpoints
# =============================================================================


@router.put("/users/me/kobo-api-key", response_model=UserResponse)
def set_kobo_api_key(
    api_key_data: KoboApiKeyUpdate,
    current_user: CurrentUser,
    db: DbSession,
):
    """
    Set or update the Kobo API key for the current user.

    The API key is encrypted before storage and never exposed in API responses.
    """
    if not api_key_data.kobo_api_token or len(api_key_data.kobo_api_token.strip()) < 10:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid API token format"
        )

    # Encrypt and store the API key
    current_user.kobo_api_token_encrypted = encrypt_api_key(api_key_data.kobo_api_token.strip())
    current_user.updated_at = datetime.utcnow()
    app_events.record(db, app_events.KOBO_CONNECTED, user=current_user)
    kobo_updates.resume_for_owner(db, current_user)
    db.commit()
    db.refresh(current_user)

    logger.info(f"Kobo API key updated for user: {current_user.user_id}")

    return user_to_response(current_user)


@router.delete("/users/me/kobo-api-key", response_model=UserResponse)
def delete_kobo_api_key(current_user: CurrentUser, db: DbSession):
    """
    Remove the Kobo API key for the current user.
    """
    current_user.kobo_api_token_encrypted = None
    current_user.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(current_user)

    logger.info(f"Kobo API key removed for user: {current_user.user_id}")

    return user_to_response(current_user)


def normalize_kobo_api_url(raw: str) -> str:
    """
    The API address for whatever server address the user gives.

    People paste what they have: the address bar of their Kobo project
    (`https://eu.kobotoolbox.org/#/forms/a...`), the bare host, or the API URL.
    Kobo serves its v2 API at the root of the host, so keep only the scheme
    and host and add `/api/v2`.
    """
    text = (raw or "").strip()
    if not text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Enter your Kobo server address."
        )
    if "://" not in text:
        text = f"https://{text}"
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or " " in parsed.netloc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="That doesn't look like a server address, e.g. https://kobo.example.org",
        )
    api_url = f"{parsed.scheme}://{parsed.netloc}/api/v2"
    _require_callable(api_url)
    return api_url


def _require_callable(api_url: str) -> None:
    """A 400 saying why, unless the server may call this address (services/kobo_servers.py)."""
    try:
        check_kobo_server(api_url)
    except KoboServerRejected as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def verify_kobo_token(api_url: str, api_token: str) -> dict | None:
    """
    Ask Kobo whether it accepts this key, and who it belongs to.

    Raises an HTTPException a person can act on when Kobo says no or can't be
    reached. Returns the Kobo account (username, email, organization) when Kobo
    shares it, otherwise None -- the key is still good.
    """
    base_url = api_url.rstrip("/")
    host = urlparse(base_url).netloc or base_url
    headers = {"Authorization": f"Token {api_token}"}

    try:
        # /assets/?limit=0 exists on every Kobo deployment, so it is the check.
        # Not followed elsewhere: the address was checked, where it sends us wasn't.
        session = kobo_session()
        response = session.get(
            f"{base_url}/assets/",
            params={"limit": 0},
            headers=headers,
            timeout=10,
            allow_redirects=False,
        )
    except requests.exceptions.Timeout as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=f"{host} took too long to answer. Try again in a moment.",
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not reach a Kobo server at {host}. Check the server address.",
        ) from exc

    if response.status_code in (401, 403):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"{host} didn't accept that API key. Copy it again from Kobo, and check "
                "it comes from the same server you picked."
            ),
        )
    if response.status_code == 404:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No Kobo API found at {host}. Check the server address.",
        )
    if 300 <= response.status_code < 400:
        # e.g. the retired kobo.humanitarianresponse.info, now eu.kobotoolbox.org
        moved_to = urlparse(response.headers.get("Location") or "").netloc
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"{host} has moved to {moved_to}. Use that address instead."
                if moved_to and moved_to != host
                else f"No Kobo API found at {host}. Check the server address."
            ),
        )
    if not response.ok:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"{host} answered with an error ({response.status_code}). Try again in a moment.",
        )

    # Who the key belongs to is a courtesy; the key is valid either way.
    try:
        me = session.get(f"{base_url}/users/me/", headers=headers, timeout=5, allow_redirects=False)
        if me.status_code == 200:
            data = me.json()
            return {
                "username": data.get("username"),
                "email": data.get("email"),
                "organization": data.get("organization", ""),
            }
    except (requests.RequestException, ValueError):
        return None
    return None


@router.put("/users/me/kobo-connection")
def set_kobo_connection(
    payload: KoboConnectionUpdate,
    current_user: CurrentUser,
    db: DbSession,
):
    """
    Connect the user's Kobo account: server and API key together.

    Both are checked against Kobo first and saved only if Kobo accepts the key,
    so a typo never replaces a connection that worked. Saving them separately
    is what let a server address sit unsaved while the key was saved against
    the default server.
    """
    api_url = normalize_kobo_api_url(payload.kobo_api_url)
    api_token = (payload.kobo_api_token or "").strip()
    if len(api_token) < 10:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="That's too short to be a Kobo API key. Copy the whole key from Kobo.",
        )

    kobo_user = verify_kobo_token(api_url, api_token)

    current_user.kobo_api_url = api_url
    current_user.kobo_api_token_encrypted = encrypt_api_key(api_token)
    current_user.updated_at = datetime.utcnow()
    app_events.record(db, app_events.KOBO_CONNECTED, user=current_user, details={"server": api_url})
    # Their surveys' automatic updates that stopped for want of a key start again.
    kobo_updates.resume_for_owner(db, current_user)
    db.commit()
    db.refresh(current_user)

    logger.info(f"Kobo connection saved for user: {current_user.user_id} ({api_url})")

    return {"user": user_to_response(current_user), "kobo_user": kobo_user}


@router.get("/users/me/kobo-api-key/test")
def test_kobo_api_key(current_user: CurrentUser, db: DbSession):
    """
    Test the current user's Kobo API key by making a test request to the Kobo API.

    Returns information about the authenticated Kobo user if the key is valid.
    """
    api_token = get_user_kobo_token(current_user)

    if not api_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No Kobo API key configured. Please set your API key first.",
        )

    kobo_api_url = user_server(current_user)
    _require_callable(kobo_api_url)
    kobo_user = verify_kobo_token(kobo_api_url, api_token)
    return {"status": "success", "message": "Kobo API key is valid", "kobo_user": kobo_user}


# =============================================================================
# Password Management
# =============================================================================


@router.put("/users/me/password")
def change_password(
    payload: PasswordChange,
    current_user: CurrentUser,
    db: DbSession,
    background_tasks: BackgroundTasks,
):
    """
    Change the current user's password.

    Credentials are read from the JSON body, never the query string.
    """
    current_password = payload.current_password
    new_password = payload.new_password
    if current_user.password_hash is None:
        # Signs in only with Google or Microsoft: a password is set the way a
        # forgotten one is reset, which proves the mailbox is theirs.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your account has no password yet. Set one with the link we email you.",
        )
    # Verify current password
    if not verify_password(current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect"
        )

    # Validate new password
    if len(new_password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be at least 8 characters long",
        )

    # Update password
    now = datetime.utcnow()
    current_user.password_hash = get_password_hash(new_password)
    current_user.updated_at = now
    api_tokens.revoke_all(db, current_user.user_id, now)
    db.commit()
    if get_settings().email_enabled:
        background_tasks.add_task(
            mailer.send, account_emails.password_changed_email(current_user, now)
        )

    logger.info(f"Password changed for user: {current_user.user_id}")

    return {"message": "Password updated successfully"}
