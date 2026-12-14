"""Re-checks without Kobo: when one is due

Revision ID: 0030_recheck_at
Revises: 0029_kobo_changed_at
Create Date: 2026-12-13

Saving a check or a setting checks the stored submissions again a few seconds
later, without a pull (services/rechecks.py). ``update_schedules.recheck_at``
is when: every save in a burst moves it on, so the burst is one re-check.
``recheck_failures`` counts the re-checks that failed in a row: each is tried
again later, waiting longer each time, until too many have.

Idempotent: a fresh database has the column from schema.sql.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0030_recheck_at"
down_revision: str | None = "0029_kobo_changed_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = """
ALTER TABLE update_schedules ADD COLUMN IF NOT EXISTS recheck_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE update_schedules ADD COLUMN IF NOT EXISTS recheck_failures INTEGER NOT NULL DEFAULT 0;
COMMENT ON COLUMN update_schedules.recheck_at IS
    'When the stored submissions are checked again, without Kobo: a few seconds after the last change to the checks or settings; NULL when none is due';
COMMENT ON COLUMN update_schedules.recheck_failures IS
    'Re-checks that failed in a row, each tried again later until too many have; a save or a re-check that succeeds sets it back to 0';
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(
        "ALTER TABLE update_schedules DROP COLUMN IF EXISTS recheck_failures, "
        "DROP COLUMN IF EXISTS recheck_at;"
    )
