"""
Open answers: a survey's typed and recorded answers transcribed, translated
and reviewed by AI, set up in one place.

The three features keep their own settings in ``config_data``
(``audio_transcription``, ``translation`` and the AI review's keys in
``quality_checks``), which the pull, the queues and the workers read. This
module reads them as one list of questions, each with the steps its answers
go through, and writes them back together. Its own block, ``open_answers``,
holds what the three don't:

- ``acknowledged_at`` / ``acknowledged_by``: the owner confirmed, once, that
  respondents' consent allows sending recordings and answers to AI services.
- ``new_only_since``: per step, the moment the owner chose "Only new
  answers". Answers stored before it get no new transcript, translation or
  review for that step (services/transcription_queue.py, translation_queue.py,
  ai_review_queue.py), until the owner asks for the rest.

Answers already in are done when a saved change gives them something to do
(``steps_added``), if that fits this month's included usage (or is small on
the owner's own key); otherwise the owner is asked once, with the counts
(``backlog``). "Only new answers" stands until the owner chooses again: a
change that adds nothing to a step leaves its answers alone.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from database.models import AudioTranscript, SubmissionCurrent, SurveyConfig, User
from etl.audio import SOURCE_KOBO, answer_filename, transcription_settings
from etl.translation import translatable_questions, translation_settings
from services.ai_allowance import Account, checks_remaining, translations_remaining
from services.survey_config import get_quality_checks
from services.transcription_languages import normalize_language

logger = logging.getLogger(__name__)

SETTINGS_KEY = "open_answers"
TRANSCRIBE, TRANSLATE, REVIEW = "transcribe", "translate", "review"
STEPS = (TRANSCRIBE, TRANSLATE, REVIEW)
# What the team reads when nobody chose: most surveys are analysed in English.
DEFAULT_LANGUAGE = "eng"
# On the owner's own key nothing is counted against Field Compass, but it is
# still their money: more than this many of one kind of work is asked first.
OWN_KEY_ASK_ABOVE = 100
# A recording whose length isn't known yet is counted as this long.
ASSUMED_RECORDING_SECONDS = 60


# --- Questions --------------------------------------------------------------------

# Words in a question's name that mean it asks for personal information.
_PERSONAL_WORDS = {
    "phone",
    "tel",
    "telephone",
    "mobile",
    "cell",
    "whatsapp",
    "email",
    "mail",
    "passport",
    "nid",
    "cnic",
    "tazkira",
    "ssn",
    "address",
}
# "name" alone is personal unless the name is of a place or a thing.
_NOT_A_PERSON = {
    "village",
    "district",
    "province",
    "region",
    "county",
    "city",
    "town",
    "community",
    "camp",
    "site",
    "location",
    "place",
    "market",
    "school",
    "clinic",
    "facility",
    "org",
    "organisation",
    "organization",
    "ngo",
    "business",
    "company",
    "shop",
    "crop",
    "product",
    "item",
    "commodity",
    "brand",
    "project",
    "programme",
    "program",
    "survey",
}
_PERSONAL_LABEL = re.compile(
    r"\b(phone|mobile|telephone|whatsapp|e-?mail|passport|national id|id number|"
    r"home address|(your|respondent'?s?|interviewee'?s?|head'?s?) (full |first |last |family )?name|"
    r"name of (the )?(respondent|interviewee|household head|head of (the )?household|caller))\b",
    re.IGNORECASE,
)


def _words(text: str) -> set[str]:
    return {word for word in re.split(r"[^a-z]+", text.lower()) if word}


def looks_personal(name: str, label: str | None) -> bool:
    """Whether a question asks for personal information (PII): a name, a phone number, an ID."""
    words = _words(name)
    if words & _PERSONAL_WORDS:
        return True
    if words & {"name", "fname", "lname", "surname", "firstname", "lastname", "fullname"}:
        return not words & _NOT_A_PERSON
    return bool(label and _PERSONAL_LABEL.search(label))


@dataclass(frozen=True)
class OpenQuestion:
    path: str
    name: str
    label: str
    kind: str  # "audio" or "text"
    in_repeat: bool
    personal: bool


def open_questions(config_data: dict[str, Any] | None) -> list[OpenQuestion]:
    """The form's typed (text) and recorded (audio) questions, in form order."""
    return [
        OpenQuestion(
            path=q.path,
            name=q.name,
            label=q.label,
            kind=q.kind,
            in_repeat=q.in_repeat,
            personal=looks_personal(q.name, q.label),
        )
        for q in translatable_questions(config_data)
    ]


