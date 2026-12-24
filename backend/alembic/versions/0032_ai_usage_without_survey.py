"""AI use on a form that is not a survey yet

Revision ID: 0032_ai_usage_without_survey
Revises: 0031_form_changes
Create Date: 2026-12-23

The "Test your form" page interviews AI respondents on an uploaded form
(routers/form_test.py). The call still counts against the person's monthly
limit and the service's budget, but there is no survey to name.

Idempotent: a fresh database has the column nullable from schema.sql.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0032_ai_usage_without_survey"
down_revision: str | None = "0031_form_changes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = """
ALTER TABLE ai_usage ALTER COLUMN survey_id DROP NOT NULL;
COMMENT ON COLUMN ai_usage.survey_id IS 'NULL: a form tested before it is a survey';
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    # Rows with no survey can't be kept by the older schema.
    op.execute(
        "DELETE FROM ai_usage WHERE survey_id IS NULL; "
        "ALTER TABLE ai_usage ALTER COLUMN survey_id SET NOT NULL;"
    )
