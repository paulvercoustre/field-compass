"""
The sample survey: made-up submissions with problems planted in them, to
try Field Compass without a Kobo project (services/sample_survey.py).
"""

from collections import Counter
from datetime import date, datetime, timedelta
from unittest.mock import patch
from uuid import UUID

import pytest

from database.models import SubmissionCurrent, SurveyConfig, ValidationRule
from services import rechecks, sample_survey
from services.survey_config import built_in_checks
from tests.test_api_endpoints import TestingSessionLocal, _ensure_test_user
from tests.test_mcp_server import (  # noqa: F401 -- fixture
    _token,
    call,
    client,
)

TODAY = date(2026, 12, 21)  # a Monday


def _added(today=TODAY):
    with TestingSessionLocal() as db:
        survey, _ = sample_survey.add(db, _ensure_test_user(db), today=today)
        return survey.survey_id


def _checked(survey_id):
    """The re-check a sample asks for, run now rather than by the worker."""
    with TestingSessionLocal() as db:
        assert rechecks.recheck(db, survey_id, now=datetime.utcnow() + timedelta(minutes=1)) == (
            "rechecked"
        )


def _no_kobo():
    """Any call to Kobo fails the test."""
    return patch(
        "etl.kobo_fetcher.KoboFetcher.__init__", side_effect=AssertionError("Kobo was called")
    )


class TestTheData:
    def test_the_same_for_everyone_but_the_dates(self):
        first, again = sample_survey.submissions(TODAY), sample_survey.submissions(TODAY)
        assert first == again
        assert len(first) == 130
        # Collection ends the working day before today, as if it were under way.
        assert max(row["today"] for row in first) == "2026-12-18"
        later = sample_survey.submissions(TODAY + timedelta(days=7))
        assert max(row["today"] for row in later) == "2026-12-25"

    def test_as_kobo_gives_them(self):
        row = sample_survey.submissions(TODAY)[0]
        assert row["start"].endswith("+03:00") and row["end"].endswith("+03:00")
        assert all(isinstance(value, str) for key, value in row.items() if key != "_id")

    def test_its_form_reads_like_a_kobo_project(self):
        form = sample_survey.form()
        names = [row["name"] for row in form.survey]
        assert names[:5] == ["start", "end", "today", "enumerator_id", "consent"]
        assert {"list_name": "shocks", "name": "dont_know", "label": "Don't know"} in form.choices


class TestAdding:
    def test_once_per_account_with_its_checks_on(self, client):  # noqa: F811
        first = client.post("/api/surveys/sample")
        assert first.status_code == 200, first.text
        assert first.json()["created"] is True
        again = client.post("/api/surveys/sample").json()
        assert again["created"] is False
        assert again["survey_id"] == first.json()["survey_id"]

        listed = {s["survey_id"]: s for s in client.get("/api/surveys").json()}
        assert listed[again["survey_id"]]["is_sample"] is True
        with TestingSessionLocal() as db:
            survey = db.get(SurveyConfig, UUID(again["survey_id"]))
            assert survey.kobo_asset_id is None
            assert survey.survey_name == "Sample: household survey"
            assert db.query(SubmissionCurrent).filter_by(survey_id=survey.survey_id).count() == 130
            names = {
                rule.rule_name
                for rule in db.query(ValidationRule).filter_by(
                    survey_id=survey.survey_id, is_active=True
                )
            }
            assert {
                "More young children than people",
                "Head of household younger than 15",
            } <= names
            on = {key for key, is_on in built_in_checks(survey.config_data) if is_on}
            assert {"duration_too_short", "interview_on_weekend", "date_out_of_range"} <= on

    def test_beside_a_survey_of_the_same_name(self, client):  # noqa: F811
        client.post("/api/surveys", json={"survey_name": "Sample: household survey"})
        added = client.post("/api/surveys/sample").json()
        assert added["survey_name"] == "Sample: household survey (2)"


