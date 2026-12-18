"""Open answers through the API: one place to set up transcription, translation and AI review."""

import pytest

import routers.open_answers as open_answers_router
import tests.test_runs_api as runs_api
from database.models import SurveyConfig
from services import open_answers

# The runs API tests' fixtures: a client signed in as the survey's owner.
client = runs_api.client
db = runs_api.db
survey = runs_api.survey

URL = "/api/surveys/{}/open-answers"

STEPS = [
    {"path": "village", "translate": True, "review": True},
    {"path": "interview/story", "transcribe": True, "translate": True, "review": True},
]


def _backlog(count, fits):
    part = {"count": count, "left": 10, "fits": fits}
    return {
        "transcribe": {**part, "minutes": count},
        "translate": dict(part),
        "review": {**part, "count": 0, "fits": True},
        "submissions": count,
        "any": count > 0,
        "fits": fits,
    }


def test_suggests_the_form_s_open_questions(client, survey):
    body = client.get(URL.format(survey.survey_id)).json()

    assert body["enabled"] is False
    assert body["can_edit"] is True
    assert body["has_audio"] is True
    assert body["send_to_kobo"] is True
    story = next(q for q in body["questions"] if q["path"] == "interview/story")
    assert (story["transcribe"], story["translate"], story["review"]) == (True, True, True)
    # Answers in repeat groups can't be used yet.
    voice = next(q for q in body["questions"] if q["name"] == "voice")
    assert voice["in_repeat"] and not (voice["transcribe"] or voice["translate"])
    assert {"transcription", "translation", "review"} <= body.keys()


def test_turning_it_on_needs_consent(client, survey):
    response = client.put(URL.format(survey.survey_id), json={"enabled": True, "questions": STEPS})
    assert response.status_code == 400
    assert "consent" in response.json()["detail"]


