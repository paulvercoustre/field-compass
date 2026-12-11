"""
Tokens an AI assistant connects to Field Compass with, over MCP.

A personal access token (``fc_pat_…``) is made in Account Settings and pasted
once into the assistant's configuration (Claude Code, Claude Desktop, Cursor).
OAuth issues the other two kinds to a connector a user approves (Claude.ai,
ChatGPT). Every kind is 32 random bytes stored only as its SHA-256, works
until it expires or is revoked, and stops working when its owner's password
is reset -- as signing in does (``users.sessions_valid_after``).

A token grants what its owner can do, through the MCP tools only: it is not
accepted by the rest of the API.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database.models import ApiToken, OAuthCode, User
from services import app_events
from services.email_tokens import naive_utc

PAT = "pat"
OAUTH_ACCESS = "oauth_access"
OAUTH_REFRESH = "oauth_refresh"
KINDS = (PAT, OAUTH_ACCESS, OAUTH_REFRESH)

PREFIXES = {PAT: "fc_pat_", OAUTH_ACCESS: "fc_oat_", OAUTH_REFRESH: "fc_ort_"}
PAT_LIFETIMES_DAYS = (30, 90, 365)
SCOPE = "checks"


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def issue(
    db: Session,
    user: User,
    *,
    name: str,
    kind: str = PAT,
    lifetime: timedelta | None = None,
    client_id: str | None = None,
    scopes: str = SCOPE,
    last_used_at: datetime | None = None,
) -> tuple[ApiToken, str]:
    """A new token, added to the caller's transaction, and its text: shown once."""
    if kind not in KINDS:
        raise ValueError(f"Unknown token kind {kind!r}")
    raw = PREFIXES[kind] + secrets.token_urlsafe(32)
    token = ApiToken(
        user_id=user.user_id,
        kind=kind,
        name=name.strip()[:255] or "AI assistant",
        token_hash=hash_token(raw),
        hint=raw[-4:],
        client_id=client_id,
        scopes=scopes,
        created_at=datetime.utcnow(),
        last_used_at=naive_utc(last_used_at) if last_used_at else None,
        expires_at=datetime.utcnow() + lifetime if lifetime else None,
    )
    db.add(token)
    if kind == PAT:
        app_events.record(
            db, app_events.MCP_TOKEN_CREATED, user=user, details={"days": _days(lifetime)}
        )
    return token, raw


def _days(lifetime: timedelta | None) -> int | None:
    return lifetime.days if lifetime else None


def is_live(token: ApiToken, user: User, now: datetime | None = None) -> bool:
    return token.revoked_at is None and is_current(token, user, now)


def is_current(token: ApiToken, user: User, now: datetime | None = None) -> bool:
    """Whether the token would work, were it not revoked."""
    now = now or datetime.utcnow()
    if not user.is_active:
        return False
    if token.expires_at is not None and naive_utc(token.expires_at) <= now:
        return False
    cutoff = user.sessions_valid_after
    return cutoff is None or naive_utc(token.created_at) >= naive_utc(cutoff)


def verify(db: Session, raw: str, kind: str | None = None) -> tuple[ApiToken, User] | None:
    """The live token with this text and its owner, or None. Notes its use."""
    if not raw:
        return None
    token = db.query(ApiToken).filter(ApiToken.token_hash == hash_token(raw)).first()
    if token is None or (kind is not None and token.kind != kind):
        return None
    if kind is None and token.kind == OAUTH_REFRESH:
        return None  # a refresh token only buys new tokens, at the token endpoint
    user = db.query(User).filter(User.user_id == token.user_id).first()
    if user is None or not is_live(token, user):
        return None
    touch(db, token, user)
    return token, user


def _touch_refresh(db: Session, token: ApiToken, now: datetime) -> None:
    if token.kind == OAUTH_ACCESS and token.client_id:
        db.query(ApiToken).filter(
            ApiToken.user_id == token.user_id,
            ApiToken.client_id == token.client_id,
            ApiToken.kind == OAUTH_REFRESH,
            ApiToken.revoked_at.is_(None),
        ).update({ApiToken.last_used_at: now}, synchronize_session=False)


