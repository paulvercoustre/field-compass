"""
Authentication and encryption services.
Handles JWT tokens, password hashing, and Kobo API key encryption.
"""

import base64
import calendar
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from passlib.context import CryptContext
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.models import User
from services.app_events import can_view_usage, mark_active
from services.database import DbSession
from settings import SettingsError, get_settings

# =============================================================================
# Configuration from environment
# =============================================================================

# JWT Configuration
_settings = get_settings()
SECRET_KEY = _settings.jwt_secret_key
ALGORITHM = "HS256"

# The default and the .env.example placeholder are in a public repository:
# anyone could sign a token for any account with them.
_PUBLIC_SECRETS = {"change-this-secret-in-production-please", "generate_me_openssl_rand_hex_32"}
if SECRET_KEY in _PUBLIC_SECRETS and not _settings.is_development:
    raise SettingsError(
        "JWT_SECRET_KEY is not set, or is the example value: set it to a secret of its own "
        "(openssl rand -hex 32). Only development runs without one."
    )
ACCESS_TOKEN_EXPIRE_MINUTES = _settings.jwt_expire_minutes  # Default: 2 hours

# Encryption key for Kobo API tokens
# In production, this should be a proper 32-byte Fernet key
_ENCRYPTION_KEY = _settings.encryption_key
if _ENCRYPTION_KEY:
    # Use provided key directly (must be valid Fernet key)
    FERNET_KEY = _ENCRYPTION_KEY.encode() if isinstance(_ENCRYPTION_KEY, str) else _ENCRYPTION_KEY
else:
    # Derive a key from JWT_SECRET_KEY for development
    # This ensures consistent encryption even if no ENCRYPTION_KEY is set
    key_bytes = hashlib.sha256(SECRET_KEY.encode()).digest()
    FERNET_KEY = base64.urlsafe_b64encode(key_bytes)
    if not _settings.is_development:
        # Stored Kobo and AI provider keys are then tied to the JWT secret:
        # rotating it would make every one of them unreadable.
        logging.getLogger(__name__).error(
            "ENCRYPTION_KEY is not set: stored API keys are encrypted with a key derived "
            "from JWT_SECRET_KEY, and rotating that secret will make them unreadable."
        )

# =============================================================================
# Security instances
# =============================================================================

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")
fernet = Fernet(FERNET_KEY)


# =============================================================================
# Pydantic models for auth
# =============================================================================


class Token(BaseModel):
    access_token: str
    token_type: str


class TokenData(BaseModel):
    user_id: str | None = None
    email: str | None = None
    # When the token was issued, in whole seconds; None for tokens from before
    # it was recorded.
    issued_at: int | None = None


# The "Last updated" date of the terms of service and the data processing
# agreement (site/terms/, site/dpa/). Change it when either changes, so each
# account records which version it accepted.
TERMS_VERSION = "2026-12-26"


# What their columns hold (database/models.py).
MAX_USERNAME = 100
MAX_FULL_NAME = 255


class UserCreate(BaseModel):
    email: str
    # Left out by the sign-up form: made from the address (unique_username).
    username: str | None = None
    password: str
    full_name: str | None = None
    # The sign-up form's checkbox: the terms of service and, for the user's
    # organisation, the data processing agreement.
    accept_terms: bool = False
    # Campaign tags the marketing site passed along (utm_source, ref...)
    signup_source: dict[str, str] | None = None
    # Signing up from a survey invitation: the link reached this address.
    invite_token: str | None = None


class UserLogin(BaseModel):
    email: str
    password: str


class UserPreferences(BaseModel):
    """How the app behaves for a user; stored in users.preferences, unset keys take these defaults."""

    # After a decision on the Submissions page, open the next submission.
    auto_advance: bool = True
    # A/N/H to decide and J/K to move on the Submissions page.
    review_shortcuts: bool = True


class UserPreferencesUpdate(BaseModel):
    auto_advance: bool | None = None
    review_shortcuts: bool | None = None


def user_preferences(user: User) -> UserPreferences:
    """The user's preferences, with defaults for anything never set."""
    stored = user.preferences if isinstance(user.preferences, dict) else {}
    known = {key: value for key, value in stored.items() if key in UserPreferences.model_fields}
    return UserPreferences(**known)


class UserResponse(BaseModel):
    user_id: str
    email: str
    username: str
    full_name: str | None
    has_kobo_api_key: bool
    kobo_api_url: str
    is_active: bool
    is_admin: bool
    can_view_usage: bool = False
    email_verified: bool = False
    # Whether it can sign in with a password, and the providers it can sign in with.
    has_password: bool = True
    sign_in_methods: list[str] = []
    created_at: datetime
    last_login_at: datetime | None
    preferences: UserPreferences = UserPreferences()

    class Config:
        from_attributes = True


class UserUpdate(BaseModel):
    # The Kobo server is saved with its key, once Kobo accepts both
    # (PUT /users/me/kobo-connection), never on its own.
    username: str | None = None
    full_name: str | None = None
    # Only the preferences given change.
    preferences: UserPreferencesUpdate | None = None


class KoboApiKeyUpdate(BaseModel):
    kobo_api_token: str


class KoboConnectionUpdate(BaseModel):
    """Server and API key, saved together and only once Kobo accepts them."""

    kobo_api_url: str
    kobo_api_token: str


class PasswordChange(BaseModel):
    """Password change payload.

    Declared as a Pydantic model so FastAPI reads these from the JSON request
    BODY. As bare `str` parameters they were query parameters, which put both
    passwords in the URL -- and therefore into access logs, proxy logs and
    browser history.
    """

    current_password: str
    new_password: str