def test_saving_writes_all_three_and_does_what_fits(client, db, survey, monkeypatch):
    done = []
    monkeypatch.setattr(open_answers, "backlog", lambda db, survey, steps=None: _backlog(3, True))
    monkeypatch.setattr(
        open_answers, "do_backlog", lambda db, survey, user, steps: done.append(survey.survey_id)
    )

    response = client.put(
        URL.format(survey.survey_id),
        json={"enabled": True, "questions": STEPS, "acknowledge": True},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["asked"] is False
    assert done == [survey.survey_id]
    assert body["settings"]["enabled"] is True
    db.refresh(db.get(SurveyConfig, survey.survey_id))
    config = db.get(SurveyConfig, survey.survey_id).config_data
    assert config["audio_transcription"]["questions"] == ["interview/story"]
    assert config["translation"]["questions"] == ["village", "interview/story"]
    assert config["translation"]["send_to_kobo"] is True
    assert config["quality_checks"]["llm_qualitative_fields"] == ["village", "story"]


def test_too_much_is_asked_first(client, db, survey, monkeypatch):
    done = []
    monkeypatch.setattr(
        open_answers, "backlog", lambda db, survey, steps=None: _backlog(400, False)
    )
    monkeypatch.setattr(
        open_answers, "do_backlog", lambda db, survey, user, steps: done.append(survey.survey_id)
    )

    body = client.put(
        URL.format(survey.survey_id),
        json={"enabled": True, "questions": STEPS, "acknowledge": True},
    ).json()

    assert body["asked"] is True
    assert body["backlog"]["transcribe"]["count"] == 400
    # Nothing is saved yet: closing the dialog leaves open answers off.
    assert body["settings"]["enabled"] is False
    db.refresh(db.get(SurveyConfig, survey.survey_id))
    assert not (db.get(SurveyConfig, survey.survey_id).config_data.get("translation") or {}).get(
        "enabled"
    )
    assert done == []

    # Only new answers: saved with what they needed held back, step by step.
    body = client.put(
        URL.format(survey.survey_id),
        json={"enabled": True, "questions": STEPS, "acknowledge": True, "answers_in": "new_only"},
    ).json()
    assert body["asked"] is False
    assert body["settings"]["enabled"] is True
    assert set(body["settings"]["new_only_since"]) == {"transcribe", "translate"}
    assert done == []

    # Later, from the More menu: all of them after all.
    body = client.post(URL.format(survey.survey_id) + "/answers-in", json={"choice": "all"}).json()
    assert body["settings"]["new_only_since"] == {}
    assert done == [survey.survey_id]


def test_survey_put_preserves_open_answers_state(client, db, survey, monkeypatch):
    monkeypatch.setattr(
        open_answers, "backlog", lambda db, survey, steps=None: _backlog(400, False)
    )
    client.put(
        URL.format(survey.survey_id),
        json={"enabled": True, "questions": STEPS, "acknowledge": True, "answers_in": "new_only"},
    )
    config = client.get(f"/api/surveys/{survey.survey_id}").json()["config_data"]
    assert "open_answers" in config
    config.pop("open_answers")

    response = client.put(f"/api/surveys/{survey.survey_id}", json={"config_data": config})
    assert response.status_code == 200
    saved = response.json()["config_data"]["open_answers"]
    assert saved["acknowledged_at"]
    assert set(saved["new_only_since"]) == {"transcribe", "translate"}


def test_saving_it_off_starts_nothing(client, survey, monkeypatch):
    monkeypatch.setattr(
        open_answers_router.open_answers,
        "do_backlog",
        lambda *args: (_ for _ in ()).throw(AssertionError("nothing should start")),
    )
    body = client.put(
        URL.format(survey.survey_id),
        json={"enabled": False, "questions": STEPS},
    ).json()
    assert body["backlog"] is None
    assert body["run"] is None


def test_saved_but_waiting_for_a_confirmed_address(
    client, db, survey, monkeypatch, email_confirmation_required
):
    done = []
    monkeypatch.setattr(open_answers, "backlog", lambda db, survey, steps=None: _backlog(3, True))
    monkeypatch.setattr(
        open_answers, "do_backlog", lambda db, survey, user, steps: done.append(survey.survey_id)
    )

    response = client.put(
        URL.format(survey.survey_id),
        json={"enabled": True, "questions": STEPS, "acknowledge": True},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["blocked"] == "Confirm your email address to use AI features."
    assert body["asked"] is False
    assert body["settings"]["enabled"] is True
    assert done == []


def test_review_all_again_reaches_the_answers_held_back(client, db, survey):
    db_survey = db.get(SurveyConfig, survey.survey_id)
    db_survey.config_data = open_answers.keep_new_only(
        db_survey.config_data, ["review", "translate"]
    )
    db.commit()

    response = client.post(f"/api/surveys/{survey.survey_id}/ai-checks/rerun")

    assert response.status_code == 200
    db.refresh(db_survey)
    assert open_answers.new_only_since(db_survey.config_data, "review") is None
    assert open_answers.new_only_since(db_survey.config_data, "translate") is not None


def _chose_only_new(client, survey, monkeypatch, *, fits_now):
    """Open answers on, "Only new answers" chosen; what is already in ``fits_now`` or doesn't."""
    asked_for, done = [], []

    def backlog(db, survey, steps=open_answers.STEPS):
        asked_for.append(set(steps))
        return _backlog(400, fits_now)

    monkeypatch.setattr(open_answers, "backlog", backlog)
    monkeypatch.setattr(
        open_answers, "do_backlog", lambda db, survey, user, steps: done.append(set(steps))
    )
    body = client.put(
        URL.format(survey.survey_id),
        json={
            "enabled": True,
            "questions": STEPS[:1],
            "acknowledge": True,
            "answers_in": "new_only",
        },
    ).json()
    assert set(body["settings"]["new_only_since"]) == {"translate"}
    asked_for.clear()
    return asked_for, done


@pytest.mark.parametrize("fits_now", [True, False])
def test_only_new_answers_stands_when_something_else_is_saved(
    client, survey, monkeypatch, fits_now
):
    """Not asked again, nor done because a new month's allowance would now cover them."""
    asked_for, done = _chose_only_new(client, survey, monkeypatch, fits_now=fits_now)

    body = client.put(
        URL.format(survey.survey_id),
        json={"enabled": True, "questions": STEPS[:1], "send_to_kobo": False},
    ).json()

    assert (body["asked"], body["run"], body["backlog"]) == (False, None, None)
    assert body["settings"]["send_to_kobo"] is False
    assert set(body["settings"]["new_only_since"]) == {"translate"}
    assert asked_for == done == []


def test_a_question_added_where_only_new_was_chosen_is_asked_about(client, survey, monkeypatch):
    """Even when it fits: the count includes what the owner left out before."""
    asked_for, done = _chose_only_new(client, survey, monkeypatch, fits_now=True)
    more = [*STEPS[:1], {"path": "interview/story", "transcribe": True, "translate": True}]
    url = URL.format(survey.survey_id)

    body = client.put(url, json={"enabled": True, "questions": more}).json()
    assert body["asked"] is True
    # The review gets no new question: it is left alone.
    assert asked_for == [{"transcribe", "translate"}]
    assert done == []

    body = client.put(url, json={"enabled": True, "questions": more, "answers_in": "all"}).json()
    assert done == [{"transcribe", "translate"}]
    assert body["settings"]["new_only_since"] == {}
