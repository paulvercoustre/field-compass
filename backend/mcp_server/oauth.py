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
   it ends both.

Personal access tokens keep working on the same endpoint: an access token
is either kind.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlparse

import anyio.to_thread
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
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
from services.database import SessionLocal
from services.email_tokens import naive_utc
from services.sign_in import seal, unseal
from settings import get_settings

ACCESS_LIFETIME = timedelta(hours=1)
REFRESH_LIFETIME = timedelta(days=30)
CODE_LIFETIME = timedelta(minutes=5)
REQUEST_LIFETIME = timedelta(minutes=15)
REQUEST_USE = "mcp_authorize"
CONSENT_PATH = "/connect-assistant"


def _session() -> Session:
    return SessionLocal()


def _local(host: str | None) -> bool:
    return host in ("localhost", "127.0.0.1", "::1", "[::1]")


def check_redirect_uris(client: OAuthClientInformationFull) -> None:
    """HTTPS, or a desktop app's own machine: nowhere else may receive a code."""
    for uri in client.redirect_uris or []:
        parsed = urlparse(str(uri))
        if parsed.scheme == "https" or (parsed.scheme == "http" and _local(parsed.hostname)):
            continue
        raise RegistrationError(
            "invalid_redirect_uri", f"Redirect addresses must use HTTPS (or localhost): {uri}"
        )


def client_label(client: OAuthClientInformationFull | dict[str, Any]) -> str:
    info = client if isinstance(client, dict) else client.model_dump(mode="json")
    name = (info.get("client_name") or "").strip()
    if name:
        return name[:80]
    uris = info.get("redirect_uris") or []
    host = urlparse(str(uris[0])).hostname if uris else None
    return host or "An AI app"


# --------------------------------------------------------------------------
# Consent: what the page shows, and what Allow and Deny do
# --------------------------------------------------------------------------


def read_request(sealed: str) -> dict[str, Any] | None:
    """A sealed authorization request with its client, or None if forged, stale or unknown."""
    claims = unseal(sealed, REQUEST_USE)
    if claims is None:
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
    return {
        "client_name": request["client_name"],
        "redirect_host": urlparse(request["redirect_uri"]).netloc,
        "scopes": request["scopes"],
    }


def _redirect(request: dict[str, Any], **params: str | None) -> str:
    return construct_redirect_uri(request["redirect_uri"], **params)


def approve(db: Session, user: User, sealed: str) -> str | None:
    """Make a code for this user and return where to send them; None for a bad request."""
    request = read_request(sealed)
    if request is None:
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
    db.commit()
    return _redirect(request, code=raw, state=request.get("state"))


def deny(sealed: str) -> str | None:
    request = read_request(sealed)
    if request is None:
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


class FieldCompassOAuth:
    """OAuthAuthorizationServerProvider for the MCP SDK; every method runs its DB work in a thread."""

    # --- clients ---

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        def load() -> OAuthClientInformationFull | None:
            with _session() as db:
                row = db.query(OAuthClient).filter(OAuthClient.client_id == client_id).first()
                return OAuthClientInformationFull.model_validate(row.client_info) if row else None

        return await anyio.to_thread.run_sync(load)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        check_redirect_uris(client_info)

        def store() -> None:
            with _session() as db:
                db.add(
                    OAuthClient(
                        client_id=client_info.client_id,
                        client_info=client_info.model_dump(mode="json", exclude_none=True),
                    )
                )
                db.commit()

        await anyio.to_thread.run_sync(store)

    # --- authorization ---

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        sealed = seal(
            {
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
                if code is None or code.client_id != client.client_id or code.used_at is not None:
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
                code = (
                    db.query(OAuthCode)
                    .filter(OAuthCode.code_hash == api_tokens.hash_token(authorization_code.code))
                    .with_for_update()
                    .first()
                )
                if code is None or code.used_at is not None:
                    raise TokenError("invalid_grant", "This code was used already")
                if naive_utc(code.expires_at) < datetime.utcnow():
                    raise TokenError("invalid_grant", "This code has expired")
                code.used_at = datetime.utcnow()
                user = db.query(User).filter(User.user_id == code.user_id).first()
                if user is None or not user.is_active:
                    raise TokenError("invalid_grant", "This account can't be used")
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
                found = api_tokens.verify(db, refresh_token, kind=api_tokens.OAUTH_REFRESH)
                if found is None or found[0].client_id != client.client_id:
                    return None
                token, user = found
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
                found = api_tokens.verify(db, refresh_token.token, kind=api_tokens.OAUTH_REFRESH)
                if found is None or found[0].client_id != client.client_id:
                    raise TokenError("invalid_grant", "This refresh token no longer works")
                old, user = found
                # Each refresh token works once. Consume it in one conditional
                # update, so of two refreshes racing with it only one wins: the
                # other finds it revoked (Postgres re-reads the row once the first
                # commits) and is refused.
                consumed = (
                    db.query(ApiToken)
                    .filter(ApiToken.token_id == old.token_id, ApiToken.revoked_at.is_(None))
                    .update({ApiToken.revoked_at: datetime.utcnow()}, synchronize_session=False)
                )
                if consumed != 1:
                    db.rollback()
                    raise TokenError("invalid_grant", "This refresh token was used already")
                granted = old.scopes.split()
                wanted = [scope for scope in scopes if scope in granted] or granted
                token = _issue_pair(db, user, client, " ".join(wanted))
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
    now = now or datetime.utcnow()
    finished = 0
    for code in db.query(OAuthCode).all():
        if code.used_at is not None or naive_utc(code.expires_at) <= now:
            db.delete(code)
            finished += 1
    return finished


def _issue_pair(
    db: Session, user: User, client: OAuthClientInformationFull, scopes: str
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
    )
    return OAuthToken(
        access_token=access,
        token_type="Bearer",
        expires_in=int(ACCESS_LIFETIME.total_seconds()),
        refresh_token=refresh,
        scope=scopes,
    )
