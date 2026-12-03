"""
Every version of each answer's transcript and translation, translations made
from an earlier transcript, and importing Kobo's own history. End to end
against the test database with the AI and Kobo replaced by fakes. See
docs/specs/version-history.md.
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy.orm import sessionmaker

import services.database as database
import services.kobo_history as kobo_history
import tests.test_transcription_jobs as jobs
import tests.test_translation as translating
from database.models import (
    AnswerTextVersion,
    AnswerTranslation,
    AudioTranscript,
    Notification,
    Run,
)
from etl.audio import audio_questions
from etl.translation import translation_input_hash
from routers.activity import stop_run_endpoint
from routers.kobo_history import import_history_from_kobo
from routers.transcription import get_submission_transcripts
from routers.translation import _counts, get_submission_translations, translate_now
from services import text_versions
from services.runs import sweep_runs
from services.translation_queue import TranslationQueuer, out_of_date
from tests.test_translation import (
    _consider,
    _FakeAI,
    _in_kobo,
    _row,
    _send,
    _transcript,
    _translate,
    _translating,
    _translation_reply,
)

owner = jobs.owner
survey = jobs.survey
env = jobs.env
kobo = jobs.kobo
ai = translating.ai

STORY = "interview/story"


def _versions(test_db, kind):
    return [
        (v.text, v.origin)
        for v in test_db.query(AnswerTextVersion)
        .filter_by(kind=kind)
        .order_by(AnswerTextVersion.made_at, AnswerTextVersion.version_id)
    ]


def _translated_and_sent(test_db, survey):
    """Ours: the story transcribed and translated here, both sent to Kobo."""
    submission, transcript = _transcript(
        test_db, survey, kobo_status="sent", kobo_version_uuid="v-ours"
    )
    text_versions.record_transcript(test_db, transcript)
    test_db.commit()
    _consider(test_db, survey, submission)
    _translate(test_db, _row(test_db))
    row = _row(test_db)
    row.kobo_status, row.kobo_version_uuid = "sent", "t-ours"
    test_db.commit()
    return submission, transcript


def _corrected_in_kobo(test_db, survey, submission, translation="It rained"):
    """A native speaker corrected the transcript in Kobo; the translation stayed."""
    _in_kobo(
        test_db,
        submission,
        {"languageCode": "en", "value": translation} if translation else None,
        transcript="Il a beaucoup plu",
    )
    jobs._queue(test_db, survey, submission)


class TestRecording:
    def test_a_transcript_made_here_is_a_version(self, test_db, survey, env):
        submission = jobs._submission(test_db, survey)
        _, rows = jobs._queue(test_db, survey, submission)
        jobs._run(test_db, rows[0])
        version = test_db.query(AnswerTextVersion).one()
        assert (version.kind, version.text, version.origin, version.model) == (
            "transcript",
            "Il a plu",
            "field_compass",
            "scribe_v2",
        )
        assert version.user_id == survey.user_id

    def test_kobos_correction_is_a_new_version_and_the_old_one_stays(self, test_db, survey, env):
        submission = jobs._submission(test_db, survey)
        _, rows = jobs._queue(test_db, survey, submission)
        jobs._run(test_db, rows[0])
        row = test_db.query(AudioTranscript).one()
        row.kobo_status, row.kobo_version_uuid = "sent", "v-ours"
        test_db.commit()
        jobs._in_kobo(submission, test_db, value="Il a plu")  # ours as sent: nothing new
        jobs._queue(test_db, survey, submission)
        assert _versions(test_db, "transcript") == [("Il a plu", "field_compass")]
        jobs._in_kobo(submission, test_db, value="Il a beaucoup plu")
        jobs._queue(test_db, survey, submission)
        assert _versions(test_db, "transcript") == [
            ("Il a plu", "field_compass"),
            ("Il a beaucoup plu", "kobo"),
        ]

    def test_removed_in_kobo_is_a_version_with_no_text(self, test_db, survey, ai):
        submission, transcript = _transcript(test_db, survey, source="kobo", kobo_status="sent")
        _in_kobo(test_db, submission, {"languageCode": "en", "value": "It rained"})
        text_versions.record_transcript(test_db, transcript)
        _consider(test_db, survey, submission)
        jobs._in_kobo(submission, test_db, value=None)
        jobs._queue(test_db, survey, submission)
        assert _versions(test_db, "transcript") == [("Il a plu", "kobo"), (None, "kobo")]
        assert _versions(test_db, "translation") == [("It rained", "kobo"), (None, "kobo")]

    def test_the_same_text_is_not_recorded_twice(self, test_db, survey):
        common = {
            "survey_id": survey.survey_id,
            "submission_id": 1,
            "question_path": STORY,
            "kind": "translation",
            "language": "eng",
            "origin": "field_compass",
        }
        first = translation_input_hash("Il a plu", "eng")
        assert text_versions.record(test_db, text="It rained", input_hash=first, **common)
        assert text_versions.record(test_db, text=" It rained ", input_hash=first, **common) is None
        # The same words translated from a corrected transcript: a new version.
        again = translation_input_hash("Il a plu !", "eng")
        assert text_versions.record(test_db, text="It rained", input_hash=again, **common)
        assert text_versions.record_removal(
            test_db, **{**common, "language": "eng", "kind": "translation"}
        )
        assert (
            text_versions.record_removal(
                test_db, **{**common, "language": "eng", "kind": "translation"}
            )
            is None
        )


class TestOutOfDate:
    def test_ours_sent_to_kobo_is_translated_again_once_its_transcript_is_corrected(
        self, test_db, survey, ai
    ):
        submission, transcript = _translated_and_sent(test_db, survey)
        _corrected_in_kobo(test_db, survey, submission)
        test_db.refresh(transcript)
        assert (transcript.source, transcript.text) == ("kobo", "Il a beaucoup plu")

        _consider(test_db, survey, submission)
        row = _row(test_db)
        assert (row.origin, row.status) == ("ai", "pending")
        assert row.input_hash == translation_input_hash("Il a beaucoup plu", "eng")
        # Nothing was transcribed again.
        assert test_db.query(AudioTranscript).one().text == "Il a beaucoup plu"

        # A pull before it is done: Kobo still shows ours of the old transcript.
        _consider(test_db, survey, submission)
        assert (_row(test_db).origin, _row(test_db).status) == ("ai", "pending")

        _FakeAI.outcome = "It rained a lot"
        _translate(test_db, _row(test_db))
        _consider(test_db, survey, submission)
        row = _row(test_db)
        assert (row.origin, row.text) == ("ai", "It rained a lot")
        assert _versions(test_db, "translation") == [
            ("It rained", "field_compass"),
            ("It rained a lot", "field_compass"),
        ]

    def test_translate_all_again_redoes_ours_already_in_kobo(self, test_db, survey, ai):
        submission, _ = _translated_and_sent(test_db, survey)
        _in_kobo(test_db, submission, {"languageCode": "en", "value": "It rained"})
        _consider(test_db, survey, submission)
        assert _row(test_db).status == "success"
        _consider(test_db, survey, submission, force=True)
        assert (_row(test_db).origin, _row(test_db).status) == ("ai", "pending")

    def test_kobos_of_an_earlier_transcript_stands_until_asked(self, test_db, survey, ai):
        submission, transcript = _transcript(test_db, survey, source="kobo", kobo_status="sent")
        _in_kobo(test_db, submission, {"languageCode": "en", "value": "It rained hard"})
        _consider(test_db, survey, submission)
        # Corrected in Kobo afterwards; Kobo's translation was not.
        _corrected_in_kobo(test_db, survey, submission, translation="It rained hard")
        test_db.refresh(transcript)
        _consider(test_db, survey, submission)
        row = _row(test_db)
        assert (row.origin, row.status) == ("kobo", "success")
        assert out_of_date(row, transcript)
        assert _counts(test_db, survey)["out_of_date"] == 1
        assert _counts(test_db, survey)["out_of_date_from_kobo"] == 1

        queuer = TranslationQueuer(test_db, survey, run_id=None, user_id=survey.user_id)
        replaced = queuer.consider_transcript(transcript, replace_out_of_date=True)
        test_db.commit()
        assert replaced is not None
        row = _row(test_db)
        assert (row.origin, row.status, row.kobo_status) == ("ai", "pending", "not_sent")
        # The next pull leaves ours alone: Kobo's is of an earlier transcript.
        _consider(test_db, survey, submission)
        assert (_row(test_db).origin, _row(test_db).status) == ("ai", "pending")
        _translate(test_db, _row(test_db))
        _consider(test_db, survey, submission)
        assert (_row(test_db).origin, _row(test_db).text) == ("ai", "It rained")
        assert _counts(test_db, survey)["out_of_date"] == 0

    def test_a_new_translation_typed_in_kobo_still_stands(self, test_db, survey, ai):
        submission, _ = _translated_and_sent(test_db, survey)
        _corrected_in_kobo(test_db, survey, submission, translation="It rained a great deal")
        _consider(test_db, survey, submission)
        row = _row(test_db)
        assert (row.origin, row.text) == ("kobo", "It rained a great deal")
        assert _versions(test_db, "translation")[-1] == ("It rained a great deal", "kobo")

    def test_the_out_of_date_run_translates_only_those(self, test_db, survey, ai, owner):
        submission, _ = _transcript(test_db, survey, source="kobo", kobo_status="sent")
        _in_kobo(test_db, submission, {"languageCode": "en", "value": "It rained hard"})
        typed = jobs._submission(test_db, survey, _id=2)
        typed.submission_data = {**typed.submission_data, "village": "Kabul"}
        test_db.commit()
        _consider(test_db, survey, submission)
        _corrected_in_kobo(test_db, survey, submission, translation="It rained hard")
        summary = translate_now(survey, test_db, owner, mode="out_of_date")
        assert summary["translations"]["queued"] == 1
        assert _row(test_db).status == "pending"
        assert test_db.query(AnswerTextVersion).filter_by(question_path="village").count() == 0

    def test_sent_over_kobos_translation_of_an_earlier_transcript(self, test_db, survey, ai, kobo):
        _translating(test_db, survey, send_to_kobo=True)
        submission, _ = _translated_and_sent(test_db, survey)
        _corrected_in_kobo(test_db, survey, submission)
        _consider(test_db, survey, submission)
        _FakeAI.outcome = "It rained a lot"
        _translate(test_db, _row(test_db))
        row = _row(test_db)
        assert row.kobo_status == "pending"
        # Kobo shows ours of the old transcript, saved there by someone else.
        old = {
            "_uuid": "t-resaved",
            "_dateCreated": "2026-10-06T10:00:00Z",
            "_data": {"language": "en", "value": "It rained"},
        }
        kobo.replies[("GET", "/supplement/")] = jobs._kobo_response(
            200, {STORY: {"manual_translation": {"en": {"_versions": [old]}}}}
        )
        kobo.replies[("PATCH", "/supplement/")] = _translation_reply(uuid="t-new")
        assert _send(test_db, row)["status"] == "sent"
        assert any(m == "PATCH" for m, _, _ in kobo.calls)
        latest = text_versions.latest(test_db, survey.survey_id, 1, STORY, "translation", "eng")
        assert (latest.text, latest.kobo_version_uuid) == ("It rained a lot", "t-new")


def _kobos_own(test_db, survey, text="It rained hard"):
    """A translation Kobo shows of the current transcript: typed there, or made there."""
    submission, transcript = _transcript(test_db, survey, source="kobo", kobo_status="sent")
    _in_kobo(test_db, submission, {"languageCode": "en", "value": text})
    _consider(test_db, survey, submission)
    assert (_row(test_db).origin, _row(test_db).text) == ("kobo", text)
    return submission, transcript


def _kobo_shows(kobo, text, uuid="t-kobo"):
    version = {
        "_uuid": uuid,
        "_dateCreated": "2026-10-06T10:00:00Z",
        "_data": {"language": "en", "value": text},
    }
    kobo.replies[("GET", "/supplement/")] = jobs._kobo_response(
        200, {STORY: {"manual_translation": {"en": {"_versions": [version]}}}}
    )


class TestTranslateEverything:
    def test_kobos_are_kept_unless_the_owner_includes_them(self, test_db, survey, ai, owner):
        submission, _ = _kobos_own(test_db, survey)
        translate_now(survey, test_db, owner, mode="all")
        assert (_row(test_db).origin, _row(test_db).status) == ("kobo", "success")

        summary = translate_now(survey, test_db, owner, mode="all", include_kobo=True)
        assert summary["translations"]["queued"] == 2  # the story, and the typed answer again
        row = _row(test_db)
        assert (row.origin, row.status, row.kobo_replaces) == ("ai", "pending", "It rained hard")

        # The next pull keeps ours: Kobo still shows the one replaced.
        _consider(test_db, survey, submission)
        assert (_row(test_db).origin, _row(test_db).status) == ("ai", "pending")
        _translate(test_db, _row(test_db))
        _consider(test_db, survey, submission)
        assert (_row(test_db).origin, _row(test_db).text) == ("ai", "It rained")
        assert _versions(test_db, "translation") == [
            ("It rained hard", "kobo"),
            ("It rained", "field_compass"),
        ]

    def test_one_typed_in_kobo_after_still_stands(self, test_db, survey, ai, owner):
        submission, _ = _kobos_own(test_db, survey)
        translate_now(survey, test_db, owner, mode="all", include_kobo=True)
        _translate(test_db, _row(test_db))
        _in_kobo(test_db, submission, {"languageCode": "en", "value": "It poured"})
        _consider(test_db, survey, submission)
        row = _row(test_db)
        assert (row.origin, row.text, row.kobo_replaces) == ("kobo", "It poured", None)

    def test_sent_over_the_one_replaced(self, test_db, survey, ai, owner, kobo):
        _translating(test_db, survey, send_to_kobo=True)
        _kobos_own(test_db, survey)
        translate_now(survey, test_db, owner, mode="all", include_kobo=True)
        _translate(test_db, _row(test_db))
        row = _row(test_db)
        assert row.kobo_status == "pending"
        _kobo_shows(kobo, "It rained hard")
        kobo.replies[("PATCH", "/supplement/")] = _translation_reply(uuid="t-new")
        assert _send(test_db, row)["status"] == "sent"
        assert any(m == "PATCH" for m, _, _ in kobo.calls)
        row = _row(test_db)
        assert (row.kobo_version_uuid, row.kobo_replaces) == ("t-new", None)

    def test_not_sent_over_one_typed_in_kobo_since(self, test_db, survey, ai, owner, kobo):
        _translating(test_db, survey, send_to_kobo=True)
        _kobos_own(test_db, survey)
        translate_now(survey, test_db, owner, mode="all", include_kobo=True)
        _translate(test_db, _row(test_db))
        _kobo_shows(kobo, "It poured")
        assert _send(test_db, _row(test_db))["status"] == "edited_in_kobo"
        assert not any(m == "PATCH" for m, _, _ in kobo.calls)


def _supplement():
    """Kobo's history: ours sent from the old survey, then a native speaker's correction."""
    return {
        STORY: {
            "manual_transcription": {
                "_versions": [
                    {
                        "_uuid": "v2",
                        "_dateCreated": "2026-11-02T10:00:00Z",
                        "_data": {"language": "fr", "value": "Il a beaucoup plu"},
                    },
                    {
                        "_uuid": "v1",
                        "_dateCreated": "2026-10-01T10:00:00Z",
                        "_data": {"language": "fr", "value": "Il a plu"},
                    },
                ]
            },
            "automatic_google_transcription": {
                "_versions": [
                    {
                        "_uuid": "g1",
                        "_dateCreated": "2026-09-30T10:00:00Z",
                        "_data": {"language": "fr", "value": "Il plu"},
                    }
                ]
            },
            "manual_translation": {
                "en": {
                    "_versions": [
                        {
                            "_uuid": "t1",
                            "_dateCreated": "2026-10-01T10:05:00Z",
                            "_data": {"language": "en", "value": "It rained"},
                            "_dependency": {"_actionId": "manual_transcription", "_uuid": "v1"},
                        }
                    ]
                }
            },
        }
    }


def _recreated(test_db, survey):
    """A new survey on the same Kobo project: it pulls the corrected transcript and the old translation."""
    submission, transcript = _transcript(
        test_db, survey, text="Il a beaucoup plu", source="kobo", kobo_status="sent"
    )
    text_versions.record_transcript(test_db, transcript)
    test_db.commit()
    _in_kobo(
        test_db,
        submission,
        {"languageCode": "en", "value": "It rained"},
        transcript="Il a beaucoup plu",
    )
    _consider(test_db, survey, submission)
    return submission, transcript


class TestKoboHistory:
    def test_a_pull_alone_cannot_tell(self, test_db, survey, ai):
        _, transcript = _recreated(test_db, survey)
        assert not out_of_date(_row(test_db), transcript)

    def test_the_import_records_kobos_versions_and_what_each_translated(self, test_db, survey, ai):
        submission, transcript = _recreated(test_db, survey)
        stats = kobo_history.import_supplement(
            test_db, survey, 1, _supplement(), audio_questions(survey.config_data)
        )
        test_db.commit()
        assert stats["out_of_date"] == 1
        assert _versions(test_db, "transcript") == [
            ("Il a plu", "kobo"),
            ("Il a beaucoup plu", "kobo"),
        ]  # Kobo's automatic one was never accepted: not shown, not recorded
        version = test_db.query(AnswerTextVersion).filter_by(kind="translation").one()
        assert (version.kobo_version_uuid, version.input_hash) == (
            "t1",
            translation_input_hash("Il a plu", "eng"),
        )
        assert out_of_date(_row(test_db), transcript)
        # Imported again: nothing new.
        again = kobo_history.import_supplement(
            test_db, survey, 1, _supplement(), audio_questions(survey.config_data)
        )
        assert again["versions_added"] == 0

        # Kobo's stands on the next pull, until the owner asks.
        _consider(test_db, survey, submission)
        assert (_row(test_db).origin, _row(test_db).status) == ("kobo", "success")
        queuer = TranslationQueuer(test_db, survey, run_id=None, user_id=survey.user_id)
        assert queuer.consider_transcript(transcript, replace_out_of_date=True) is not None
        test_db.commit()
        _consider(test_db, survey, submission)
        assert (_row(test_db).origin, _row(test_db).status) == ("ai", "pending")

    def test_the_run_reads_each_submission_once_and_finishes(
        self, test_db, survey, ai, owner, monkeypatch
    ):
        _recreated(test_db, survey)
        jobs._submission(test_db, survey, _id=2)  # nothing processed in Kobo: not read
        monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=test_db.get_bind()))
        monkeypatch.setattr(kobo_history, "KoboFetcher", jobs._FakeSupplementKobo)
        monkeypatch.setattr(kobo_history, "get_user_kobo_token", lambda user: "kobo-token")
        jobs._FakeSupplementKobo.calls = []
        jobs._FakeSupplementKobo.replies = {
            ("GET", "/supplement/"): jobs._kobo_response(200, _supplement())
        }
        queued = []
        monkeypatch.setattr(
            kobo_history.import_kobo_history_task,
            "apply_async",
            lambda args=None, **kwargs: queued.append(args),
        )
        summary = import_history_from_kobo(survey, test_db, owner)
        assert summary["kind"] == "kobo_history" and summary["history"]["done"] is False
        run_id = summary["run_id"]
        assert queued == [[run_id]]

        # The sweep does not finish it while it reads.
        sweep_runs(test_db)
        test_db.expire_all()
        assert test_db.get(Run, UUID(run_id)).status == "background"

        assert kobo_history.run_history_import(run_id, pause=0)["status"] == "done"
        test_db.expire_all()
        run = test_db.get(Run, UUID(run_id))
        assert run.status == "finished"
        assert (run.stats["history_total"], run.stats["history_checked"]) == (1, 1)
        assert run.stats["history_out_of_date"] == 1
        assert [e for m, e, _ in jobs._FakeSupplementKobo.calls] == [
            "/assets/test_asset_123/data/root-1/supplement/"
        ]
        note = test_db.query(Notification).one()
        assert "history imported from Kobo" in note.title
        assert "1 translation made from an earlier transcript" in note.body

    def test_no_kobo_key_fails_the_run(self, test_db, survey, ai, owner, monkeypatch):
        _recreated(test_db, survey)
        monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=test_db.get_bind()))
        monkeypatch.setattr(kobo_history, "get_user_kobo_token", lambda user: None)
        monkeypatch.setattr(
            kobo_history.import_kobo_history_task, "apply_async", lambda **kwargs: None
        )
        run_id = import_history_from_kobo(survey, test_db, owner)["run_id"]
        assert kobo_history.run_history_import(run_id, pause=0)["status"] == "failed"
        test_db.expire_all()
        run = test_db.get(Run, UUID(run_id))
        assert run.status == "failed" and "Kobo API key" in run.error
        note = test_db.query(Notification).one()
        assert note.title == "Couldn't import Test Survey's history from Kobo"

    def test_stopping_an_import_that_never_started_ends_it(
        self, test_db, survey, ai, owner, monkeypatch
    ):
        _recreated(test_db, survey)
        monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=test_db.get_bind()))
        monkeypatch.setattr(
            kobo_history.import_kobo_history_task, "apply_async", lambda **kwargs: None
        )
        run_id = import_history_from_kobo(survey, test_db, owner)["run_id"]

        summary = stop_run_endpoint(run_id, test_db, owner)
        assert summary["status"] == "stopped"
        # Its task, if it ever arrives, does nothing; a new import can start.
        assert kobo_history.run_history_import(run_id, pause=0) == {"status": "stale"}
        assert import_history_from_kobo(survey, test_db, owner)["status"] == "background"

    def test_an_import_that_stalls_is_failed_and_its_starter_told(
        self, test_db, survey, ai, owner, monkeypatch
    ):
        _recreated(test_db, survey)
        monkeypatch.setattr(
            kobo_history.import_kobo_history_task, "apply_async", lambda **kwargs: None
        )
        run_id = import_history_from_kobo(survey, test_db, owner)["run_id"]
        started = test_db.get(Run, UUID(run_id)).started_at

        sweep_runs(test_db, now=started + timedelta(hours=5))
        test_db.expire_all()
        assert test_db.get(Run, UUID(run_id)).status == "background"

        sweep_runs(test_db, now=started + timedelta(hours=7))
        test_db.expire_all()
        run = test_db.get(Run, UUID(run_id))
        assert run.status == "failed" and "stopped without finishing" in run.error
        note = test_db.query(Notification).one()
        assert note.title == "Couldn't import Test Survey's history from Kobo"
        assert note.user_id == owner.user_id


class TestShown:
    def test_a_submissions_translations_carry_their_history(self, test_db, survey, ai, owner):
        submission, _ = _translated_and_sent(test_db, survey)
        _corrected_in_kobo(test_db, survey, submission, translation="It rained hard")
        _consider(test_db, survey, submission)  # Kobo's, typed there
        test_db.query(AnswerTextVersion).filter_by(text="It rained hard").one()
        body = get_submission_translations(1, survey.survey_id, test_db, owner)
        story = body["answers"][STORY]
        assert story["out_of_date"] is False
        assert [(v["text"], v["origin"]) for v in story["versions"]] == [
            ("It rained hard", "kobo"),
            ("It rained", "field_compass"),
        ]
        assert story["versions"][1]["of_earlier_text"] is True
        assert story["versions"][1]["user_name"] == "Amina"

    def test_a_removed_translation_still_shows_its_history(self, test_db, survey, ai, owner):
        submission, transcript = _transcript(test_db, survey, source="kobo", kobo_status="sent")
        _in_kobo(test_db, submission, {"languageCode": "en", "value": "It rained"})
        text_versions.record_transcript(test_db, transcript)
        _consider(test_db, survey, submission)
        jobs._in_kobo(submission, test_db, value=None)  # removed in Kobo, with its translation
        jobs._queue(test_db, survey, submission)
        assert test_db.query(AnswerTranslation).filter_by(question_path=STORY).count() == 0

        story = get_submission_translations(1, survey.survey_id, test_db, owner)["answers"][STORY]
        assert (story["status"], story["text"], story["source"], story["origin"]) == (
            "removed",
            None,
            "transcript",
            "kobo",
        )
        assert [(v["text"], v["origin"]) for v in story["versions"]] == [
            (None, "kobo"),
            ("It rained", "kobo"),
        ]

    def test_a_submissions_transcripts_carry_their_history(self, test_db, survey, ai, owner):
        submission, _ = _translated_and_sent(test_db, survey)
        _corrected_in_kobo(test_db, survey, submission)
        body = get_submission_transcripts(1, survey.survey_id, test_db, owner)
        versions = body["answers"][0]["versions"]
        assert [(v["text"], v["origin"]) for v in versions] == [
            ("Il a beaucoup plu", "kobo"),
            ("Il a plu", "field_compass"),
        ]