def default_steps(question: OpenQuestion) -> dict[str, bool]:
    """What a question's answers go through when the survey first turns this on."""
    on = not question.in_repeat and not question.personal
    return {
        TRANSCRIBE: on and question.kind == "audio",
        TRANSLATE: on,
        REVIEW: on,
    }


# --- Settings ------------------------------------------------------------------------


def _block(config_data: dict[str, Any] | None) -> dict[str, Any]:
    raw = (config_data or {}).get(SETTINGS_KEY)
    return dict(raw) if isinstance(raw, dict) else {}


def acknowledged(config_data: dict[str, Any] | None) -> bool:
    return bool(
        _block(config_data).get("acknowledged_at")
        or transcription_settings(config_data).acknowledged_at
    )


def read(config_data: dict[str, Any] | None) -> dict[str, Any]:
    """
    The survey's settings as one: on or off, the language, Kobo, and each
    question's steps. Never set up: each question's suggested steps, off.
    """
    transcription = transcription_settings(config_data)
    translation = translation_settings(config_data)
    checks = get_quality_checks(config_data)
    reviewing = bool(checks.flag_llm_qualitative)
    reviewed = set(checks.llm_qualitative_fields or [])
    transcribed = set(transcription.questions) if transcription.enabled else set()
    translated = set(translation.questions) if translation.enabled else set()
    questions = open_questions(config_data)
    enabled = bool(transcribed or translated or (reviewing and reviewed))
    set_up = enabled or bool(_block(config_data)) or bool(transcription.raw)

    rows = []
    for q in questions:
        if set_up:
            steps = {
                TRANSCRIBE: q.kind == "audio" and q.path in transcribed,
                TRANSLATE: q.path in translated,
                REVIEW: reviewing and q.name in reviewed,
            }
        else:
            steps = default_steps(q)
        rows.append(
            {
                "path": q.path,
                "name": q.name,
                "label": q.label,
                "kind": q.kind,
                "in_repeat": q.in_repeat,
                "personal": q.personal,
                **steps,
            }
        )
    since = _block(config_data).get("new_only_since") or {}
    return {
        "enabled": enabled,
        "set_up": set_up,
        "acknowledged": acknowledged(config_data),
        "language": translation.language or DEFAULT_LANGUAGE,
        "recording_language": transcription.language,
        "multiple_speakers": transcription.multiple_speakers,
        # Saved in Kobo too, unless the owner turned it off: on by default.
        "send_to_kobo": (transcription.send_to_kobo or translation.send_to_kobo)
        if set_up
        else True,
        "questions": rows,
        "new_only_since": {step: since.get(step) for step in STEPS if since.get(step)},
    }


class SettingsError(ValueError):
    """A change that can't be saved; the message says why, for the owner."""


@dataclass
class Change:
    enabled: bool
    language: str | None
    send_to_kobo: bool
    multiple_speakers: bool
    recording_language: str | None
    questions: list[dict[str, Any]]
    acknowledge: bool = False


