"""Tokens AI assistants connect to Field Compass with, over MCP

Revision ID: 0026_api_tokens
Revises: 0025_translation_kobo_replaces
Create Date: 2026-12-09

A user connects their own AI assistant (Claude Code, Claude Desktop, Cursor,
and later Claude.ai and ChatGPT through OAuth) to read a survey's form and
summaries and write its checks. ``api_tokens`` holds the credentials it
connects with, hashed: personal access tokens made in Account Settings, and
the access and refresh tokens OAuth issues. See backend/mcp_server/.

Idempotent: a fresh database has the table from schema.sql.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0026_api_tokens"
down_revision: str | None = "0025_translation_kobo_replaces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = """
CREATE TABLE IF NOT EXISTS api_tokens (
    token_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    kind VARCHAR(20) NOT NULL CHECK (kind IN ('pat', 'oauth_access', 'oauth_refresh')),
    name VARCHAR(255) NOT NULL,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    hint VARCHAR(8) NOT NULL,
    client_id VARCHAR(255),
    scopes VARCHAR(255) NOT NULL DEFAULT 'checks',
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_used_at TIMESTAMP WITH TIME ZONE,
    expires_at TIMESTAMP WITH TIME ZONE,
    revoked_at TIMESTAMP WITH TIME ZONE
);
COMMENT ON TABLE api_tokens IS 'Credentials AI assistants connect with over MCP; the token is stored hashed';
CREATE INDEX IF NOT EXISTS idx_api_tokens_user ON api_tokens(user_id);
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS api_tokens")
