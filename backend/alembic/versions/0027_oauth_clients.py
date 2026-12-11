"""OAuth for web connectors: registered apps and authorization codes

Revision ID: 0027_oauth_clients
Revises: 0026_api_tokens
Create Date: 2026-12-09

Claude.ai and ChatGPT connect to an MCP server through OAuth rather than a
pasted token: they register themselves (``oauth_clients``), the user approves
them on a Field Compass page, and the code that approval gives
(``oauth_codes``, hashed, once, with PKCE) buys access and refresh tokens,
kept in ``api_tokens``. See backend/mcp_server/oauth.py.

Idempotent: a fresh database has the tables from schema.sql.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0027_oauth_clients"
down_revision: str | None = "0026_api_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = """
CREATE TABLE IF NOT EXISTS oauth_clients (
    client_id VARCHAR(255) PRIMARY KEY,
    client_info JSONB NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    approved_at TIMESTAMP WITH TIME ZONE
);
COMMENT ON TABLE oauth_clients IS 'Apps registered to connect to the MCP server over OAuth (dynamic client registration)';

CREATE TABLE IF NOT EXISTS oauth_codes (
    code_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    code_hash VARCHAR(64) NOT NULL UNIQUE,
    client_id VARCHAR(255) NOT NULL REFERENCES oauth_clients(client_id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    redirect_uri TEXT NOT NULL,
    redirect_uri_explicit BOOLEAN NOT NULL DEFAULT TRUE,
    code_challenge VARCHAR(255) NOT NULL,
    scopes VARCHAR(255) NOT NULL,
    resource TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used_at TIMESTAMP WITH TIME ZONE
);
COMMENT ON TABLE oauth_codes IS 'OAuth authorization codes a user approved, usable once with PKCE; stored hashed';
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS oauth_codes")
    op.execute("DROP TABLE IF EXISTS oauth_clients")