def write(config_data: dict[str, Any] | None, change: Change, user: User) -> dict[str, Any]:
    """
    The new ``config_data`` with the change in the three features' settings.
    Raises SettingsError when it can't be saved.
    """
    config = dict(config_data or {})
    by_path = {q.path: q for q in open_questions(config)}
    steps: dict[str, dict[str, bool]] = {}
    for row in change.questions:
        path = row.get("path")
        question = by_path.get(path) if isinstance(path, str) else None
        if question is None:
            raise SettingsError(f"“{path}” is not a typed or recorded question in this form.")
        wanted = {step: bool(row.get(step)) for step in STEPS}
        if question.kind != "audio":
            wanted[TRANSCRIBE] = False
        elif not wanted[TRANSCRIBE]:
            # The AI reviews a recording's transcript: without one it would
            # review a blank answer.
            wanted[REVIEW] = False
        if any(wanted.values()) and question.in_repeat:
            raise SettingsError(
                f"“{question.label}” is inside a repeat group; its answers can't be used yet."
            )
        steps[question.path] = wanted

    def chosen(step: str) -> list[str]:
        return [q.path for q in by_path.values() if steps.get(q.path, {}).get(step)]

    transcribe, translate = chosen(TRANSCRIBE), chosen(TRANSLATE)
    review = [by_path[path].name for path in chosen(REVIEW)]
    if change.enabled and not (transcribe or translate or review):
        raise SettingsError("Choose at least one question.")

    language = normalize_language(change.language) if change.language else None
    if change.language and language is None:
        raise SettingsError(f"Answers can't be translated into “{change.language}”.")
    language = language or DEFAULT_LANGUAGE
    recording_language = None
    if change.recording_language:
        recording_language = normalize_language(change.recording_language)
        if recording_language is None:
            raise SettingsError(
                f"Recordings in “{change.recording_language}” can't be transcribed."
            )

    block = _block(config)
    transcription = transcription_settings(config)
    acknowledged_at = block.get("acknowledged_at") or transcription.acknowledged_at
    acknowledged_by = block.get("acknowledged_by") or transcription.acknowledged_by
    if change.enabled and not acknowledged_at:
        if not change.acknowledge:
            raise SettingsError(
                "Confirm that respondents' consent allows sending answers to AI services first."
            )
        acknowledged_at = datetime.utcnow().isoformat() + "Z"
        acknowledged_by = str(user.user_id)

    on = change.enabled
    config["audio_transcription"] = {
        **transcription.raw,
        "enabled": on and bool(transcribe),
        "questions": transcribe,
        "language": recording_language,
        "multiple_speakers": change.multiple_speakers,
        "send_to_kobo": change.send_to_kobo,
        "acknowledged_at": acknowledged_at,
        "acknowledged_by": acknowledged_by,
        # Saving again is how the owner says a Kobo problem is fixed.
        "kobo_pause": None,
    }
    config["translation"] = {
        "enabled": on and bool(translate),
        "language": language,
        "questions": translate,
        "send_to_kobo": change.send_to_kobo,
    }
    checks = dict(config.get("quality_checks") or {})
    checks["flag_llm_qualitative"] = on and bool(review)
    checks["llm_qualitative_fields"] = review
    config["quality_checks"] = checks
    block.update(acknowledged_at=acknowledged_at, acknowledged_by=acknowledged_by)
    config[SETTINGS_KEY] = block
    return config


# --- Answers already in ------------------------------------------------------------


def _naive(value: datetime | None) -> datetime | None:
    """UTC without a zone: Postgres gives times with one, SQLite and utcnow() without."""
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def new_only_since(config_data: dict[str, Any] | None, step: str) -> datetime | None:
    """When the owner chose "Only new answers" for this step, if they did."""
    value = (_block(config_data).get("new_only_since") or {}).get(step)
    if not isinstance(value, str):
        return None
    try:
        return _naive(datetime.fromisoformat(value.rstrip("Z")))
    except ValueError:
        return None


def held_back(config_data: dict[str, Any] | None, step: str, submission: SubmissionCurrent) -> bool:
    """Whether this submission came in before "Only new answers" was chosen for this step."""
    since = new_only_since(config_data, step)
    stored = _naive(submission.created_at)
    return since is not None and stored is not None and stored < since


def keep_new_only(config_data: dict[str, Any] | None, steps: list[str]) -> dict[str, Any]:
    """The new ``config_data``: answers stored from now on only, for these steps."""
    config = dict(config_data or {})
    block = _block(config)
    since = dict(block.get("new_only_since") or {})
    now = datetime.utcnow().isoformat() + "Z"
    for step in steps:
        since[step] = now
    block["new_only_since"] = since
    config[SETTINGS_KEY] = block
    return config


