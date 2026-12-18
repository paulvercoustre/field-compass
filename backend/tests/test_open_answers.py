"""
Open answers: transcription, translation and AI review set up as one list of
questions (services/open_answers.py), and "Only new answers" holding back the
answers already in, in all three queues.
"""

from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

import tests.test_transcription_jobs as jobs
from database.models import AudioTranscript
from etl.hfc_engine import HFCEngine
from services import open_answers
from services.ai_review_queue import AIReviewQueuer
from services.translation_queue import TranslationQueuer
from tests.test_transcription_jobs import _queue, _submission
from tests.test_translation import _answered, _FakeAI  # noqa: F401 -- fixtures below

owner = jobs.owner
survey = jobs.survey
env = jobs.env

FORM = {
    "survey": [
        {"type": "text", "name": "village", "label::English (en)": "Village name"},
        {"type": "text", "name": "why_no_sale", "label::English (en)": "Why didn't you sell?"},
        {"type": "text", "name": "resp_name", "label::English (en)": "Respondent's name"},
        {"type": "text", "name": "phone", "label::English (en)": "Phone"},
        {
            "type": "audio",
            "name": "story",
            "label::English (en)": "Story",
            "group_path": "interview",
        },
        {"type": "audio", "name": "voice", "label::English (en)": "Voice", "roster_name": "m"},
    ],
    "choices": [],
    "label_column_survey": "label::English (en)",
}
USER = SimpleNamespace(user_id=uuid4())


def _steps(settings, path):
    row = next(q for q in settings["questions"] if q["path"] == path)
    return {step: row[step] for step in open_answers.STEPS}


@pytest.mark.parametrize(
    ("name", "label", "personal"),
    [
        ("resp_name", "Respondent's name", True),
        ("phone", "Phone", True),
        ("hh_mobile_no", "Mobile number", True),
        ("email", None, True),
        ("q12", "What is your full name?", True),
        ("q13", "Name of the household head", True),
        ("village_name", "Name of the village", False),
        ("crop_name", "Main crop", False),
        ("why_no_sale", "Why didn't you sell?", False),
        ("story", "Tell us about the market", False),
    ],
)
def test_personal_information_is_recognised(name, label, personal):
    assert open_answers.looks_personal(name, label) is personal


class TestReading:
    def test_never_set_up_suggests_every_open_question_but_personal_ones(self):
        settings = open_answers.read({"kobo_tool": FORM})

        assert settings["enabled"] is False
        assert settings["set_up"] is False
        assert settings["language"] == "eng"
        assert settings["send_to_kobo"] is True
        assert _steps(settings, "interview/story") == {
            "transcribe": True,
            "translate": True,
            "review": True,
        }
        assert _steps(settings, "why_no_sale") == {
            "transcribe": False,
            "translate": True,
            "review": True,
        }
        for path in ("resp_name", "phone"):
            assert not any(_steps(settings, path).values())
            assert next(q for q in settings["questions"] if q["path"] == path)["personal"]
        # Answers in repeat groups can't be used yet.
        assert not any(_steps(settings, "voice").values())

    def test_the_three_features_read_as_one(self):
        settings = open_answers.read(
            {
                "kobo_tool": FORM,
                "audio_transcription": {"enabled": True, "questions": ["interview/story"]},
                "translation": {"enabled": True, "language": "fra", "questions": ["village"]},
                "quality_checks": {
                    "flag_llm_qualitative": True,
                    "llm_qualitative_fields": ["why_no_sale", "story"],
                },
            }
        )

        assert settings["enabled"] is True
        assert settings["language"] == "fra"
        # Set up: what is stored, not the suggestions.
        assert settings["send_to_kobo"] is False
        assert _steps(settings, "interview/story") == {
            "transcribe": True,
            "translate": False,
            "review": True,
        }
        assert _steps(settings, "village") == {
            "transcribe": False,
            "translate": True,
            "review": False,
        }
        assert _steps(settings, "why_no_sale")["review"] is True


