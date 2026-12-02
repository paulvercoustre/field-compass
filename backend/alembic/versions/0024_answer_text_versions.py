"""Every version of each answer's transcript and translation

Revision ID: 0024_answer_text_versions
Revises: 0023_backfill_checks_on
Create Date: 2026-12-02

Transcripts and translations kept only their latest text: a transcript
corrected in Kobo, or a translation made again, replaced the old one. This
keeps every version, for the answer's history and the cleaning report, and
to tell a translation made from an earlier transcript. See
docs/specs/version-history.md.

Each current transcript and translation is recorded as its first version,
dated when it was made. Idempotent: a fresh database has the table from
schema.sql, and an answer that has a version is skipped.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0024_answer_text_versions"
down_revision: str | None = "0023_backfill_checks_on"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_SQL = """
CREATE TABLE IF NOT EXISTS answer_text_versions (
    version_id BIGSERIAL PRIMARY KEY,
    survey_id UUID NOT NULL REFERENCES survey_configs(survey_id) ON DELETE CASCADE,
    submission_id INTEGER NOT NULL,
    question_path VARCHAR(255) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    language VARCHAR(16),
    text TEXT,
    origin VARCHAR(16) NOT NULL,
    model VARCHAR(64),
    kobo_action VARCHAR(48),
    kobo_version_uuid VARCHAR(64),
    input_hash VARCHAR(64),
    user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    made_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_answer_text_versions_answer
    ON answer_text_versions(survey_id, submission_id, question_path, kind);

INSERT INTO answer_text_versions (
    survey_id, submission_id, question_path, kind, language, text, origin, model,
    kobo_version_uuid, user_id, made_at
)
SELECT t.survey_id, t.submission_id, t.question_path, 'transcript', t.language_code, t.text,
       CASE WHEN t.source = 'kobo' THEN 'kobo' ELSE 'field_compass' END,
       t.model,
       CASE WHEN t.source = 'kobo' THEN NULL ELSE t.kobo_version_uuid END,
       CASE WHEN t.source = 'kobo' THEN NULL ELSE t.requested_by_user_id END,
       COALESCE(t.finished_at, t.updated_at, t.created_at, CURRENT_TIMESTAMP)
FROM audio_transcripts t
WHERE t.status = 'success' AND t.text IS NOT NULL
AND NOT EXISTS (
    SELECT 1 FROM answer_text_versions v
    WHERE v.survey_id = t.survey_id AND v.submission_id = t.submission_id
      AND v.question_path = t.question_path AND v.kind = 'transcript'
);

INSERT INTO answer_text_versions (
    survey_id, submission_id, question_path, kind, language, text, origin, model,
    kobo_version_uuid, input_hash, user_id, made_at
)
SELECT a.survey_id, a.submission_id, a.question_path, 'translation', a.language, a.text,
       CASE WHEN a.origin = 'kobo' THEN 'kobo' ELSE 'field_compass' END,
       a.model,
       CASE WHEN a.origin = 'kobo' THEN NULL ELSE a.kobo_version_uuid END,
       a.input_hash,
       CASE WHEN a.origin = 'kobo' THEN NULL ELSE a.requested_by_user_id END,
       COALESCE(a.finished_at, a.updated_at, a.created_at, CURRENT_TIMESTAMP)
FROM answer_translations a
WHERE a.status = 'success' AND a.text IS NOT NULL
AND NOT EXISTS (
    SELECT 1 FROM answer_text_versions v
    WHERE v.survey_id = a.survey_id AND v.submission_id = a.submission_id
      AND v.question_path = a.question_path AND v.kind = 'translation'
);
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS answer_text_versions")
