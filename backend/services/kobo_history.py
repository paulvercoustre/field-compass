"""
Importing Kobo's own history of a survey's transcripts and translations.

Kobo keeps every transcript and translation saved for an answer, typed by
someone or made by Kobo, as versions of the submission's supplement. Each
translation version names the transcript version it was made from
(``_dependency``). The data listing a pull reads shows only the selected
texts, so this reads each submission's supplement, one request each:

- every version Kobo has is recorded in the answer's history, once;
- each translation version records which text it translated, so a
  translation of an earlier transcript is told apart -- Kobo's too.

It writes nothing to Kobo and translates nothing. A background run
(``kobo_history``) started by the owner. See docs/specs/version-history.md.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from database.models import (
    AnswerTextVersion,
    AnswerTranslation,
    AudioTranscript,
    Run,
    SubmissionCurrent,
    SurveyConfig,
    User,
)
from etl.audio import AudioQuestion, audio_questions, root_uuid
from etl.kobo_fetcher import KoboFetcher
from etl.translation import ORIGIN_KOBO, translation_input_hash
from services.auth import get_user_kobo_token
from services.job_queue import celery_app
from services.kobo_servers import on_survey_server, survey_server
from services.kobo_supplement import (
    KOBO_PERMISSION,
    MANUAL_TRANSCRIPTION,
    MANUAL_TRANSLATION,
    NOT_FOUND,
    TRANSCRIPTION_ACTIONS,
    TRANSLATION_ACTIONS,
    KoboSupplementError,
    read_supplement,
)
from services.notifications import RUN_FAILED, notify
from services.runs import KOBO_HISTORY, finish_if_done, stop_requested
from services.text_versions import KOBO, TRANSCRIPT, TRANSLATION, known_input_hash, versions
from services.transcription_languages import normalize_language

logger = logging.getLogger(__name__)

# A submission Kobo is too busy to answer for is tried this many times.
_ATTEMPTS = 3


# --- Reading a supplement ---------------------------------------------------------


def _when(value: Any) -> datetime | None:
    """Kobo's ISO date, as the naive UTC the rest of the app stores."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def _value(version: dict[str, Any]) -> str | None:
    data = version.get("_data")
    value = data.get("value") if isinstance(data, dict) else None
    return value.strip() or None if isinstance(value, str) else None


def _language(version: dict[str, Any]) -> str | None:
    data = version.get("_data")
    language = data.get("language") if isinstance(data, dict) else None
    return str(language) if language else None


def _dependency(version: dict[str, Any]) -> str | None:
    """The transcript version a translation version was made from."""
    found = version.get("_dependency")
    for item in found if isinstance(found, list) else [found]:
        if isinstance(item, dict) and item.get("_uuid"):
            return str(item["_uuid"])
    return None


def _versions_of(action_data: Any) -> list[dict[str, Any]]:
    found = action_data.get("_versions") if isinstance(action_data, dict) else None
    return [v for v in found if isinstance(v, dict)] if isinstance(found, list) else []


def _translation_versions(action_data: Any) -> list[tuple[str | None, dict[str, Any]]]:
    """
    An action's translation versions with their language code: filed under
    the language (``{"fr": {"_versions": [...]}}``) or in one flat list.
    """
    if not isinstance(action_data, dict):
        return []
    found = [(_language(v), v) for v in _versions_of(action_data)]
    for code, entry in action_data.items():
        if not code.startswith("_"):
            found += [(_language(v) or code, v) for v in _versions_of(entry)]
    return found


def _shown(action: str, version: dict[str, Any]) -> bool:
    """Typed ones are accepted when made; Kobo's own only once someone accepts them."""
    return action in (MANUAL_TRANSCRIPTION, MANUAL_TRANSLATION) or bool(
        version.get("_dateAccepted")
    )


# --- Recording ----------------------------------------------------------------------


def _import_version(
    db: Session,
    known: list[AnswerTextVersion],
    *,
    survey_id: UUID,
    submission_id: int,
    question_path: str,
    kind: str,
    text: str | None,
    language: str | None,
    action: str,
    kobo_uuid: str | None,
    made_at: datetime | None,
    input_hash: str | None,
) -> bool:
    """
    Record one of Kobo's versions, unless it is known: by Kobo's id, or as
    the same text recorded here without one (which gets the id). Returns
    whether a version was added.
    """
    same: AnswerTextVersion | None = None
    if kobo_uuid:
        same = next((v for v in known if v.kobo_version_uuid == kobo_uuid), None)
    if same is None:
        same = next(
            (
                v
                for v in known
                if v.kobo_version_uuid is None
                and v.text == text
                and (kind != TRANSLATION or v.language == language)
            ),
            None,
        )
        if same is not None:
            same.kobo_version_uuid = kobo_uuid
    if same is not None:
        if same.origin == KOBO:
            # What the pull could only guess: what it translated, and how.
            if input_hash:
                same.input_hash = input_hash
            same.kobo_action = same.kobo_action or action
        return False
    version = AnswerTextVersion(
        survey_id=survey_id,
        submission_id=submission_id,
        question_path=question_path,
        kind=kind,
        language=language,
        text=text,
        origin=KOBO,
        kobo_action=action,
        kobo_version_uuid=kobo_uuid,
        input_hash=input_hash,
        made_at=made_at or datetime.utcnow(),
    )
    db.add(version)
    known.append(version)
    return True


