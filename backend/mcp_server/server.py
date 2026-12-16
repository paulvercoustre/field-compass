"""
The MCP endpoint, ``/api/mcp``, and its OAuth authorization server,
served inside the FastAPI app.

Streamable HTTP, stateless and answering in JSON: the API runs several
worker processes with no sticky sessions, so no request may depend on
another having reached the same process. An assistant authenticates with a
bearer token: a personal access token pasted into its configuration
(services/api_tokens.py), or one a web connector got through OAuth
(oauth.py). Without one the endpoint answers 401 and says where its
protected-resource metadata is.

The SDK serves the OAuth endpoints at fixed paths at its root. Here the
issuer is ``/api/oauth`` -- the app's own pages hold the rest of the
origin, ``/register`` among them -- so those paths are routed in with the
prefix removed. The discovery documents stay at the origin's root, as the
standards place them (Caddy forwards ``/.well-known/oauth-*``).

The SDK's session manager starts once per instance, and the app's lifespan
can run more than once (every test client starts it). So the routes point
at an endpoint whose MCP app is built afresh in each lifespan.
"""

from __future__ import annotations

import base64
import binascii
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlparse

import anyio.to_thread
from fastapi import FastAPI
from limits import parse
from limits.storage import storage_from_string
from limits.strategies import MovingWindowRateLimiter
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.provider import ProviderTokenVerifier
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.requests import Request as StarletteRequest
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from database.models import ApiToken, User
from mcp_server import oauth
from mcp_server.oauth import FieldCompassOAuth, _local
from mcp_server.tools import INSTRUCTIONS, register
from services import api_tokens
from services.rate_limit import _client_key
from settings import get_settings

logger = logging.getLogger(__name__)

MCP_PATH = "/api/mcp"
OAUTH_PREFIX = "/api/oauth"
# Where the protected-resource metadata of MCP_PATH is (RFC 9728).
RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource" + MCP_PATH
ROOT_RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"
SERVER_METADATA_PATH = "/.well-known/oauth-authorization-server"

_MCP_IP_LIMIT = parse("300/minute")
_OAUTH_IP_LIMIT = parse("60/minute")
_REGISTER_IP_LIMIT = parse("20/hour")
_MAX_REGISTER_BYTES = 32_768
_MAX_TOKEN_BODY_BYTES = 65_536


def issuer_url() -> str:
    return get_settings().public_api_url + OAUTH_PREFIX