class TestWriting:
    def _change(self, **overrides):
        values = {
            "enabled": True,
            "language": "eng",
            "send_to_kobo": True,
            "multiple_speakers": False,
            "recording_language": None,
            "questions": [
                {"path": "interview/story", "transcribe": True, "translate": True, "review": True},
                {"path": "why_no_sale", "translate": True, "review": True},
                {"path": "village", "translate": True},
            ],
            "acknowledge": True,
        }
        values.update(overrides)
        return open_answers.Change(**values)

    def test_writes_the_three_features_settings_together(self):
        config = open_answers.write({"kobo_tool": FORM}, self._change(), USER)

        assert config["audio_transcription"]["enabled"] is True
        assert config["audio_transcription"]["questions"] == ["interview/story"]
        assert config["audio_transcription"]["send_to_kobo"] is True
        assert config["audio_transcription"]["acknowledged_by"] == str(USER.user_id)
        assert config["translation"] == {
            "enabled": True,
            "language": "eng",
            "questions": ["village", "why_no_sale", "interview/story"],
            "send_to_kobo": True,
        }
        assert config["quality_checks"]["flag_llm_qualitative"] is True
        # The AI review names questions as the engine does: by name.
        assert config["quality_checks"]["llm_qualitative_fields"] == ["why_no_sale", "story"]
        assert open_answers.read(config)["acknowledged"] is True

    def test_turning_it_on_needs_consent_once(self):
        with pytest.raises(open_answers.SettingsError, match="consent"):
            open_answers.write({"kobo_tool": FORM}, self._change(acknowledge=False), USER)

        config = open_answers.write({"kobo_tool": FORM}, self._change(), USER)
        again = open_answers.write(config, self._change(acknowledge=False), USER)
        assert again["open_answers"]["acknowledged_at"]

    def test_off_keeps_the_choices_but_does_nothing(self):
        config = open_answers.write({"kobo_tool": FORM}, self._change(), USER)
        config = open_answers.write(config, self._change(enabled=False), USER)

        assert config["audio_transcription"]["enabled"] is False
        assert config["translation"]["enabled"] is False
        assert config["quality_checks"]["flag_llm_qualitative"] is False
        settings = open_answers.read(config)
        assert settings["enabled"] is False
        assert settings["set_up"] is True

    def test_other_quality_checks_are_kept(self):
        config = open_answers.write(
            {"kobo_tool": FORM, "quality_checks": {"flag_weekend": True}}, self._change(), USER
        )
        assert config["quality_checks"]["flag_weekend"] is True

    @pytest.mark.parametrize(
        ("overrides", "message"),
        [
            ({"questions": [{"path": "nope", "translate": True}]}, "not a typed or recorded"),
            ({"questions": [{"path": "voice", "transcribe": True}]}, "repeat group"),
            ({"questions": []}, "at least one"),
            ({"language": "klingon-ish"}, "can't be translated"),
        ],
    )
    def test_refuses_what_cant_be_saved(self, overrides, message):
        with pytest.raises(open_answers.SettingsError, match=message):
            open_answers.write({"kobo_tool": FORM}, self._change(**overrides), USER)

    def test_typed_questions_are_never_transcribed(self):
        change = self._change(
            questions=[{"path": "village", "transcribe": True, "translate": True}]
        )
        config = open_answers.write({"kobo_tool": FORM}, change, USER)
        assert config["audio_transcription"]["questions"] == []
        assert config["audio_transcription"]["enabled"] is False