def import_supplement(
    db: Session,
    survey: SurveyConfig,
    submission_id: int,
    supplement: dict[str, Any],
    questions: list[AudioQuestion],
) -> Counter:
    """
    Record the versions in one submission's supplement, and what each
    translation was made from. Does not commit.
    """
    stats: Counter = Counter()
    for question in questions:
        entry = supplement.get(question.path)
        if not isinstance(entry, dict):
            entry = supplement.get(question.name)
        if not isinstance(entry, dict):
            continue
        common = {
            "survey_id": survey.survey_id,
            "submission_id": submission_id,
            "question_path": question.path,
        }

        texts: dict[str, str | None] = {}  # transcript versions, by Kobo's id
        known = versions(
            db, survey.survey_id, submission_id, question_path=question.path, kind=TRANSCRIPT
        )
        for action in TRANSCRIPTION_ACTIONS:
            for version in _versions_of(entry.get(action)):
                kobo_uuid = str(version["_uuid"]) if version.get("_uuid") else None
                if kobo_uuid:
                    texts[kobo_uuid] = _value(version)
                if not _shown(action, version):
                    continue
                code = _language(version)
                stats["versions_added"] += _import_version(
                    db,
                    known,
                    **common,
                    kind=TRANSCRIPT,
                    text=_value(version),
                    language=normalize_language(code) or code,
                    action=action,
                    kobo_uuid=kobo_uuid,
                    made_at=_when(version.get("_dateCreated")),
                    input_hash=None,
                )

        known = versions(
            db, survey.survey_id, submission_id, question_path=question.path, kind=TRANSLATION
        )
        for action in TRANSLATION_ACTIONS:
            for code, version in _translation_versions(entry.get(action)):
                if not _shown(action, version):
                    continue
                language = normalize_language(code) or code
                source = _dependency(version)
                input_hash = (
                    translation_input_hash(texts[source], language)
                    if source in texts and texts[source] and language
                    else None
                )
                stats["versions_added"] += _import_version(
                    db,
                    known,
                    **common,
                    kind=TRANSLATION,
                    text=_value(version),
                    language=language,
                    action=action,
                    kobo_uuid=str(version["_uuid"]) if version.get("_uuid") else None,
                    made_at=_when(version.get("_dateCreated")),
                    input_hash=input_hash,
                )
        db.flush()
        stats["out_of_date"] += _settle_translation(db, survey, submission_id, question.path)
    return stats


def _settle_translation(
    db: Session, survey: SurveyConfig, submission_id: int, question_path: str
) -> int:
    """
    The stored translation, when Kobo's, now says which transcript it was
    made from. Returns 1 when it is of an earlier one.
    """
    from services.translation_queue import out_of_date

    row = (
        db.query(AnswerTranslation)
        .filter(
            AnswerTranslation.survey_id == survey.survey_id,
            AnswerTranslation.submission_id == submission_id,
            AnswerTranslation.question_path == question_path,
        )
        .first()
    )
    if row is None:
        return 0
    if row.origin == ORIGIN_KOBO and row.text:
        found = known_input_hash(
            db, survey.survey_id, submission_id, question_path, row.language, row.text
        )
        if found:
            row.input_hash = found
    transcript = db.get(AudioTranscript, row.transcript_id) if row.transcript_id else None
    return int(out_of_date(row, transcript))


# --- The run ----------------------------------------------------------------------


def to_read(db: Session, survey: SurveyConfig) -> list[int]:
    """The submissions with something processed in Kobo for an audio question."""
    questions = audio_questions(survey.config_data)
    keys = {q.path for q in questions} | {q.name for q in questions}
    found = []
    for submission_id, data in (
        db.query(SubmissionCurrent._id, SubmissionCurrent.submission_data)
        .filter(SubmissionCurrent.survey_id == survey.survey_id)
        .order_by(SubmissionCurrent._id)
        .yield_per(200)  # a large survey's answers are not all held at once
    ):
        details = (data or {}).get("_supplementalDetails")
        if isinstance(details, dict) and keys & set(details):
            found.append(submission_id)
    return found


def active_import(db: Session, survey_id: UUID) -> Run | None:
    return (
        db.query(Run)
        .filter(Run.survey_id == survey_id, Run.kind == KOBO_HISTORY, Run.status == "background")
        .first()
    )


def _fetcher(db: Session, survey: SurveyConfig, user_id: UUID | None) -> KoboFetcher | None:
    """The survey's own server, with the key of whoever started it, else the owner's."""
    for candidate in (user_id, survey.user_id):
        if not candidate:
            continue
        user = db.query(User).filter(User.user_id == candidate).first()
        token = get_user_kobo_token(user) if user else None
        if user is not None and token and on_survey_server(survey, user):
            return KoboFetcher(api_token=token, api_url=survey_server(survey))
    return None