def _is_https_or_local(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" or (parsed.scheme == "http" and _local(parsed.hostname))


def oauth_enabled() -> bool:
    """Whether OAuth can run: HTTPS everywhere, or plain HTTP on localhost."""
    settings = get_settings()
    return _is_https_or_local(settings.public_api_url) and _is_https_or_local(
        settings.public_app_url
    )


def build_server() -> MCPServer:
    settings = get_settings()
    provider = FieldCompassOAuth()
    resource_url = AnyHttpUrl(settings.public_api_url + MCP_PATH)
    issuer = AnyHttpUrl(issuer_url())
    if oauth_enabled():
        server = MCPServer(
            name="field-compass",
            title="Field Compass",
            instructions=INSTRUCTIONS,
            website_url="https://fieldcompass.org",
            auth_server_provider=provider,
            auth=AuthSettings(
                issuer_url=issuer,
                resource_server_url=resource_url,
                required_scopes=[api_tokens.SCOPE],
                client_registration_options=ClientRegistrationOptions(
                    enabled=True,
                    valid_scopes=[api_tokens.SCOPE, "offline_access"],
                    default_scopes=[api_tokens.SCOPE],
                ),
                revocation_options=RevocationOptions(enabled=True),
                # Personal tokens carry no resource indicator; there is one resource.
                validate_token_resource=False,
            ),
        )
    else:
        logger.warning(
            "Skipping MCP OAuth because API_URL / APP_URL uses plain HTTP on a non-local host "
            "(%s / %s); personal access tokens still work.",
            settings.public_api_url,
            settings.public_app_url,
        )
        server = MCPServer(
            name="field-compass",
            title="Field Compass",
            instructions=INSTRUCTIONS,
            website_url="https://fieldcompass.org",
            token_verifier=ProviderTokenVerifier(provider),
            auth=AuthSettings(
                issuer_url=issuer,
                resource_server_url=resource_url,
                required_scopes=[api_tokens.SCOPE],
                validate_token_resource=False,
            ),
        )
    register(server)
    return server


def build_http_app() -> Starlette:
    return build_server().streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        # Rebinding protection guards servers on a person's own machine; this one
        # is public, behind HTTPS, and every request carries a token.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


async def _read_body_limited(receive: Receive, max_bytes: int) -> bytes | None:
    chunks: list[bytes] = []
    total = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            break
        if message["type"] != "http.request":
            continue
        chunk = message.get("body", b"")
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


def _replay_scope_and_receive(scope: Scope, receive: Receive, body: bytes) -> tuple[Scope, Receive]:
    headers = [
        (key, value) for key, value in scope.get("headers", []) if key.lower() != b"content-length"
    ]
    headers.append((b"content-length", str(len(body)).encode()))
    sent = False

    async def replay() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return {**scope, "headers": headers}, replay


def _decode_basic_client_id(auth_header: str) -> str:
    if not auth_header.startswith("Basic "):
        return ""
    try:
        decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
        if ":" not in decoded:
            return ""
        basic_client_id, _ = decoded.split(":", 1)
        return unquote(basic_client_id)
    except (ValueError, UnicodeDecodeError, binascii.Error):
        return ""


async def _with_basic_client_id(
    scope: Scope, receive: Receive
) -> tuple[Scope, Receive] | JSONResponse:
    """
    Inject ``client_id`` from ``Authorization: Basic`` into urlencoded form bodies
    when omitted so the MCP SDK's ``ClientAuthenticator`` matches RFC 6749/7009.
    """
    if scope.get("method") != "POST":
        return scope, receive
    request = StarletteRequest(scope)
    basic_cid = _decode_basic_client_id(request.headers.get("authorization", ""))
    if not basic_cid:
        return scope, receive
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type and content_type != "application/x-www-form-urlencoded":
        return scope, receive
    body = await _read_body_limited(receive, _MAX_TOKEN_BODY_BYTES)
    if body is None:
        return JSONResponse(
            {"error": "invalid_request", "error_description": "Request body too large"},
            status_code=413,
        )
    params = parse_qs(body.decode("latin-1"), keep_blank_values=True)
    if "client_id" not in params:
        suffix = urlencode({"client_id": basic_cid}).encode()
        body = body + (b"&" if body else b"") + suffix
    return _replay_scope_and_receive(scope, receive, body)


class _Endpoint:
    """What the routes call: the MCP app of the current lifespan."""

    def __init__(self) -> None:
        self.app: Starlette | None = None
        self.ip_limiter: MovingWindowRateLimiter | None = None
        self.__name__ = "mcp_endpoint"  # slowapi names every route's handler

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.forward(scope, receive, send, limit=_MCP_IP_LIMIT, namespace="mcp_ip")

    async def forward(
        self, scope: Scope, receive: Receive, send: Send, *, limit: Any, namespace: str
    ) -> None:
        if self.app is None:
            response = JSONResponse({"detail": "MCP is starting"}, status_code=503)
            await response(scope, receive, send)
            return
        if scope["type"] == "http" and self.ip_limiter is not None:
            key = _client_key(StarletteRequest(scope))
            if not self.ip_limiter.hit(limit, namespace, key):
                response = JSONResponse({"detail": "Too many requests"}, status_code=429)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


ENDPOINT = _Endpoint()


class _RewritePath:
    """Calls ``app`` as if the request were for ``path``."""

    def __init__(self, path: str, app: ASGIApp) -> None:
        self.path = path
        self.app = app
        self.__name__ = "mcp_rewrite_endpoint"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app({**scope, "path": self.path, "raw_path": self.path.encode()}, receive, send)


def _oauth_disabled_response() -> JSONResponse:
    return JSONResponse(
        {
            "error": "invalid_request",
            "error_description": "OAuth requires HTTPS (or localhost); use a personal access token instead.",
        },
        status_code=404,
    )


class _OAuthEndpoint:
    """Routes OAuth endpoints with per-IP rate limits, registration body cap, and Basic injection."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.__name__ = "mcp_oauth_endpoint"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not oauth_enabled():
            await _oauth_disabled_response()(scope, receive, send)
            return
        next_scope, next_receive = scope, receive
        if self.path == "/register":
            limit, namespace = _REGISTER_IP_LIMIT, "oauth_register_ip"
        else:
            limit, namespace = _OAUTH_IP_LIMIT, "oauth_ip"
        if scope["type"] == "http" and ENDPOINT.ip_limiter is not None:
            key = _client_key(StarletteRequest(scope))
            if not ENDPOINT.ip_limiter.hit(limit, namespace, key):
                response = JSONResponse({"detail": "Too many requests"}, status_code=429)
                await response(scope, receive, send)
                return
        if self.path == "/register" and scope.get("method") == "POST":
            body = await _read_body_limited(receive, _MAX_REGISTER_BYTES)
            if body is None:
                response = JSONResponse(
                    {
                        "error": "invalid_request",
                        "error_description": "Registration body too large",
                    },
                    status_code=413,
                )
                await response(scope, receive, send)
                return
            next_scope, next_receive = _replay_scope_and_receive(scope, receive, body)
        elif self.path == "/token" and scope.get("method") == "POST":
            prepared = await _with_basic_client_id(scope, receive)
            if isinstance(prepared, JSONResponse):
                await prepared(scope, receive, send)
                return
            next_scope, next_receive = prepared
        if ENDPOINT.app is None:
            response = JSONResponse({"detail": "MCP is starting"}, status_code=503)
            await response(next_scope, next_receive, send)
            return
        await ENDPOINT.app(
            {**next_scope, "path": self.path, "raw_path": self.path.encode()},
            next_receive,
            send,
        )


class _RevokeEndpoint:
    """RFC 7009 token revocation supporting public clients and Basic auth without form client_id."""

    def __init__(self) -> None:
        self.__name__ = "mcp_oauth_revoke_endpoint"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("method") != "POST":
            response: Response = JSONResponse({"detail": "Method not allowed"}, status_code=405)
            await response(scope, receive, send)
            return
        if not oauth_enabled():
            await _oauth_disabled_response()(scope, receive, send)
            return
        if ENDPOINT.ip_limiter is not None:
            key = _client_key(StarletteRequest(scope))
            if not ENDPOINT.ip_limiter.hit(_OAUTH_IP_LIMIT, "oauth_ip", key):
                response = JSONResponse({"detail": "Too many requests"}, status_code=429)
                await response(scope, receive, send)
                return
        prepared = await _with_basic_client_id(scope, receive)
        if isinstance(prepared, JSONResponse):
            await prepared(scope, receive, send)
            return
        next_scope, next_receive = prepared
        request = StarletteRequest(next_scope, next_receive)
        try:
            client = await ClientAuthenticator(FieldCompassOAuth()).authenticate_request(request)
        except AuthenticationError as exc:
            response = JSONResponse(
                {"error": "invalid_client", "error_description": exc.message},
                status_code=401,
            )
            await response(next_scope, next_receive, send)
            return
        form_data = await request.form()
        raw_token = form_data.get("token")
        if not isinstance(raw_token, str) or not raw_token:
            response = JSONResponse(
                {"error": "invalid_request", "error_description": "Missing token"},
                status_code=400,
            )
            await response(next_scope, next_receive, send)
            return

        def revoke_matching() -> None:
            with oauth._session() as db:
                row = (
                    db.query(ApiToken)
                    .filter(ApiToken.token_hash == api_tokens.hash_token(raw_token))
                    .first()
                )
                if row is None or row.client_id != client.client_id:
                    return
                user = db.query(User).filter(User.user_id == row.user_id).first()
                if user is not None:
                    api_tokens.revoke(db, user, row.token_id)
                    db.commit()

        await anyio.to_thread.run_sync(revoke_matching)
        response = Response(
            status_code=200,
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )
        await response(next_scope, next_receive, send)


def mount(app: FastAPI) -> None:
    """Route the MCP endpoint, the OAuth endpoints and their metadata to the current MCP app."""
    for path in (MCP_PATH, RESOURCE_METADATA_PATH):
        app.router.routes.append(Route(path, endpoint=ENDPOINT))
    app.router.routes.append(
        Route(ROOT_RESOURCE_METADATA_PATH, endpoint=_RewritePath(RESOURCE_METADATA_PATH, ENDPOINT))
    )
    for path in (SERVER_METADATA_PATH, SERVER_METADATA_PATH + OAUTH_PREFIX):
        app.router.routes.append(Route(path, endpoint=_OAuthEndpoint(SERVER_METADATA_PATH)))
    for name in ("authorize", "token", "register"):
        app.router.routes.append(
            Route(f"{OAUTH_PREFIX}/{name}", endpoint=_OAuthEndpoint(f"/{name}"))
        )
    app.router.routes.append(Route(f"{OAUTH_PREFIX}/revoke", endpoint=_RevokeEndpoint()))


@asynccontextmanager
async def running() -> AsyncIterator[None]:
    """For the app's lifespan: a fresh MCP app and its session manager."""
    http_app = build_http_app()
    ENDPOINT.app = http_app
    ENDPOINT.ip_limiter = MovingWindowRateLimiter(
        storage_from_string(get_settings().ratelimit_storage_uri)
    )
    try:
        async with http_app.router.lifespan_context(http_app):
            yield
    finally:
        ENDPOINT.app = None
        ENDPOINT.ip_limiter = None
