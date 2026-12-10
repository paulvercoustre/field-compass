"""
The signed-in user's assistant tokens: make one for an AI assistant to
connect over MCP, see which are in use (connected apps included), and revoke
them. A token's text is returned once, when it is made.

And the consent page's side of OAuth (mcp_server/oauth.py): which app asks,
and the user's answer.
"""

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from database.models import ApiToken
from mcp_server import oauth
from services import api_tokens
from services.auth import CurrentUser
from services.database import DbSession
from services.permissions import parse_uuid
from services.rate_limit import limiter

router = APIRouter()


class TokenCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    days: Literal[30, 90, 365] = 90


class TokenOut(BaseModel):
    token_id: str
    name: str
    kind: str
    hint: str
    connected_app: bool
    created_at: str
    last_used_at: str | None = None
    expires_at: str | None = None


class TokenCreated(TokenOut):
    # Shown once: only its hash is kept.
    token: str


def _out(token: ApiToken) -> dict:
    return {
        "token_id": str(token.token_id),
        "name": token.name,
        "kind": token.kind,
        "hint": token.hint,
        "connected_app": token.client_id is not None,
        "created_at": token.created_at.isoformat(),
        "last_used_at": token.last_used_at.isoformat() if token.last_used_at else None,
        "expires_at": token.expires_at.isoformat() if token.expires_at else None,
    }


@router.get("/users/me/assistant-tokens", response_model=list[TokenOut])
def list_tokens(db: DbSession, current_user: CurrentUser):
    """Personal tokens and connected apps that still work."""
    return [_out(token) for token in api_tokens.listed(db, current_user)]


@router.post("/users/me/assistant-tokens", status_code=201, response_model=TokenCreated)
@limiter.limit("20/hour")
def create_token(request: Request, payload: TokenCreate, db: DbSession, current_user: CurrentUser):
    """A personal access token for an AI assistant. Its text is in this response only."""
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Give the token a name.")
    active_pats = [t for t in api_tokens.listed(db, current_user) if t.kind == api_tokens.PAT]
    if len(active_pats) >= 20:
        raise HTTPException(
            status_code=400,
            detail="You already have 20 active tokens; revoke an old one before creating another.",
        )
    token, raw = api_tokens.issue(
        db, current_user, name=name, lifetime=timedelta(days=payload.days)
    )
    db.commit()
    db.refresh(token)
    return {**_out(token), "token": raw}


class ConsentRequest(BaseModel):
    request: str = Field(..., min_length=1, max_length=8192)


class ConsentDescription(BaseModel):
    client_name: str
    redirect_host: str
    scopes: list[str]


class ConsentRedirect(BaseModel):
    redirect: str


def _expired() -> HTTPException:
    return HTTPException(
        status_code=400,
        detail="This request has expired or isn't valid. Start connecting again from your AI app.",
    )


@router.post("/oauth/assistant/describe", response_model=ConsentDescription)
@limiter.limit("60/hour")
def describe_consent(request: Request, payload: ConsentRequest, current_user: CurrentUser):
    """Which app asks to connect, and where it would send the user back: for the consent page."""
    described = oauth.describe(payload.request)
    if described is None:
        raise _expired()
    return described


@router.post("/oauth/assistant/approve", response_model=ConsentRedirect)
@limiter.limit("30/hour")
def approve_consent(
    request: Request, payload: ConsentRequest, db: DbSession, current_user: CurrentUser
):
    """The signed-in user allows the app: a one-time code, and where to send them with it."""
    redirect = oauth.approve(db, current_user, payload.request)
    if redirect is None:
        raise _expired()
    return {"redirect": redirect}


@router.post("/oauth/assistant/deny", response_model=ConsentRedirect)
@limiter.limit("60/hour")
def deny_consent(request: Request, payload: ConsentRequest, current_user: CurrentUser):
    """The user refuses: back to the app with access_denied."""
    redirect = oauth.deny(payload.request)
    if redirect is None:
        raise _expired()
    return {"redirect": redirect}


@router.delete("/users/me/assistant-tokens/{token_id}")
def revoke_token(token_id: str, db: DbSession, current_user: CurrentUser):
    """Stop a token, or a connected app, from working."""
    if not api_tokens.revoke(db, current_user, parse_uuid(token_id, "token_id")):
        raise HTTPException(status_code=404, detail="Token not found")
    db.commit()
    return {"message": "Revoked"}
