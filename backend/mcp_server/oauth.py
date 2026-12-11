"""
OAuth for web connectors (Claude.ai, ChatGPT): Field Compass as the
authorization server of its own MCP endpoint, through the MCP SDK.

1. The app registers itself (``/api/oauth/register``, RFC 7591).
2. It sends the user to ``/api/oauth/authorize``, which, after the SDK has
   checked the client, its redirect address and PKCE, hands over to the
   consent page in the app (``/connect-assistant``) with the request sealed:
   the session there is a token the server can't see, so the page asks.
3. The user, signed in, allows it: ``POST /api/oauth/assistant/approve`` makes
   a code, once and for a few minutes, and returns where to send them.
4. The app swaps the code, with its PKCE verifier, for an access token (an
   hour) and a refresh token (30 days, replaced at each use), kept hashed in
   ``api_tokens`` like personal tokens. Account Settings lists the app; revoking
   it ends both. A replaced refresh token still works for a minute, for an app
   that never got the reply; after that, using it disconnects the app.

Personal access tokens keep working on the same endpoint: an access token
is either kind.
"""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlparse
from uuid import UUID

import anyio.to_thread
from limits import parse
from limits.storage import storage_from_string
from limits.strategies import MovingWindowRateLimiter
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    IdentityAssertionParams,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from sqlalchemy.orm import Session

from database.models import ApiToken, OAuthClient, OAuthCode, User
from services import api_tokens
from services.auth import decrypt_api_key, encrypt_api_key
from services.database import SessionLocal
from services.email_tokens import naive_utc
from services.sign_in import seal, unseal
from settings import get_settings

ACCESS_LIFETIME = timedelta(hours=1)
REFRESH_LIFETIME = timedelta(days=30)
# How long a refresh token still works once replaced: an app retries a refresh
# whose reply was lost, or refreshes twice at once.
REFRESH_RETRY = timedelta(seconds=60)
CODE_LIFETIME = timedelta(minutes=5)
REQUEST_LIFETIME = timedelta(minutes=15)
REQUEST_USE = "mcp_authorize"
CONSENT_PATH = "/connect-assistant"

_BIDI_AND_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]+")
_ALLOWED_CLIENT_FIELDS = frozenset(
    {
        "client_id",
        "client_secret",
        "client_id_issued_at",
        "client_secret_expires_at",
        "redirect_uris",
        "token_endpoint_auth_method",
        "grant_types",
        "response_types",
        "client_name",
        "client_uri",
        "logo_uri",
        "scope",
        "contacts",
        "tos_uri",
        "policy_uri",
        "jwks_uri",
        "software_id",
        "software_version",
    }
)
_BOUNDED_CLIENT_STRINGS = frozenset(
    {
        "client_name",
        "client_uri",
        "logo_uri",
        "tos_uri",
        "policy_uri",
        "software_id",
        "software_version",
    }
)

_consent_storage = storage_from_string(get_settings().ratelimit_storage_uri)
_consent_limiter = MovingWindowRateLimiter(_consent_storage)
_CONSENT_ONCE = parse("1/hour")


def reset_consent_limits() -> None:
    """Clear in-memory one-time consent jti state (used by test fixtures)."""
    reset = getattr(_consent_storage, "reset", None)
    if callable(reset):
        reset()


def _session() -> Session:
    return SessionLocal()


def _local(host: str | None) -> bool:
    return host in ("localhost", "127.0.0.1", "::1", "[::1]")


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", _BIDI_AND_CONTROL_RE.sub(" ", value)).strip()


def expected_resource() -> str:
    return (get_settings().public_api_url + "/api/mcp").rstrip("/")


