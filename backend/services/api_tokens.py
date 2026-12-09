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

from sqlalchemy.orm import Session

from database.models import ApiToken, User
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
    now = now or datetime.utcnow()
    if token.revoked_at is not None or not user.is_active:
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


def touch(db: Session, token: ApiToken, user: User) -> None:
    """Note the use: at most once a minute, so a busy assistant doesn't write on every call."""
    now = datetime.utcnow()
    if token.last_used_at is None:
        app_events.record(db, app_events.MCP_FIRST_USE, user=user, details={"kind": token.kind})
    if token.last_used_at is None or now - naive_utc(token.last_used_at) > timedelta(minutes=1):
        token.last_used_at = now
        db.commit()


def listed(db: Session, user: User) -> list[ApiToken]:
    """The user's live personal tokens and connected apps, newest first."""
    tokens = (
        db.query(ApiToken)
        .filter(ApiToken.user_id == user.user_id, ApiToken.kind != OAUTH_ACCESS)
        .order_by(ApiToken.created_at.desc())
        .all()
    )
    return [token for token in tokens if is_live(token, user)]


def delete_finished(db: Session, now: datetime | None = None) -> int:
    """
    Delete tokens that no longer work -- expired, revoked, or made before a
    password reset -- in the caller's transaction. The nightly retention task
    runs it, as the privacy notice says: kept until it stops working.
    """
    now = now or datetime.utcnow()
    finished = 0
    for token, user in db.query(ApiToken, User).join(User, User.user_id == ApiToken.user_id).all():
        if not is_live(token, user, now):
            db.delete(token)
            finished += 1
    return finished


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
    if token.client_id:
        db.query(ApiToken).filter(
            ApiToken.user_id == user.user_id,
            ApiToken.client_id == token.client_id,
            ApiToken.revoked_at.is_(None),
        ).update({ApiToken.revoked_at: now}, synchronize_session=False)
    return True
