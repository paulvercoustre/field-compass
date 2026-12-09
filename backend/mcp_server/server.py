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

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from mcp_server.oauth import FieldCompassOAuth
from mcp_server.tools import INSTRUCTIONS, register
from services import api_tokens
from settings import get_settings

MCP_PATH = "/api/mcp"
OAUTH_PREFIX = "/api/oauth"
# Where the protected-resource metadata of MCP_PATH is (RFC 9728).
RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource" + MCP_PATH
SERVER_METADATA_PATH = "/.well-known/oauth-authorization-server"


def issuer_url() -> str:
    return get_settings().public_app_url + OAUTH_PREFIX


def build_server() -> MCPServer:
    settings = get_settings()
    server = MCPServer(
        name="field-compass",
        title="Field Compass",
        instructions=INSTRUCTIONS,
        website_url="https://fieldcompass.org",
        auth_server_provider=FieldCompassOAuth(),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(issuer_url()),
            resource_server_url=AnyHttpUrl(settings.public_api_url + MCP_PATH),
            required_scopes=[api_tokens.SCOPE],
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=[api_tokens.SCOPE],
                default_scopes=[api_tokens.SCOPE],
            ),
            revocation_options=RevocationOptions(enabled=True),
            # Personal tokens carry no resource indicator; there is one resource.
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
        self.__name__ = "mcp_endpoint"  # slowapi names every route's handler

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.app is None:
            response = JSONResponse({"detail": "MCP is starting"}, status_code=503)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


ENDPOINT = _Endpoint()


class _At:
    """Calls the endpoint as if the request were for ``path``."""

    def __init__(self, path: str, app: ASGIApp) -> None:
        self.path = path
        self.app = app
        self.__name__ = "mcp_oauth_endpoint"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app({**scope, "path": self.path, "raw_path": self.path.encode()}, receive, send)


def mount(app: FastAPI) -> None:
    """Route the MCP endpoint, the OAuth endpoints and their metadata to the current MCP app."""
    for path in (MCP_PATH, RESOURCE_METADATA_PATH, SERVER_METADATA_PATH):
        app.router.routes.append(Route(path, endpoint=ENDPOINT))
    # RFC 8414: the metadata of an issuer with a path sits at the root, path appended.
    app.router.routes.append(
        Route(SERVER_METADATA_PATH + OAUTH_PREFIX, endpoint=_At(SERVER_METADATA_PATH, ENDPOINT))
    )
    for name in ("authorize", "token", "register", "revoke"):
        app.router.routes.append(
            Route(f"{OAUTH_PREFIX}/{name}", endpoint=_At(f"/{name}", ENDPOINT))
        )


@asynccontextmanager
async def running() -> AsyncIterator[None]:
    """For the app's lifespan: a fresh MCP app and its session manager."""
    http_app = build_http_app()
    ENDPOINT.app = http_app
    try:
        async with http_app.router.lifespan_context(http_app):
            yield
    finally:
        ENDPOINT.app = None