class TestOnlyNewAnswers:
    def test_answers_stored_before_the_choice_are_held_back(self):
        config = open_answers.keep_new_only({}, ["translate"])
        since = open_answers.new_only_since(config, "translate")
        old = SimpleNamespace(created_at=since - timedelta(minutes=1))
        new = SimpleNamespace(created_at=since + timedelta(minutes=1))

        assert open_answers.held_back(config, "translate", old)
        assert not open_answers.held_back(config, "translate", new)
        assert not open_answers.held_back(config, "transcribe", old)
        assert not open_answers.held_back(
            open_answers.include_step(config, "translate"), "translate", old
        )

    def test_transcription_leaves_old_recordings(self, test_db, survey, env):
        old = _submission(test_db, survey, _id=1)
        survey.config_data = open_answers.keep_new_only(survey.config_data, ["transcribe"])
        test_db.commit()
        new = _submission(test_db, survey, _id=2)
        new.created_at = datetime.utcnow() + timedelta(seconds=5)
        test_db.commit()

        assert _queue(test_db, survey, old)[1] == []
        assert [row.submission_id for row in _queue(test_db, survey, new)[1]] == [2]
        assert test_db.query(AudioTranscript).filter_by(submission_id=1).count() == 0

    def test_translation_leaves_old_answers(self, test_db, survey, env, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-operator")
        survey.config_data = {
            **survey.config_data,
            "translation": {"enabled": True, "language": "eng", "questions": ["village"]},
        }
        test_db.commit()
        old = _answered(test_db, survey, _id=1, village="Kaboul")
        survey.config_data = open_answers.keep_new_only(survey.config_data, ["translate"])
        test_db.commit()
        new = _answered(test_db, survey, _id=2, village="Hérat")
        new.created_at = datetime.utcnow() + timedelta(seconds=5)
        test_db.commit()

        queuer = TranslationQueuer(test_db, survey, run_id=None, user_id=survey.user_id)
        assert queuer.consider_submission(old) == []
        assert [row.submission_id for row in queuer.consider_submission(new)] == [2]
        assert queuer.stats["translations_held_back"] == 1
        # "Translate all again" still reaches them: the owner asked.
        forced = queuer.consider_submission(old, force=True)
        assert [row.submission_id for row in forced] == [1]

    def test_ai_review_leaves_old_submissions(self, test_db, survey, env):
        survey.config_data = {
            **survey.config_data,
            "quality_checks": {"flag_llm_qualitative": True, "llm_qualitative_fields": ["village"]},
        }
        test_db.commit()
        old = _answered(test_db, survey, _id=1, village="Kaboul")
        survey.config_data = open_answers.keep_new_only(survey.config_data, ["review"])
        test_db.commit()

        queuer = AIReviewQueuer(test_db, survey, HFCEngine(test_db, survey))
        assert queuer.consider(old) == "held_back"
        assert queuer.stats["llm_held_back"] == 1


def test_answers_already_in_are_done_in_one_run(test_db, survey, owner, env, monkeypatch):
    """Transcribed, translated and reviewed in one background run, after a change of settings."""
    from database.models import Run
    from services.runs import OPEN_ANSWERS
    from services.transcription_worker import transcribe_recording_task
    from services.translation_worker import translate_answer_task
    from tests.test_transcription_jobs import _Recorder

    monkeypatch.setenv("OPENAI_API_KEY", "sk-operator")
    transcribe, translate = _Recorder(), _Recorder()
    monkeypatch.setattr(transcribe_recording_task, "apply_async", transcribe.apply_async)
    monkeypatch.setattr(translate_answer_task, "apply_async", translate.apply_async)
    survey.config_data = {
        **survey.config_data,
        "translation": {"enabled": True, "language": "eng", "questions": ["village"]},
        "quality_checks": {"flag_llm_qualitative": True, "llm_qualitative_fields": ["village"]},
    }
    test_db.commit()
    for _id in (1, 2):
        _answered(test_db, survey, _id=_id, village="Kaboul")

    backlog = open_answers.backlog(test_db, survey)
    assert backlog["transcribe"]["count"] == 2
    assert backlog["translate"]["count"] == 2
    assert backlog["review"]["count"] == 2
    assert backlog["any"]

    run_id = open_answers.do_backlog(test_db, survey, owner)

    run = test_db.get(Run, run_id)
    assert run.kind == OPEN_ANSWERS
    assert len(transcribe.sent) == 2
    assert len(translate.sent) == 2
    # The review reads the typed answer only, so it needn't wait for a transcript.
    assert len(env["ai_tasks"].sent) == 2
    assert open_answers.backlog(test_db, survey)["transcribe"]["count"] == 0


def test_a_recording_is_reviewed_only_with_its_transcript():
    change = open_answers.Change(
        enabled=True,
        language="eng",
        send_to_kobo=True,
        multiple_speakers=False,
        recording_language=None,
        questions=[
            {"path": "interview/story", "transcribe": False, "translate": True, "review": True},
            {"path": "why_no_sale", "translate": True, "review": True},
        ],
        acknowledge=True,
    )
    config = open_answers.write({"kobo_tool": FORM}, change, USER)
    # Without a transcript the AI would review a blank answer.
    assert config["quality_checks"]["llm_qualitative_fields"] == ["why_no_sale"]


def test_all_again_reaches_the_answers_held_back(test_db, survey, env):
    old = _submission(test_db, survey, _id=1)
    survey.config_data = open_answers.keep_new_only(survey.config_data, ["transcribe", "review"])
    test_db.commit()
    assert _queue(test_db, survey, old)[1] == []

    survey.config_data = open_answers.include_step(survey.config_data, "transcribe")
    test_db.commit()

    assert [row.submission_id for row in _queue(test_db, survey, old)[1]] == [1]
    # Only that step: the reviews are still held back.
    assert open_answers.new_only_since(survey.config_data, "review") is not None


def test_reviews_due_are_counted_as_the_queue_decides(test_db, survey, env):
    survey.config_data = {
        **survey.config_data,
        "quality_checks": {"flag_llm_qualitative": True, "llm_qualitative_fields": ["village"]},
    }
    test_db.commit()
    for _id in (1, 2, 3):
        _answered(test_db, survey, _id=_id, village="Kaboul")
    engine = HFCEngine(test_db, survey)
    queuer = AIReviewQueuer(test_db, survey, engine)
    for submission in test_db.query(jobs.SubmissionCurrent).all():
        data, _ = queuer.review_input(submission)
        submission.llm_rules_hash = queuer.rules_hash
        submission.llm_input_hash = engine.compute_llm_input_hash(data)
        submission.llm_check_status = "success"
    test_db.commit()
    assert open_answers._reviews_due(test_db, survey) == 0

    # Same settings, but a failed review and a changed answer: both run again.
    failed, changed, _ = test_db.query(jobs.SubmissionCurrent).order_by(jobs.SubmissionCurrent._id)
    failed.llm_check_status = "failed"
    failed.llm_last_error = "unavailable: try later"
    changed.submission_data = {**changed.submission_data, "village": "Hérat"}
    test_db.commit()

    assert open_answers._reviews_due(test_db, survey) == 2


class TestStepsAdded:
    BEFORE = {
        "audio_transcription": {"enabled": True, "questions": ["interview/story"]},
        "translation": {"enabled": True, "language": "eng", "questions": ["village"]},
        "quality_checks": {"flag_llm_qualitative": True, "llm_qualitative_fields": ["village"]},
    }

    def _after(self, **sections):
        return {k: {**self.BEFORE[k], **sections.get(k, {})} for k in self.BEFORE}

    def test_turning_it_on_adds_every_step_chosen(self):
        assert open_answers.steps_added({}, self.BEFORE) == ["transcribe", "translate", "review"]

    @pytest.mark.parametrize(
        ("change", "steps"),
        [
            ({}, []),
            ({"translation": {"send_to_kobo": True}}, []),
            ({"audio_transcription": {"multiple_speakers": True}}, []),
            # Taken out: nothing new to do for the answers already in.
            ({"translation": {"questions": []}}, []),
            ({"quality_checks": {"flag_llm_qualitative": False}}, []),
            ({"translation": {"language": "fra"}}, ["translate"]),
            ({"translation": {"questions": ["village", "why"]}}, ["translate"]),
            ({"quality_checks": {"llm_qualitative_fields": ["village", "why"]}}, ["review"]),
        ],
    )
    def test_only_what_the_change_adds(self, change, steps):
        assert open_answers.steps_added(self.BEFORE, self._after(**change)) == steps


def test_catching_up_one_step_leaves_the_others(test_db, survey, owner, env, monkeypatch):
    """A question added to the translation doesn't review every answer again."""
    from services.transcription_worker import transcribe_recording_task
    from services.translation_worker import translate_answer_task
    from tests.test_transcription_jobs import _Recorder

    monkeypatch.setenv("OPENAI_API_KEY", "sk-operator")
    transcribe, translate = _Recorder(), _Recorder()
    monkeypatch.setattr(transcribe_recording_task, "apply_async", transcribe.apply_async)
    monkeypatch.setattr(translate_answer_task, "apply_async", translate.apply_async)
    survey.config_data = {
        **survey.config_data,
        "translation": {"enabled": True, "language": "eng", "questions": ["village"]},
        "quality_checks": {"flag_llm_qualitative": True, "llm_qualitative_fields": ["village"]},
    }
    test_db.commit()
    _answered(test_db, survey, _id=1, village="Kaboul")

    backlog = open_answers.backlog(test_db, survey, ["translate"])
    assert [backlog[step]["count"] for step in open_answers.STEPS] == [0, 1, 0]

    open_answers.do_backlog(test_db, survey, owner, ["translate"])
    assert (len(transcribe.sent), len(translate.sent), len(env["ai_tasks"].sent)) == (0, 1, 0)
