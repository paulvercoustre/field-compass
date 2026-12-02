"""
Every version of each answer's transcript and translation.

A version is added each time the stored text changes: made here by AI, typed
or corrected in Kobo (read on pull), removed, or imported from Kobo's own
history. A version with the same text as the latest is not added. See
docs/specs/version-history.md.

Nothing here commits: versions go with the change that made them.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from database.models import AnswerTextVersion, AnswerTranslation, AudioTranscript, User
from etl.audio import SOURCE_KOBO
from etl.translation import ORIGIN_KOBO

TRANSCRIPT = "transcript"
TRANSLATION = "translation"

FIELD_COMPASS = "field_compass"
KOBO = "kobo"


def _clean(text: str | None) -> str | None:
    text = (text or "").strip()
    return text or None


def versions(
    db: Session,
    survey_id: UUID,
    submission_id: int,
    *,
    question_path: str | None = None,
    kind: str | None = None,
    language: str | None = None,
) -> list[AnswerTextVersion]:
    """An answer's versions (or a submission's), oldest first."""
    query = db.query(AnswerTextVersion).filter(
        AnswerTextVersion.survey_id == survey_id,
        AnswerTextVersion.submission_id == submission_id,
    )
    if question_path is not None:
        query = query.filter(AnswerTextVersion.question_path == question_path)
    if kind is not None:
        query = query.filter(AnswerTextVersion.kind == kind)
    if language is not None:
        query = query.filter(AnswerTextVersion.language == language)
    return query.order_by(AnswerTextVersion.made_at, AnswerTextVersion.version_id).all()


def latest(
    db: Session,
    survey_id: UUID,
    submission_id: int,
    question_path: str,
    kind: str,
    language: str | None = None,
) -> AnswerTextVersion | None:
    found = versions(
        db,
        survey_id,
        submission_id,
        question_path=question_path,
        kind=kind,
        language=language if kind == TRANSLATION else None,
    )
    return found[-1] if found else None


def record(
    db: Session,
    *,
    survey_id: UUID,
    submission_id: int,
    question_path: str,
    kind: str,
    text: str | None,
    origin: str,
    language: str | None = None,
    model: str | None = None,
    input_hash: str | None = None,
    user_id: UUID | None = None,
    kobo_version_uuid: str | None = None,
    kobo_action: str | None = None,
    made_at: datetime | None = None,
) -> AnswerTextVersion | None:
    """
    Add a version, unless it says what the latest already says: the same
    text (for a translation, also of the same text). ``text`` None records a
    removal, when there was a text. Returns the version added, if any.
    """
    text = _clean(text)
    db.flush()  # earlier versions added in this session are seen
    previous = latest(db, survey_id, submission_id, question_path, kind, language)
    if previous is None and text is None:
        return None
    if previous is not None and previous.text == text:
        same_source = kind != TRANSLATION or text is None or previous.input_hash == input_hash
        if same_source or input_hash is None:
            return None
    version = AnswerTextVersion(
        survey_id=survey_id,
        submission_id=submission_id,
        question_path=question_path,
        kind=kind,
        language=language,
        text=text,
        origin=origin,
        model=model,
        input_hash=input_hash,
        user_id=user_id,
        kobo_version_uuid=kobo_version_uuid,
        kobo_action=kobo_action,
        made_at=made_at or datetime.utcnow(),
    )
    db.add(version)
    return version


def record_transcript(db: Session, row: AudioTranscript) -> AnswerTextVersion | None:
    """The transcript's text as it now stands: made here, or Kobo's."""
    ours = row.source != SOURCE_KOBO
    return record(
        db,
        survey_id=row.survey_id,
        submission_id=row.submission_id,
        question_path=row.question_path,
        kind=TRANSCRIPT,
        text=row.text,
        origin=FIELD_COMPASS if ours else KOBO,
        language=row.language_code,
        model=row.model if ours else None,
        user_id=row.requested_by_user_id if ours else None,
        made_at=row.finished_at,
    )


def record_translation(db: Session, row: AnswerTranslation) -> AnswerTextVersion | None:
    """The translation's text as it now stands: made here, or Kobo's."""
    ours = row.origin != ORIGIN_KOBO
    return record(
        db,
        survey_id=row.survey_id,
        submission_id=row.submission_id,
        question_path=row.question_path,
        kind=TRANSLATION,
        text=row.text,
        origin=FIELD_COMPASS if ours else KOBO,
        language=row.language,
        model=row.model if ours else None,
        input_hash=row.input_hash,
        user_id=row.requested_by_user_id if ours else None,
        made_at=row.finished_at,
    )


def record_removal(
    db: Session,
    *,
    survey_id: UUID,
    submission_id: int,
    question_path: str,
    kind: str,
    origin: str,
    language: str | None = None,
) -> AnswerTextVersion | None:
    """The text is gone: removed in Kobo, or its answer was cleared."""
    return record(
        db,
        survey_id=survey_id,
        submission_id=submission_id,
        question_path=question_path,
        kind=kind,
        text=None,
        origin=origin,
        language=language,
    )


def attach_kobo_version(
    db: Session,
    survey_id: UUID,
    submission_id: int,
    question_path: str,
    kind: str,
    text: str | None,
    kobo_version_uuid: str | None,
    *,
    language: str | None = None,
) -> AnswerTextVersion | None:
    """
    Kobo's id for a text we sent it, on the latest version with that text
    and no id yet: an import from Kobo then knows that version.
    """
    text = _clean(text)
    if not kobo_version_uuid or text is None:
        return None
    for version in reversed(
        versions(
            db,
            survey_id,
            submission_id,
            question_path=question_path,
            kind=kind,
            language=language if kind == TRANSLATION else None,
        )
    ):
        if version.kobo_version_uuid == kobo_version_uuid:
            return version
        if version.text == text and version.kobo_version_uuid is None:
            version.kobo_version_uuid = kobo_version_uuid
            return version
    return None


def record_removed_transcript(db: Session, row: AudioTranscript) -> None:
    """
    Kobo's transcript was removed there: so is it here, and its translation
    with it (deleted with the transcript).
    """
    record_removal(
        db,
        survey_id=row.survey_id,
        submission_id=row.submission_id,
        question_path=row.question_path,
        kind=TRANSCRIPT,
        origin=KOBO,
        language=row.language_code,
    )
    translations = db.query(AnswerTranslation).filter(
        AnswerTranslation.transcript_id == row.transcript_id
    )
    for translation in translations:
        record_removal(
            db,
            survey_id=translation.survey_id,
            submission_id=translation.submission_id,
            question_path=translation.question_path,
            kind=TRANSLATION,
            origin=KOBO,
            language=translation.language,
        )


def known_input_hash(
    db: Session,
    survey_id: UUID,
    submission_id: int,
    question_path: str,
    language: str,
    text: str | None,
) -> str | None:
    """
    What a translation with this text is known to be of: the latest version
    with the same text that says. None when no version says.
    """
    text = _clean(text)
    if text is None:
        return None
    for version in reversed(
        versions(
            db,
            survey_id,
            submission_id,
            question_path=question_path,
            kind=TRANSLATION,
            language=language,
        )
    ):
        if version.text == text and version.input_hash:
            return version.input_hash
    return None


def of_earlier_text(
    db: Session,
    survey_id: UUID,
    submission_id: int,
    question_path: str,
    language: str,
    text: str | None,
    current_hash: str,
) -> bool:
    """
    Whether a translation with this text is known to be of another text than
    the current one (``current_hash``): Kobo still showing a translation of
    an earlier transcript, after it was corrected.
    """
    text = _clean(text)
    if text is None:
        return False
    hashes = {
        version.input_hash
        for version in versions(
            db,
            survey_id,
            submission_id,
            question_path=question_path,
            kind=TRANSLATION,
            language=language,
        )
        if version.text == text and version.input_hash
    }
    return bool(hashes) and current_hash not in hashes


def version_view(
    version: AnswerTextVersion, users: dict[UUID, User], current_hash: str | None = None
) -> dict[str, Any]:
    from services.runs import iso, user_name

    view: dict[str, Any] = {
        "version_id": version.version_id,
        "text": version.text,
        "origin": version.origin,
        "model": version.model,
        "kobo_action": version.kobo_action,
        "language": version.language,
        "made_at": iso(version.made_at),
        "user_name": user_name(users.get(version.user_id)) if version.user_id else None,
    }
    if version.kind == TRANSLATION:
        # Made from another text than the current transcript (None: unknown).
        view["of_earlier_text"] = (
            None
            if current_hash is None or not version.input_hash or version.text is None
            else version.input_hash != current_hash
        )
    return view


def users_of(db: Session, found: list[AnswerTextVersion]) -> dict[UUID, User]:
    ids = {version.user_id for version in found if version.user_id}
    if not ids:
        return {}
    return {user.user_id: user for user in db.query(User).filter(User.user_id.in_(ids))}