def check_redirect_uris(client: OAuthClientInformationFull) -> None:
    """HTTPS, or a desktop app's own machine: nowhere else may receive a code."""
    uris = client.redirect_uris or []
    if not uris:
        raise RegistrationError("invalid_redirect_uri", "At least one redirect address is required")
    for uri in uris:
        parsed = urlparse(str(uri))
        if parsed.username or parsed.password or parsed.fragment:
            raise RegistrationError(
                "invalid_redirect_uri",
                f"Redirect addresses may not include credentials or fragments: {uri}",
            )
        if parsed.scheme == "https" or (parsed.scheme == "http" and _local(parsed.hostname)):
            continue
        raise RegistrationError(
            "invalid_redirect_uri", f"Redirect addresses must use HTTPS (or localhost): {uri}"
        )


def client_label(client: OAuthClientInformationFull | dict[str, Any]) -> str:
    info = client if isinstance(client, dict) else client.model_dump(mode="json")
    name = _clean_text(str(info.get("client_name") or ""))
    if name:
        return name[:80]
    uris = info.get("redirect_uris") or []
    host = urlparse(str(uris[0])).hostname if uris else None
    clean_host = _clean_text(host) if host else ""
    return clean_host[:80] or "An AI app"


# --------------------------------------------------------------------------
# Consent: what the page shows, and what Allow and Deny do
# --------------------------------------------------------------------------


def read_request(sealed: str) -> dict[str, Any] | None:
    """A sealed authorization request with its client, or None if forged, stale, spent or unknown."""
    claims = unseal(sealed, REQUEST_USE)
    if claims is None:
        return None
    jti = claims.get("jti")
    if not jti or not _consent_limiter.test(_CONSENT_ONCE, "oauth_consent_jti", str(jti)):
        return None
    with _session() as db:
        client = db.query(OAuthClient).filter(OAuthClient.client_id == claims["client_id"]).first()
        if client is None:
            return None
        return {**claims, "client_name": client_label(client.client_info)}


def describe(sealed: str) -> dict[str, Any] | None:
    request = read_request(sealed)
    if request is None:
        return None
    parsed = urlparse(request["redirect_uri"])
    host = parsed.hostname or ""
    if parsed.port is not None:
        default_port = 443 if parsed.scheme == "https" else 80 if parsed.scheme == "http" else None
        if parsed.port != default_port:
            host = f"{host}:{parsed.port}"
    return {
        "client_name": request["client_name"],
        "redirect_host": host,
        "scopes": request["scopes"],
    }


def _redirect(request: dict[str, Any], **params: str | None) -> str:
    return construct_redirect_uri(request["redirect_uri"], **params)


def approve(db: Session, user: User, sealed: str) -> str | None:
    """Make a code for this user and return where to send them; None for a bad or spent request."""
    request = read_request(sealed)
    if request is None:
        return None
    if not _consent_limiter.hit(_CONSENT_ONCE, "oauth_consent_jti", str(request["jti"])):
        return None
    raw = secrets.token_urlsafe(32)
    db.add(
        OAuthCode(
            code_hash=api_tokens.hash_token(raw),
            client_id=request["client_id"],
            user_id=user.user_id,
            redirect_uri=request["redirect_uri"],
            redirect_uri_explicit=request["redirect_uri_explicit"],
            code_challenge=request["code_challenge"],
            scopes=" ".join(request["scopes"]),
            resource=request.get("resource"),
            expires_at=datetime.utcnow() + CODE_LIFETIME,
        )
    )
    db.query(OAuthClient).filter(OAuthClient.client_id == request["client_id"]).update(
        {OAuthClient.approved_at: datetime.utcnow()}, synchronize_session=False
    )
    db.commit()
    return _redirect(request, code=raw, state=request.get("state"))


def deny(sealed: str) -> str | None:
    request = read_request(sealed)
    if request is None:
        return None
    if not _consent_limiter.hit(_CONSENT_ONCE, "oauth_consent_jti", str(request["jti"])):
        return None
    return _redirect(
        request,
        error="access_denied",
        error_description="The user did not allow access",
        state=request.get("state"),
    )


# --------------------------------------------------------------------------
# The SDK's provider
# --------------------------------------------------------------------------


def _access(token: ApiToken, user: User, raw: str) -> AccessToken:
    return AccessToken(
        token=raw,
        client_id=token.client_id or f"pat:{token.token_id}",
        scopes=token.scopes.split(),
        expires_at=_expires(token.expires_at),
        subject=str(user.user_id),
        claims={"token_id": str(token.token_id), "kind": token.kind},
    )