def _note(db: Session, run_id: UUID, counts: Counter | None = None, **values: Any) -> None:
    """Add to the run's counts, on a fresh read: a stop asked meanwhile is kept."""
    run = db.query(Run).filter(Run.run_id == run_id).with_for_update().first()
    if run is None:
        db.commit()
        return
    stats = dict(run.stats or {})
    for key, value in (counts or Counter()).items():
        stats[key] = (stats.get(key) or 0) + value
    stats.update(values)
    run.stats = stats
    db.commit()


def _end(db: Session, run_id: UUID, error: str | None = None) -> None:
    _note(db, run_id, history_done=True, history_error=error)
    if error:
        run = db.query(Run).filter(Run.run_id == run_id).first()
        if run is not None and run.status == "background":
            run.status = "failed"
            run.stage = "done"
            run.error = error
            run.finished_at = datetime.utcnow()
            survey = db.get(SurveyConfig, run.survey_id)
            notify(
                db,
                [run.started_by_user_id],
                kind=RUN_FAILED,
                title=f"Couldn't import {survey.survey_name if survey else 'the survey'}'s history from Kobo",
                body=error,
                severity="warning",
                survey_id=run.survey_id,
                run_id=run.run_id,
                link={"view": "dashboard", "survey_id": str(run.survey_id)},
            )
            db.commit()
        return
    finish_if_done(db, run_id)


def _read(fetcher: KoboFetcher, asset_uid: str, root: str, pause: float) -> dict[str, Any]:
    for attempt in range(_ATTEMPTS):
        try:
            return read_supplement(fetcher, asset_uid, root)
        except KoboSupplementError as error:
            if not error.retryable or attempt == _ATTEMPTS - 1:
                raise
            time.sleep(min(error.retry_after or pause * 2**attempt, 30))
    return {}


def run_history_import(run_id: UUID | str, pause: float = 2.0) -> dict[str, Any]:
    """Read every submission's supplement for a ``kobo_history`` run, in its own session."""
    from services.database import SessionLocal

    run_uuid = run_id if isinstance(run_id, UUID) else UUID(str(run_id))
    with SessionLocal() as db:
        run = db.query(Run).filter(Run.run_id == run_uuid).first()
        if run is None or run.kind != KOBO_HISTORY or run.status != "background":
            return {"status": "stale"}
        survey = db.query(SurveyConfig).filter(SurveyConfig.survey_id == run.survey_id).first()
        if survey is None or not survey.kobo_asset_id:
            _end(db, run_uuid, "This survey is not linked to a Kobo project.")
            return {"status": "failed"}
        fetcher = _fetcher(db, survey, run.started_by_user_id)
        if fetcher is None:
            _end(
                db,
                run_uuid,
                "No Kobo API key for this survey's server: add one in Account settings.",
            )
            return {"status": "failed"}

        questions = audio_questions(survey.config_data)
        ids = to_read(db, survey)
        _note(db, run_uuid, history_total=len(ids))
        for submission_id in ids:
            if stop_requested(db, run_uuid):
                break
            submission = (
                db.query(SubmissionCurrent)
                .filter(
                    SubmissionCurrent.survey_id == survey.survey_id,
                    SubmissionCurrent._id == submission_id,
                )
                .first()
            )
            root = root_uuid(submission.submission_data or {}) if submission else None
            if not root:
                _note(db, run_uuid, Counter(history_checked=1, history_failed=1))
                continue
            try:
                supplement = _read(fetcher, survey.kobo_asset_id, root, pause)
            except KoboSupplementError as error:
                if error.category == KOBO_PERMISSION:
                    _end(db, run_uuid, error.message)
                    return {"status": "failed"}
                if error.category != NOT_FOUND:
                    logger.warning(
                        "Kobo history of submission %s: %s", submission_id, error, exc_info=False
                    )
                _note(
                    db,
                    run_uuid,
                    Counter(history_checked=1, history_failed=int(error.category != NOT_FOUND)),
                )
                continue
            try:
                found = import_supplement(db, survey, submission_id, supplement, questions)
                db.commit()
            except Exception:
                db.rollback()
                logger.exception("Could not import the Kobo history of %s", submission_id)
                _note(db, run_uuid, Counter(history_checked=1, history_failed=1))
                continue
            _note(
                db,
                run_uuid,
                Counter(
                    history_checked=1,
                    history_versions=found["versions_added"],
                    history_out_of_date=found["out_of_date"],
                ),
            )
        _end(db, run_uuid)
        return {"status": "done", "submissions": len(ids)}


def fail_unexpectedly(run_id: str, exc: Exception) -> None:
    from services.database import SessionLocal

    with SessionLocal() as db:
        _end(db, UUID(str(run_id)), f"The import failed: {exc}"[:500])


@celery_app.task(bind=True, name="services.kobo_history.import_kobo_history_task", acks_late=True)
def import_kobo_history_task(self, run_id: str) -> dict[str, Any]:
    try:
        return run_history_import(run_id)
    except Exception as exc:
        logger.error("Kobo history import %s crashed: %s", run_id, exc, exc_info=True)
        try:
            fail_unexpectedly(run_id, exc)
        except Exception:
            logger.exception("Could not record the failure of import %s", run_id)
        raise
