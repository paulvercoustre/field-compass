"""When a pull last found Kobo's copy of a submission changed

Revision ID: 0029_kobo_changed_at
Revises: 0028_update_schedules
Create Date: 2026-12-12

A pull runs the checks again on a submission when Kobo's copy changed since
they last ran. It used to ask updated_at, which every write to the row moves:
the checks' own (the ORM's onupdate), an AI review's, a reviewer's note. So
every pull ran the checks on every submission again. kobo_changed_at is moved
by the pull only, when Kobo's copy changed (etl/data_merger.py).

Existing rows start from updated_at, so a submission that would have been
checked again at the next pull still is, once. The row triggers that move
updated_at are held off meanwhile: the backfill leaves updated_at as it was.
Idempotent: a fresh database has the column from schema.sql.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0029_kobo_changed_at"
down_revision: str | None = "0028_update_schedules"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = """
ALTER TABLE submissions_current ADD COLUMN IF NOT EXISTS kobo_changed_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE submissions_current DISABLE TRIGGER USER;
UPDATE submissions_current
   SET kobo_changed_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
 WHERE kobo_changed_at IS NULL;
ALTER TABLE submissions_current ENABLE TRIGGER USER;

ALTER TABLE submissions_current ALTER COLUMN kobo_changed_at SET DEFAULT CURRENT_TIMESTAMP;
COMMENT ON COLUMN submissions_current.kobo_changed_at IS
    'When a pull last found Kobo''s copy changed; the checks run again once it is later than last_validated_at';
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute("ALTER TABLE submissions_current DROP COLUMN IF EXISTS kobo_changed_at;")