def include_step(config_data: dict[str, Any] | None, step: str) -> dict[str, Any]:
    """
    The new ``config_data``: every answer, whenever it came in, for this step.
    The owner asked for all of them again ("Transcribe all again"…), which
    reaches the answers held back by "Only new answers" too.
    """
    config = dict(config_data or {})
    block = _block(config)
    since = dict(block.get("new_only_since") or {})
    if since.pop(step, None) is None:
        return config
    block["new_only_since"] = since
    config[SETTINGS_KEY] = block
    return config


def steps_added(before: dict[str, Any] | None, after: dict[str, Any] | None) -> list[str]:
    """
    The steps a change of settings gives the answers already in something new
    to do for: a question added to the step (all of them when it is turned
    on), or another language to translate into. Nothing else does: not saving
    in Kobo, not a question taken out, not a model changed on the server.
    """

    def wanted(config_data: dict[str, Any] | None) -> dict[str, set[str]]:
        transcription = transcription_settings(config_data)
        translation = translation_settings(config_data)
        checks = get_quality_checks(config_data)
        return {
            TRANSCRIBE: set(transcription.questions) if transcription.enabled else set(),
            # With the language: a question in another one is a new thing to do.
            TRANSLATE: {f"{translation.language}:{path}" for path in translation.questions}
            if translation.enabled
            else set(),
            REVIEW: set(checks.llm_qualitative_fields or [])
            if checks.flag_llm_qualitative
            else set(),
        }

    old, new = wanted(before), wanted(after)
    return [step for step in STEPS if new[step] - old[step]]


def _recordings_to_transcribe(db: Session, survey: SurveyConfig) -> tuple[int, float]:
    """Recordings of the chosen questions with no transcript yet, and about how many seconds."""
    from etl.audio import selected_questions

    settings = transcription_settings(survey.config_data)
    questions = selected_questions(survey.config_data) if settings.active else []
    if not questions:
        return 0, 0.0
    have = {
        (submission_id, path)
        for submission_id, path in db.query(
            AudioTranscript.submission_id, AudioTranscript.question_path
        ).filter(
            AudioTranscript.survey_id == survey.survey_id,
            (AudioTranscript.source == SOURCE_KOBO)
            | AudioTranscript.status.in_(("success", "skipped", "pending", "running")),
        )
    }
    count = 0
    for submission_id, data in db.query(
        SubmissionCurrent._id, SubmissionCurrent.submission_data
    ).filter(SubmissionCurrent.survey_id == survey.survey_id):
        for question in questions:
            if answer_filename(data or {}, question) and (submission_id, question.path) not in have:
                count += 1
    average = (
        db.query(func.avg(AudioTranscript.audio_seconds))
        .filter(
            AudioTranscript.survey_id == survey.survey_id,
            AudioTranscript.audio_seconds.isnot(None),
        )
        .scalar()
    )
    seconds = float(average) if average else ASSUMED_RECORDING_SECONDS
    return count, count * seconds


def _reviews_due(db: Session, survey: SurveyConfig) -> int:
    """
    Submissions whose AI review would be queued now, decided as the queue
    decides (never reviewed, other settings, changed answers, a failure to
    retry…), the cut-off aside.
    """
    checks = get_quality_checks(survey.config_data)
    if not checks.flag_llm_qualitative or not checks.llm_qualitative_fields:
        return 0
    from etl.hfc_engine import HFCEngine
    from services.ai_review_queue import AIReviewQueuer, all_transcript_views

    engine = HFCEngine(db, survey)
    queuer = AIReviewQueuer(db, survey, engine)
    by_submission = all_transcript_views(db, survey.survey_id) if queuer.audio_fields else None
    count = 0
    for submission in db.query(SubmissionCurrent).filter(
        SubmissionCurrent.survey_id == survey.survey_id
    ):
        transcripts = by_submission.get(submission._id, {}) if by_submission is not None else None
        data, _ = queuer.review_input(submission, transcripts=transcripts)
        needs, _ = engine.needs_llm_qualitative_check(
            submission=submission,
            llm_rules_hash=queuer.rules_hash,
            llm_input_hash=engine.compute_llm_input_hash(data),
        )
        count += bool(needs)
    return count