def _epoch(value: datetime) -> float:
    """Seconds since the epoch. Stored times are UTC, naive on SQLite: never read as local."""
    return naive_utc(value).replace(tzinfo=UTC).timestamp()


def _expires(value: datetime | None) -> int | None:
    return int(_epoch(value)) if value else None


def _code_valid_for_user(code: OAuthCode, user: User | None, now: datetime) -> bool:
    if user is None or not user.is_active:
        return False
    if code.used_at is not None or naive_utc(code.expires_at) <= now:
        return False
    cutoff = user.sessions_valid_after
    return cutoff is None or naive_utc(code.created_at) >= naive_utc(cutoff)


def _revoke_client_tokens(
    db: Session, user_id: UUID, client_id: str | None, now: datetime | None = None
) -> None:
    if not client_id:
        return
    moment = naive_utc(now) if now else datetime.utcnow()
    db.query(ApiToken).filter(
        ApiToken.user_id == user_id,
        ApiToken.client_id == client_id,
        ApiToken.revoked_at.is_(None),
    ).update({ApiToken.revoked_at: moment}, synchronize_session=False)


def _refreshable(db: Session, token: ApiToken, user: User, now: datetime) -> bool:
    """
    Whether this refresh token buys new ones: it is live, or it was replaced
    within REFRESH_RETRY. Replaced, not revoked: revoking an app leaves it no
    live refresh token, and replacing one leaves its successor.
    """
    if not api_tokens.is_current(token, user, now):
        return False
    if token.revoked_at is None:
        return True
    if now - naive_utc(token.revoked_at) > REFRESH_RETRY:
        return False
    still_connected = (
        db.query(ApiToken.token_id)
        .filter(
            ApiToken.user_id == token.user_id,
            ApiToken.client_id == token.client_id,
            ApiToken.kind == api_tokens.OAUTH_REFRESH,
            ApiToken.revoked_at.is_(None),
        )
        .first()
    )
    return still_connected is not None