def test_the_checks_find_what_was_planted(client):  # noqa: F811
    survey_id = _added()
    with _no_kobo():
        _checked(survey_id)
    with TestingSessionLocal() as db:
        rules = {
            f"rule_{str(r.rule_id)[:8]}": r.rule_name
            for r in db.query(ValidationRule).filter_by(survey_id=survey_id)
        }
        found = Counter(
            rules.get(issue["check"], issue["check"])
            for submission in db.query(SubmissionCurrent).filter_by(survey_id=survey_id)
            for issue in submission.data_quality_issues or []
        )
    assert found["date_out_of_range"] == 1  # the test interview
    assert found["interview_on_weekend"] == 3  # Leila's Saturday
    assert found["duration_too_short"] >= 5  # Joseph's rushed interviews
    assert found["outlier_income_last_month"] >= 2  # extra zeros
    assert found["outlier_hh_size"] == 1  # a household of 24
    assert found["missing_enumerator"] == 1
    assert found["More young children than people"] == 3
    assert found["Head of household younger than 15"] == 2
    assert found['"None" ticked with a shock'] == 2


class TestNoKobo:
    def test_decisions_stay_here(self, client):  # noqa: F811
        survey_id = _added()
        _checked(survey_id)
        with _no_kobo():
            decided = client.patch(
                f"/api/submissions/2/validation-status?survey_id={survey_id}",
                json={"validation_status": "Approved"},
            )
            assert decided.status_code == 200, decided.text
            assert decided.json()["kobo_validation_status"] == "Approved"
            clean = client.post(f"/api/submissions/approve-clean?survey_id={survey_id}")
            assert clean.status_code == 200, clean.text
            assert clean.json()["approved"] > 50 and clean.json()["failed"] == 0

    @pytest.mark.parametrize(
        ("method", "path", "body"),
        [
            ("post", "/api/etl/run/{id}", None),
            ("get", "/api/submissions/2/kobo-edit-url?survey_id={id}", None),
            ("put", "/api/surveys/{id}", {"kobo_asset_id": "aRealProject1"}),
        ],
    )
    def test_kobo_only_actions_say_why(self, client, method, path, body):  # noqa: F811
        survey_id = _added()
        with _no_kobo():
            response = getattr(client, method)(
                path.format(id=survey_id), **({"json": body} if body else {})
            )
        assert response.status_code == 400
        assert "sample survey" in response.json()["detail"]

    def test_a_settings_save_keeps_it_a_sample(self, client):  # noqa: F811
        survey_id = _added()
        config = client.get(f"/api/surveys/{survey_id}").json()["config_data"]
        config.pop("sample")
        assert (
            client.put(f"/api/surveys/{survey_id}", json={"config_data": config}).status_code == 200
        )
        listed = {s["survey_id"]: s for s in client.get("/api/surveys").json()}
        assert listed[str(survey_id)]["is_sample"] is True


class TestFromTheAssistant:
    def test_offered_before_any_survey_and_added_without_kobo(self, client):  # noqa: F811
        token = _token()
        assert "add_sample_survey" in call(client, token, "get_setup")["try_without_kobo"]
        added = call(client, token, "add_sample_survey")
        assert added["added_now"] is True and added["submissions"] == 130
        assert call(client, token, "add_sample_survey")["added_now"] is False

        setup = call(client, token, "get_setup")
        assert setup["try_without_kobo"] is None
        assert setup["surveys"][0]["sample"] is True
        assert call(client, token, "list_surveys")["surveys"][0]["sample"] is True


class TestOnlyTheServerMakesOne:
    def test_a_survey_cannot_be_created_as_a_sample(self, client):  # noqa: F811
        created = client.post(
            "/api/surveys",
            json={
                "survey_name": "Baseline",
                "kobo_asset_id": "aRealProject1",
                "config_data": {"sample": True},
            },
        )
        assert created.status_code == 201, created.text
        assert "sample" not in created.json()["config_data"]
        listed = {s["survey_id"]: s for s in client.get("/api/surveys").json()}
        assert listed[created.json()["survey_id"]]["is_sample"] is False

    def test_a_survey_reading_kobo_is_never_one(self):
        survey = SurveyConfig(kobo_asset_id="aRealProject1", config_data={"sample": True})
        assert sample_survey.is_sample(survey) is False
        assert sample_survey.is_sample(
            SurveyConfig(kobo_asset_id=None, config_data={"sample": True})
        )
