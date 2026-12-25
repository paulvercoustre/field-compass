"""Keep the interviews with AI respondents

Revision ID: 0033_pretest_runs
Revises: 0032_ai_usage_without_survey
Create Date: 2026-12-24

Each run of a pre-test's AI respondents is kept: the people the AI wrote, and
what the form and its checks did with them. They used to be gone at the next
run. They are apart from submissions, so no figure, export or review sees them.

Idempotent: a fresh database has the table from schema.sql.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0033_pretest_runs"
down_revision: str | None = "0032_ai_usage_without_survey"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = """
CREATE TABLE IF NOT EXISTS pretest_runs (
    run_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    survey_id UUID NOT NULL REFERENCES survey_configs(survey_id) ON DELETE CASCADE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by UUID REFERENCES users(user_id) ON DELETE SET NULL,
    people INTEGER NOT NULL,
    problems INTEGER NOT NULL,
    respondents JSONB NOT NULL,
    report JSONB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pretest_runs_survey_created ON pretest_runs(survey_id, created_at DESC);

COMMENT ON TABLE pretest_runs IS 'Interviews with AI respondents, made up to test a survey''s form: never submissions';
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS pretest_runs;")