class FieldCompassOAuth:
    """OAuthAuthorizationServerProvider for the MCP SDK; every method runs its DB work in a thread."""

    # --- clients ---

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        def load() -> OAuthClientInformationFull | None:
            with _session() as db:
                row = db.query(OAuthClient).filter(OAuthClient.client_id == client_id).first()
                if row is None:
                    return None
                info = dict(row.client_info)
                encrypted = info.pop("client_secret_encrypted", None)
                if encrypted:
                    info["client_secret"] = decrypt_api_key(str(encrypted))
                return OAuthClientInformationFull.model_validate(info)

        return await anyio.to_thread.run_sync(load)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        check_redirect_uris(client_info)
        raw_info = client_info.model_dump(mode="json", exclude_none=True)
        stored_info = {k: v for k, v in raw_info.items() if k in _ALLOWED_CLIENT_FIELDS}
        for key in _BOUNDED_CLIENT_STRINGS:
            if isinstance(stored_info.get(key), str):
                stored_info[key] = stored_info[key][:512]
        secret = stored_info.pop("client_secret", None)
        if secret:
            stored_info["client_secret_encrypted"] = encrypt_api_key(str(secret))

        def store() -> None:
            with _session() as db:
                db.add(
                    OAuthClient(
                        client_id=client_info.client_id,
                        client_info=stored_info,
                    )
                )
                db.commit()

        await anyio.to_thread.run_sync(store)

    # --- authorization ---

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource is not None and str(params.resource).rstrip("/") != expected_resource():
            raise AuthorizeError(
                error="invalid_target",
                error_description="Unknown target resource",
            )
        sealed = seal(
            {
                "jti": secrets.token_urlsafe(16),
                "client_id": client.client_id,
                "redirect_uri": str(params.redirect_uri),
                "redirect_uri_explicit": params.redirect_uri_provided_explicitly,
                "code_challenge": params.code_challenge,
                "state": params.state,
                "scopes": params.scopes or [api_tokens.SCOPE],
                "resource": params.resource,
            },
            REQUEST_LIFETIME,
            REQUEST_USE,
        )
        return f"{get_settings().public_app_url}{CONSENT_PATH}?{urlencode({'request': sealed})}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        def load() -> AuthorizationCode | None:
            with _session() as db:
                code = (
                    db.query(OAuthCode)
                    .filter(OAuthCode.code_hash == api_tokens.hash_token(authorization_code))
                    .first()
                )
                if code is None or code.client_id != client.client_id:
                    return None
                user = db.query(User).filter(User.user_id == code.user_id).first()
                if not _code_valid_for_user(code, user, datetime.utcnow()):
                    return None
                return AuthorizationCode(
                    code=authorization_code,
                    scopes=code.scopes.split(),
                    expires_at=_epoch(code.expires_at),
                    client_id=code.client_id,
                    code_challenge=code.code_challenge,
                    redirect_uri=AnyUrl(code.redirect_uri),
                    redirect_uri_provided_explicitly=code.redirect_uri_explicit,
                    resource=code.resource,
                    subject=str(code.user_id),
                )

        return await anyio.to_thread.run_sync(load)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        def exchange() -> OAuthToken:
            with _session() as db:
                now = datetime.utcnow()
                code = (
                    db.query(OAuthCode)
                    .filter(OAuthCode.code_hash == api_tokens.hash_token(authorization_code.code))
                    .first()
                )
                if code is None or code.client_id != client.client_id:
                    raise TokenError("invalid_grant", "This code isn't valid")
                user = db.query(User).filter(User.user_id == code.user_id).first()
                if not _code_valid_for_user(code, user, now) or user is None:
                    raise TokenError("invalid_grant", "This code has expired or is no longer valid")
                consumed = (
                    db.query(OAuthCode)
                    .filter(OAuthCode.code_id == code.code_id, OAuthCode.used_at.is_(None))
                    .update({OAuthCode.used_at: now}, synchronize_session=False)
                )
                if consumed != 1:
                    db.rollback()
                    raise TokenError("invalid_grant", "This code was used already")
                token = _issue_pair(db, user, client, code.scopes)
                db.commit()
                return token

        return await anyio.to_thread.run_sync(exchange)

    # --- refresh ---

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        def load() -> RefreshToken | None:
            with _session() as db:
                token = (
                    db.query(ApiToken)
                    .filter(
                        ApiToken.token_hash == api_tokens.hash_token(refresh_token),
                        ApiToken.kind == api_tokens.OAUTH_REFRESH,
                        ApiToken.client_id == client.client_id,
                    )
                    .first()
                )
                if token is None:
                    return None
                user = db.query(User).filter(User.user_id == token.user_id).first()
                if user is None or not _refreshable(db, token, user, datetime.utcnow()):
                    if token.revoked_at is not None:
                        _revoke_client_tokens(db, token.user_id, token.client_id)
                        db.commit()
                    return None
                return RefreshToken(
                    token=refresh_token,
                    client_id=client.client_id,
                    scopes=token.scopes.split(),
                    expires_at=_expires(token.expires_at),
                    subject=str(user.user_id),
                )

        return await anyio.to_thread.run_sync(load)

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        def exchange() -> OAuthToken:
            with _session() as db:
                now = datetime.utcnow()
                old = (
                    db.query(ApiToken)
                    .filter(
                        ApiToken.token_hash == api_tokens.hash_token(refresh_token.token),
                        ApiToken.kind == api_tokens.OAUTH_REFRESH,
                        ApiToken.client_id == client.client_id,
                    )
                    .first()
                )
                if old is None:
                    raise TokenError("invalid_grant", "This refresh token no longer works")
                user = db.query(User).filter(User.user_id == old.user_id).first()
                if user is None or not _refreshable(db, old, user, now):
                    if old.revoked_at is not None:
                        _revoke_client_tokens(db, old.user_id, client.client_id, now)
                        db.commit()
                    raise TokenError("invalid_grant", "This refresh token no longer works")
                # Replace it in one conditional update, so of two refreshes racing
                # with it only one does; the other then counts as a retry.
                replaced = (
                    db.query(ApiToken)
                    .filter(ApiToken.token_id == old.token_id, ApiToken.revoked_at.is_(None))
                    .update({ApiToken.revoked_at: now}, synchronize_session=False)
                )
                if replaced != 1:
                    db.refresh(old)
                    if not _refreshable(db, old, user, now):
                        _revoke_client_tokens(db, old.user_id, client.client_id, now)
                        db.commit()
                        raise TokenError("invalid_grant", "This refresh token was used already")
                granted = old.scopes.split()
                wanted = [scope for scope in scopes if scope in granted] or granted
                token = _issue_pair(
                    db, user, client, " ".join(wanted), last_used_at=old.last_used_at
                )
                db.commit()
                return token

        return await anyio.to_thread.run_sync(exchange)

    # --- access ---

    async def load_access_token(self, token: str) -> AccessToken | None:
        def load() -> AccessToken | None:
            with _session() as db:
                found = api_tokens.verify(db, token)  # a personal token, or an OAuth access token
                return _access(*found, token) if found else None

        return await anyio.to_thread.run_sync(load)

    async def exchange_identity_assertion(
        self, client: OAuthClientInformationFull, params: IdentityAssertionParams
    ) -> OAuthToken:
        """Enterprise identity assertions (SEP-990) aren't offered: only a person's own consent."""
        raise TokenError("unsupported_grant_type", "Identity assertions are not accepted")

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        def revoke() -> None:
            with _session() as db:
                row = (
                    db.query(ApiToken)
                    .filter(ApiToken.token_hash == api_tokens.hash_token(token.token))
                    .first()
                )
                if row is None:
                    return
                user = db.query(User).filter(User.user_id == row.user_id).first()
                if user is not None:
                    api_tokens.revoke(db, user, row.token_id)
                    db.commit()

        await anyio.to_thread.run_sync(revoke)


