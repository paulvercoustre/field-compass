"""
Field Compass FastAPI Backend
Main application entry point.
"""

import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from mcp_server import server as mcp_server
from routers import (
    activity,
    admin,
    ai,
    ai_connections,
    api_tokens,
    etl,
    form_changes,
    form_test,
    invitations,
    kobo,
    kobo_history,
    lint,
    oauth,
    open_answers,
    outlier_limits,
    pretest,
    progress,
    quality,
    submissions,
    suggested_checks,
    surveys,
    transcription,
    translation,
    users,
    validation_rules,
)
from services import health
from services.database import init_db
from services.monitoring import init_sentry
from services.rate_limit import limiter
from settings import get_settings

logger = logging.getLogger(__name__)

# CORS origins - configurable via environment variable
# For production, set CORS_ORIGINS as comma-separated list: "https://app.example.com,https://www.example.com"
# Defaults to localhost for development
# Read here, at import, so a malformed variable stops the API on startup.
ALLOWED_ORIGINS = get_settings().allowed_origins

# Before the app is made, so Sentry sees every request (services/monitoring.py).
init_sentry("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Lifespan context manager for startup/shutdown events.
    """
    # Startup: Initialize database connection
    print("Starting Field Compass API...")
    if init_db():
        print("✓ Database connection established")
    else:
        print("✗ Database connection failed - check configuration")

    # The MCP endpoint's session manager runs for as long as the app does.
    async with mcp_server.running():
        yield

    # Shutdown: Cleanup if needed
    print("Shutting down Field Compass API...")


# Create FastAPI app
app = FastAPI(
    title="Field Compass API",
    description="QA Platform for KoboToolbox Survey Data",
    version="1.0.0",
    lifespan=lifespan,
)

# Rate limiting (protects auth endpoints from credential stuffing and the AI
# endpoints from budget exhaustion)
app.state.limiter = limiter


async def _rate_limited(request: Request, exc: Exception) -> Response:
    # Starlette types handlers on Exception; slowapi's handler wants its own type.
    assert isinstance(exc, RateLimitExceeded)
    return _rate_limit_exceeded_handler(request, exc)


app.add_exception_handler(RateLimitExceeded, _rate_limited)
app.add_middleware(SlowAPIMiddleware)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return JSON for unhandled errors, and log the traceback.

    Starlette's default 500 is the plain-text body "Internal Server Error".
    Every frontend caller parses error responses with response.json(), so a
    plain-text body surfaced to users as "Unexpected token 'I', "Internal S"...
    is not valid JSON" -- which says nothing about what actually broke and
    sent us looking at the frontend for a backend fault.

    The response body stays deliberately generic: exception text can carry
    table names, SQL, and connection strings, and this is returned to
    unauthenticated callers. The detail goes to the log instead.
    """
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


_PUBLIC_OAUTH_CORS_PATHS = frozenset(
    {
        "/api/oauth/register",
        "/api/oauth/token",
        "/api/oauth/revoke",
        "/api/oauth/authorize",
    }
)


def _is_mcp_public_cors_path(path: str) -> bool:
    return (
        path == "/api/mcp"
        or path.startswith("/api/mcp/")
        or path.startswith("/.well-known/oauth-")
        or path in _PUBLIC_OAUTH_CORS_PATHS
    )


class PathScopedCORSMiddleware:
    """Public credential-free CORS for MCP and discovery paths; strict origins elsewhere."""

    def __init__(self, app: ASGIApp, *, allowed_origins: list[str]) -> None:
        self.mcp_cors = CORSMiddleware(
            app,
            allow_origins=["*"],
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["WWW-Authenticate", "Mcp-Session-Id"],
        )
        self.app_cors = CORSMiddleware(
            app,
            allow_origins=allowed_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app_cors(scope, receive, send)
            return
        path = scope.get("path", "")
        target = self.mcp_cors if _is_mcp_public_cors_path(path) else self.app_cors
        await target(scope, receive, send)


# Configure CORS
app.add_middleware(PathScopedCORSMiddleware, allowed_origins=ALLOWED_ORIGINS)

# Include routers
app.include_router(users.router, prefix="/api", tags=["users"])
app.include_router(submissions.router, prefix="/api", tags=["submissions"])
app.include_router(progress.router, prefix="/api", tags=["progress"])
app.include_router(etl.router, prefix="/api", tags=["etl"])
app.include_router(surveys.router, prefix="/api", tags=["surveys"])
app.include_router(validation_rules.router, prefix="/api", tags=["validation-rules"])
app.include_router(quality.router, prefix="/api", tags=["quality"])
app.include_router(ai.router, prefix="/api", tags=["ai"])
app.include_router(ai_connections.router, prefix="/api", tags=["ai"])
app.include_router(kobo.router, prefix="/api", tags=["kobo"])
app.include_router(lint.router, prefix="/api", tags=["lint"])
app.include_router(pretest.router, prefix="/api", tags=["form"])
app.include_router(form_test.router, prefix="/api", tags=["form"])
app.include_router(form_changes.router, prefix="/api", tags=["form"])
app.include_router(suggested_checks.router, prefix="/api", tags=["quality"])
app.include_router(outlier_limits.router, prefix="/api", tags=["quality"])
app.include_router(activity.router, prefix="/api", tags=["activity"])
app.include_router(transcription.router, prefix="/api", tags=["transcription"])
app.include_router(translation.router, prefix="/api", tags=["translation"])
app.include_router(kobo_history.router, prefix="/api", tags=["translation"])
app.include_router(open_answers.router, prefix="/api", tags=["translation"])
app.include_router(admin.router, prefix="/api", tags=["admin"])
app.include_router(invitations.router, prefix="/api", tags=["surveys"])
app.include_router(oauth.router, prefix="/api", tags=["users"])
app.include_router(api_tokens.router, prefix="/api", tags=["users"])

# AI assistants connect here over MCP (mcp_server/server.py).
mcp_server.mount(app)


@app.get("/")
async def root():
    """Root endpoint."""
    return {"message": "Field Compass API", "version": "1.0.0", "docs": "/docs"}


@app.get("/health")
def health_check(response: Response):
    """The API answers and reaches its database: what deploys and CI wait for."""
    db_status = init_db()
    if not db_status:
        response.status_code = 503
    return {
        "status": "healthy" if db_status else "unhealthy",
        "database": "connected" if db_status else "disconnected",
    }


@app.get("/api/health")
def full_health_check(response: Response):
    """For an uptime monitor: the database, Redis and the scheduled tasks (services/health.py)."""
    result = health.check()
    if not result.healthy:
        response.status_code = 503
    return result.as_dict()


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )
