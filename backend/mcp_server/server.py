"""
The MCP endpoint, ``/api/mcp``, served inside the FastAPI app.

Streamable HTTP, stateless and answering in JSON: the API runs several
worker processes with no sticky sessions, so no request may depend on
another having reached the same process. An assistant authenticates with a
bearer token (services/api_tokens.py); without one the endpoint answers 401
and says where its protected-resource metadata is.

The SDK's session manager starts once per instance, and the app's lifespan
can run more than once (every test client starts it). So the routes point
at an endpoint whose MCP app is built afresh in each lifespan.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC

import anyio.to_thread
from fastapi import FastAPI
from limits import parse
from limits.storage import storage_from_string
from limits.strategies import MovingWindowRateLimiter
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.requests import Request as StarletteRequest
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from mcp_server.tools import INSTRUCTIONS, register
from services import api_tokens
from services.database import SessionLocal
from services.rate_limit import _client_key
from settings import get_settings

MCP_PATH = "/api/mcp"
# Where the protected-resource metadata of MCP_PATH is (RFC 9728).
METADATA_PATH = "/.well-known/oauth-protected-resource" + MCP_PATH
_IP_LIMIT = parse("300/minute")


class TokenVerifier:
    """A bearer token from services/api_tokens.py, as the SDK's AccessToken."""

    async def verify_token(self, token: str) -> AccessToken | None:
        return await anyio.to_thread.run_sync(self._verify, token)

    def _verify(self, raw: str) -> AccessToken | None:
        with SessionLocal() as db:
            found = api_tokens.verify(db, raw)
            if found is None:
                return None
            token, user = found
            return AccessToken(
                token=raw,
                client_id=token.client_id or f"pat:{token.token_id}",
                scopes=token.scopes.split(),
                expires_at=(
                    int(api_tokens.naive_utc(token.expires_at).replace(tzinfo=UTC).timestamp())
                    if token.expires_at
                    else None
                ),
                subject=str(user.user_id),
                claims={"token_id": str(token.token_id), "kind": token.kind},
            )


def build_server() -> MCPServer:
    settings = get_settings()
    server = MCPServer(
        name="field-compass",
        title="Field Compass",
        instructions=INSTRUCTIONS,
        website_url="https://fieldcompass.org",
        token_verifier=TokenVerifier(),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(settings.public_api_url),
            resource_server_url=AnyHttpUrl(settings.public_api_url + MCP_PATH),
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


class _Endpoint:
    """What the routes call: the MCP app of the current lifespan."""

    def __init__(self) -> None:
        self.app: Starlette | None = None
        self.ip_limiter: MovingWindowRateLimiter | None = None
        self.__name__ = "mcp_endpoint"  # slowapi names every route's handler

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.app is None:
            response = JSONResponse({"detail": "MCP is starting"}, status_code=503)
            await response(scope, receive, send)
            return
        if scope["type"] == "http" and self.ip_limiter is not None:
            key = _client_key(StarletteRequest(scope))
            if not self.ip_limiter.hit(_IP_LIMIT, "mcp_ip", key):
                response = JSONResponse({"detail": "Too many requests"}, status_code=429)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


ENDPOINT = _Endpoint()


def mount(app: FastAPI) -> None:
    """Route the MCP endpoint and its metadata to the current MCP app."""
    for path in (MCP_PATH, METADATA_PATH):
        app.router.routes.append(Route(path, endpoint=ENDPOINT))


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
