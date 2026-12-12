"""Automatic updates from Kobo: a schedule per survey, and runs marked automatic

Revision ID: 0028_update_schedules
Revises: 0027_oauth_clients
Create Date: 2026-12-12

Field Compass now updates surveys from Kobo by itself (services/kobo_updates.py).
``update_schedules`` holds, per survey, when the next update is due and how the
last tries went; ``runs.automatic`` marks the pulls it starts.

Every survey gets a row. Those created or pulled in the last 30 days start
within two hours, spread out so they don't all pull at once on the day this
is deployed. The others wait for someone to refresh them once: old projects
are not read all at once, AI reviews and all.

Idempotent: a fresh database has the table and column from schema.sql.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0028_update_schedules"
down_revision: str | None = "0027_oauth_clients"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = """
ALTER TABLE runs ADD COLUMN IF NOT EXISTS automatic BOOLEAN NOT NULL DEFAULT FALSE;
COMMENT ON COLUMN runs.automatic IS 'Started by Field Compass on its schedule (services/kobo_updates.py), with nobody as started_by';

CREATE TABLE IF NOT EXISTS update_schedules (
    survey_id UUID PRIMARY KEY REFERENCES survey_configs(survey_id) ON DELETE CASCADE,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    next_at TIMESTAMP WITH TIME ZONE,
    claimed_at TIMESTAMP WITH TIME ZONE,
    pull_due BOOLEAN NOT NULL DEFAULT FALSE,
    checked_at TIMESTAMP WITH TIME ZONE,
    pulled_at TIMESTAMP WITH TIME ZONE,
    last_new_at TIMESTAMP WITH TIME ZONE,
    kobo_count INTEGER,
    kobo_latest_id BIGINT,
    failures INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    stopped_reason VARCHAR(32),
    stopped_at TIMESTAMP WITH TIME ZONE
);
COMMENT ON TABLE update_schedules IS 'Automatic updates from Kobo: when each survey is next due, and how the last tries went';
COMMENT ON COLUMN update_schedules.next_at IS 'When the next look at Kobo is due; NULL: none until someone refreshes';
COMMENT ON COLUMN update_schedules.stopped_reason IS 'Why automatic updates stopped until someone acts (no_key, kobo_auth, ...); NULL while they go on';
CREATE INDEX IF NOT EXISTS idx_update_schedules_next_at ON update_schedules(next_at);

INSERT INTO update_schedules (survey_id, next_at, checked_at, pulled_at, last_new_at)
SELECT
    s.survey_id,
    CASE
        WHEN s.kobo_asset_id IS NOT NULL
             AND s.user_id IS NOT NULL
             AND (s.created_at >= now() - interval '30 days'
                  OR pulls.finished >= now() - interval '30 days')
        THEN now() + random() * interval '2 hours'
    END,
    pulls.started,
    pulls.started,
    COALESCE(newest.stored, s.created_at)
FROM survey_configs s
LEFT JOIN (
    SELECT survey_id, max(started_at) AS started, max(finished_at) AS finished
    FROM runs
    WHERE kind = 'pull' AND status IN ('background', 'finished')
    GROUP BY survey_id
) pulls ON pulls.survey_id = s.survey_id
LEFT JOIN (
    SELECT survey_id, max(created_at) AS stored
    FROM submissions_current
    GROUP BY survey_id
) newest ON newest.survey_id = s.survey_id
ON CONFLICT (survey_id) DO NOTHING;
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS update_schedules")
    op.execute("ALTER TABLE runs DROP COLUMN IF EXISTS automatic")
