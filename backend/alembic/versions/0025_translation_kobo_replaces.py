"""Remember which of Kobo's translations the owner chose to replace

Revision ID: 0025_translation_kobo_replaces
Revises: 0024_answer_text_versions
Create Date: 2026-12-03

"Translate all again" can now replace Kobo's translations too, when the
owner asks. Ours then has to win over the one it replaced: a pull would
otherwise take Kobo's back, and sending would leave it as a correction made
in Kobo. ``kobo_replaces`` holds the text replaced, so only that one gives
way; a translation typed in Kobo since still stands. See
docs/specs/translation.md.

Idempotent: a fresh database has the column from schema.sql.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0025_translation_kobo_replaces"
down_revision: str | None = "0024_answer_text_versions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = """
ALTER TABLE answer_translations
    ADD COLUMN IF NOT EXISTS kobo_replaces TEXT;
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute("ALTER TABLE answer_translations DROP COLUMN IF EXISTS kobo_replaces")
