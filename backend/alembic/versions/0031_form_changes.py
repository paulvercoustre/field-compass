"""Track Kobo form changes detected during collection

Revision ID: 0031_form_changes
Revises: 0030_recheck_at
Create Date: 2026-12-17

Records a structured diff whenever a survey's Kobo form changes on pull or
manual refresh, together with Kobo's version ID, how many submissions were
already collected, and any active Field Compass checks affected by removed or
type-changed questions.

Idempotent: a fresh database has the table from schema.sql.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0031_form_changes"
down_revision: str | None = "0030_recheck_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = """
CREATE TABLE IF NOT EXISTS form_changes (
    change_id SERIAL PRIMARY KEY,
    survey_id UUID NOT NULL REFERENCES survey_configs(survey_id) ON DELETE CASCADE,
    detected_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    source VARCHAR(32) NOT NULL DEFAULT 'pull',
    kobo_version_id VARCHAR(128),
    previous_version_id VARCHAR(128),
    submissions_before INTEGER NOT NULL DEFAULT 0,
    summary JSONB NOT NULL,
    changes JSONB NOT NULL,
    affected_checks JSONB NOT NULL DEFAULT '[]'::jsonb,
    acknowledged_at TIMESTAMP WITH TIME ZONE,
    acknowledged_by UUID REFERENCES users(user_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_form_changes_survey_detected
    ON form_changes(survey_id, detected_at DESC);

COMMENT ON TABLE form_changes IS
    'Detected changes to a survey''s Kobo form during collection (pull or manual refresh)';
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS form_changes;")