class PasswordResetRequest(BaseModel):
    email: str


class PasswordResetConfirm(BaseModel):
    token: str
    new_password: str


class EmailVerification(BaseModel):
    token: str


# =============================================================================
# Password hashing functions
# =============================================================================


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash."""
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """Hash a password for storing."""
    return pwd_context.hash(password)


# =============================================================================
# API Key encryption functions
# =============================================================================


def encrypt_api_key(api_key: str) -> str:
    """Encrypt a Kobo API key for storage."""
    return fernet.encrypt(api_key.encode()).decode()


def decrypt_api_key(encrypted_key: str) -> str:
    """Decrypt a stored Kobo API key."""
    return fernet.decrypt(encrypted_key.encode()).decode()


# =============================================================================
# JWT functions
# =============================================================================


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    """Create a JWT access token."""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    # "iat" lets a password reset end every sign-in made before it.
    to_encode.update({"exp": expire, "iat": int(datetime.now(UTC).timestamp())})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def decode_access_token(token: str) -> TokenData | None:
    """Decode and validate a JWT access token."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if "use" in payload:
            return None
        user_id = payload.get("sub")
        email = payload.get("email")
        issued_at = payload.get("iat")
        if user_id is None:
            return None
        return TokenData(
            user_id=user_id,
            email=email,
            issued_at=issued_at if isinstance(issued_at, int) else None,
        )
    except jwt.PyJWTError:
        return None


def signed_in_before_cutoff(user: User, issued_at: int | None) -> bool:
    """
    Whether a token predates the user's last password reset, and so no longer
    works. Compared in whole seconds, as tokens record them: a sign-in in the
    same second as the reset still works, so the one just made is never lost.
    """
    cutoff = user.sessions_valid_after
    if cutoff is None:
        return False
    if cutoff.tzinfo is not None:
        cutoff = cutoff.astimezone(UTC).replace(tzinfo=None)
    return issued_at is None or issued_at < calendar.timegm(cutoff.timetuple())


# =============================================================================
# User authentication functions
# =============================================================================


def authenticate_user(db: Session, email: str, password: str) -> User | None:
    """Authenticate a user by email and password."""
    user = get_user_by_email(db, email)
    # An account that signs in only with Google or Microsoft has no password.
    if not user or not user.password_hash:
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def get_user_by_id(db: Session, user_id: str) -> User | None:
    """Get a user by their ID."""
    from uuid import UUID

    try:
        user_uuid = UUID(user_id)
        return db.query(User).filter(User.user_id == user_uuid).first()
    except ValueError:
        return None


def get_user_by_email(db: Session, email: str) -> User | None:
    """Get a user by their email.

    Registration stores the address lower-cased and stripped, so every lookup
    has to normalise the same way. It did not, which broke two things: signing
    in with the capitalisation you typed at signup returned "Incorrect email or
    password", and registering a second account with different capitalisation
    slipped past the duplicate check and then hit the UNIQUE constraint on
    users.email, surfacing as a 500.
    """
    if email is None:
        return None
    return db.query(User).filter(User.email == email.lower().strip()).first()


def get_user_by_username(db: Session, username: str) -> User | None:
    """Get a user by their username."""
    return db.query(User).filter(User.username == username).first()


# =============================================================================
# FastAPI dependencies
# =============================================================================


def get_current_user(token: Annotated[str, Depends(oauth2_scheme)], db: DbSession) -> User:
    """
    FastAPI dependency to get the current authenticated user.
    Raises 401 if token is invalid or user not found.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    token_data = decode_access_token(token)
    if token_data is None or token_data.user_id is None:
        raise credentials_exception

    user = get_user_by_id(db, token_data.user_id)
    if user is None or signed_in_before_cutoff(user, token_data.issued_at):
        raise credentials_exception

    if user.is_active:
        mark_active(db, user)

    return user


def get_current_active_user(current_user: Annotated[User, Depends(get_current_user)]) -> User:
    """
    FastAPI dependency to get the current active user.
    Raises 400 if user is inactive.
    """
    if not current_user.is_active:
        raise HTTPException(status_code=400, detail="Inactive user")
    return current_user


# =============================================================================
# Kobo API key helpers
# =============================================================================


# The signed-in, active user: `current_user: CurrentUser`.
CurrentUser = Annotated[User, Depends(get_current_active_user)]


def get_user_kobo_token(user: User) -> str | None:
    """
    Get the decrypted Kobo API token for a user.
    Returns None if user has no token configured.
    """
    if not user.kobo_api_token_encrypted:
        return None
    try:
        return decrypt_api_key(user.kobo_api_token_encrypted)
    except (InvalidToken, ValueError):
        # Encrypted under a different key: as good as no token.
        return None


def user_to_response(user: User) -> dict:
    """Convert a User model to a UserResponse dictionary."""
    return {
        "user_id": str(user.user_id),
        "email": user.email,
        "username": user.username,
        "full_name": user.full_name,
        "has_kobo_api_key": bool(user.kobo_api_token_encrypted),
        "kobo_api_url": user.kobo_api_url or "https://kf.kobotoolbox.org/api/v2",
        "is_active": user.is_active,
        "is_admin": user.is_admin,
        "can_view_usage": can_view_usage(user),
        "email_verified": user.email_verified_at is not None,
        "has_password": user.password_hash is not None,
        "sign_in_methods": sorted(identity.provider for identity in user.identities),
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        "preferences": user_preferences(user).model_dump(),
    }