def backlog(db: Session, survey: SurveyConfig, steps: Collection[str] = STEPS) -> dict[str, Any]:
    """
    What the answers already in still need for these steps, with the settings
    as saved, and whether it fits this month's included usage (or is small on
    the owner's own key). "Only new answers" is left out: this is what asking
    for the rest would do.
    """
    from routers.translation import _missing
    from services.ai_providers import survey_connection, translation_connection
    from services.transcription_allowance import seconds_remaining
    from services.transcription_keys import resolve_transcription_key

    account = Account.of(survey)
    recordings, seconds = _recordings_to_transcribe(db, survey) if TRANSCRIBE in steps else (0, 0.0)
    translations = _missing(db, survey) if TRANSLATE in steps else 0
    reviews = _reviews_due(db, survey) if REVIEW in steps else 0

    key = resolve_transcription_key(db, survey)
    minutes_left = (
        round(seconds_remaining(db, account) / 60, 1) if key.counts_against_allowance else None
    )
    translations_left = (
        None if translation_connection(db, survey) else translations_remaining(db, account)
    )
    reviews_left = None if survey_connection(db, survey) else checks_remaining(db, account)

    def fits(count: int, left: float | None, amount: float | None = None) -> bool:
        if count == 0:
            return True
        if left is None:
            return count <= OWN_KEY_ASK_ABOVE
        return (amount if amount is not None else count) <= left

    parts = {
        TRANSCRIBE: {
            "count": recordings,
            "minutes": round(seconds / 60) if recordings else 0,
            "left": minutes_left,
            "fits": fits(recordings, minutes_left, seconds / 60),
        },
        TRANSLATE: {
            "count": translations,
            "left": translations_left,
            "fits": fits(translations, translations_left),
        },
        REVIEW: {
            "count": reviews,
            "left": reviews_left,
            "fits": fits(reviews, reviews_left),
        },
    }
    return {
        **parts,
        "submissions": db.query(func.count(SubmissionCurrent._id))
        .filter(SubmissionCurrent.survey_id == survey.survey_id)
        .scalar()
        or 0,
        "any": any(part["count"] for part in parts.values()),
        "fits": all(part["fits"] for part in parts.values()),
    }


def do_backlog(
    db: Session, survey: SurveyConfig, user: User, steps: Collection[str] = STEPS
) -> UUID | None:
    """
    Transcribe, translate and review the answers already in, now, in one
    background run: these steps only (a transcript made here still goes on to
    its translation and review). Returns the run, or None when there was
    nothing to do. Committed.
    """
    from etl.hfc_engine import HFCEngine
    from services.ai_review_queue import AIReviewQueuer
    from services.runs import OPEN_ANSWERS, finish_if_done, start_background_run, update_stats
    from services.transcription_queue import TranscriptionQueuer
    from services.translation_queue import TranslationQueuer

    run = start_background_run(db, survey, OPEN_ANSWERS, user)
    transcriptions = TranscriptionQueuer(db, survey, run_id=run.run_id, user_id=user.user_id)
    translations = TranslationQueuer(db, survey, run_id=run.run_id, user_id=user.user_id)
    engine = HFCEngine(db, survey)
    reviews = (
        AIReviewQueuer(db, survey, engine, run_id=run.run_id)
        if REVIEW in steps and engine.flag_llm_qualitative
        else None
    )
    submissions = (
        db.query(SubmissionCurrent)
        .filter(SubmissionCurrent.survey_id == survey.survey_id)
        .order_by(SubmissionCurrent._submission_time.desc())
        .all()
    )
    for submission in submissions:
        rows = transcriptions.consider(submission) if TRANSCRIBE in steps else []
        if rows:
            db.flush()
            transcriptions.queue(rows)
        translated = translations.consider_submission(submission) if TRANSLATE in steps else []
        if translated:
            db.flush()
            translations.queue(translated)
        if reviews is not None:
            reviews.consider(submission)
    stats: dict[str, Any] = {**transcriptions.stats, **translations.stats}
    if reviews is not None:
        stats.update(reviews.stats)
    update_stats(run, **stats)
    db.commit()
    transcriptions.dispatch()
    translations.dispatch()
    if reviews is not None:
        reviews.dispatch()
    finish_if_done(db, run.run_id)
    return run.run_id