def touch(db: Session, token: ApiToken, user: User) -> None:
    """Note the use: at most once a minute, so a busy assistant doesn't write on every call."""
    now = datetime.utcnow()
    try:
        if token.last_used_at is None:
            claimed = (
                db.query(ApiToken)
                .filter(ApiToken.token_id == token.token_id, ApiToken.last_used_at.is_(None))
                .update({ApiToken.last_used_at: now}, synchronize_session=False)
            )
            if claimed:
                token.last_used_at = now
                _touch_refresh(db, token, now)
                app_events.record(
                    db, app_events.MCP_FIRST_USE, user=user, details={"kind": token.kind}
                )
                db.commit()
                return
        if token.last_used_at is None or now - naive_utc(token.last_used_at) > timedelta(minutes=1):
            cutoff = now - timedelta(minutes=1)
            updated = (
                db.query(ApiToken)
                .filter(
                    ApiToken.token_id == token.token_id,
                    ApiToken.last_used_at.is_not(None),
                    ApiToken.last_used_at < cutoff,
                )
                .update({ApiToken.last_used_at: now}, synchronize_session=False)
            )
            if updated:
                token.last_used_at = now
                _touch_refresh(db, token, now)
                db.commit()
    except SQLAlchemyError:
        db.rollback()


def listed(db: Session, user: User) -> list[ApiToken]:
    """The user's live personal tokens and connected apps, newest first, each app once."""
    tokens = (
        db.query(ApiToken)
        .filter(ApiToken.user_id == user.user_id, ApiToken.kind != OAUTH_ACCESS)
        .order_by(ApiToken.created_at.desc())
        .all()
    )
    shown: list[ApiToken] = []
    apps: set[str] = set()
    for token in tokens:
        if not is_live(token, user):
            continue
        # An app can hold several refresh tokens: it connected twice, or
        # refreshed twice at once. Revoking one revokes them all.
        if token.client_id:
            if token.client_id in apps:
                continue
            apps.add(token.client_id)
        shown.append(token)
    return shown


def delete_finished(db: Session, now: datetime | None = None) -> int:
    """
    Delete tokens that no longer work -- expired, revoked, or made before a
    password reset -- in the caller's transaction. The nightly retention task
    runs it, as the privacy notice says: kept until it stops working.
    """
    moment = naive_utc(now) if now else datetime.utcnow()
    inactive_user = (
        db.query(User.user_id)
        .filter(User.user_id == ApiToken.user_id, User.is_active.is_not(True))
        .exists()
    )
    before_reset = (
        db.query(User.user_id)
        .filter(
            User.user_id == ApiToken.user_id,
            User.sessions_valid_after.is_not(None),
            ApiToken.created_at < User.sessions_valid_after,
        )
        .exists()
    )
    deleted = (
        db.query(ApiToken)
        .filter(
            (ApiToken.revoked_at.is_not(None))
            | (ApiToken.expires_at.is_not(None) & (ApiToken.expires_at <= moment))
            | inactive_user
            | before_reset
        )
        .delete(synchronize_session=False)
    )
    return int(deleted)


def revoke_all(db: Session, user_id: UUID, now: datetime | None = None) -> int:
    """Revoke every active token and spend unused OAuth codes for ``user_id``."""
    moment = naive_utc(now) if now else datetime.utcnow()
    revoked = (
        db.query(ApiToken)
        .filter(ApiToken.user_id == user_id, ApiToken.revoked_at.is_(None))
        .update({ApiToken.revoked_at: moment}, synchronize_session=False)
    )
    db.query(OAuthCode).filter(OAuthCode.user_id == user_id, OAuthCode.used_at.is_(None)).update(
        {OAuthCode.used_at: moment}, synchronize_session=False
    )
    return int(revoked)


def revoke(db: Session, user: User, token_id: UUID) -> bool:
    """
    Revoke one of the user's tokens. Revoking a connected app's refresh token
    revokes its access tokens too, so the app is cut off at once.
    """
    token = (
        db.query(ApiToken)
        .filter(ApiToken.token_id == token_id, ApiToken.user_id == user.user_id)
        .first()
    )
    if token is None or token.revoked_at is not None:
        return False
    now = datetime.utcnow()
    token.revoked_at = now
    if token.kind == OAUTH_REFRESH and token.client_id:
        db.query(ApiToken).filter(
            ApiToken.user_id == user.user_id,
            ApiToken.client_id == token.client_id,
            ApiToken.revoked_at.is_(None),
        ).update({ApiToken.revoked_at: now}, synchronize_session=False)
    return True