def delete_finished_codes(db: Session, now: datetime | None = None) -> int:
    """Delete authorization codes that were used or expired, in the caller's transaction."""
    moment = naive_utc(now) if now else datetime.utcnow()
    deleted = (
        db.query(OAuthCode)
        .filter((OAuthCode.used_at.is_not(None)) | (OAuthCode.expires_at <= moment))
        .delete(synchronize_session=False)
    )
    return int(deleted)


def delete_abandoned_clients(db: Session, now: datetime | None = None) -> int:
    """
    Delete app registrations nobody allowed within 30 days. One that somebody
    did allow stays: the app keeps its client id, and reconnects with it.
    """
    cutoff = (naive_utc(now) if now else datetime.utcnow()) - timedelta(days=30)
    deleted = (
        db.query(OAuthClient)
        .filter(OAuthClient.created_at < cutoff, OAuthClient.approved_at.is_(None))
        .delete(synchronize_session=False)
    )
    return int(deleted)


def _issue_pair(
    db: Session,
    user: User,
    client: OAuthClientInformationFull,
    scopes: str,
    *,
    last_used_at: datetime | None = None,
) -> OAuthToken:
    """A new access token (an hour) and refresh token (30 days) for the app, as the user."""
    name = client_label(client)
    _, access = api_tokens.issue(
        db,
        user,
        name=name,
        kind=api_tokens.OAUTH_ACCESS,
        lifetime=ACCESS_LIFETIME,
        client_id=client.client_id,
        scopes=scopes,
    )
    _, refresh = api_tokens.issue(
        db,
        user,
        name=name,
        kind=api_tokens.OAUTH_REFRESH,
        lifetime=REFRESH_LIFETIME,
        client_id=client.client_id,
        scopes=scopes,
        last_used_at=last_used_at,
    )
    return OAuthToken(
        access_token=access,
        token_type="Bearer",
        expires_in=int(ACCESS_LIFETIME.total_seconds()),
        refresh_token=refresh,
        scope=scopes,
    )
