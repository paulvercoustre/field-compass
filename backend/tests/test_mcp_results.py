"""An assistant's progress, data quality by question, form check and test copies."""

import json

import pytest

from database.models import SubmissionHistory, SurveyConfig, ValidationRule
from tests.market_actors_form import BASE
from tests.test_api_endpoints import TestingSessionLocal
from tests.test_mcp_review import SHORT, _flag
from tests.test_mcp_server import (
    _survey,
    _token,
    call,
    client,  # noqa: F401 -- fixture
)

TYPED = BASE["value_addition"]  # a text answer


def _configure(survey_id, **sections):
    with TestingSessionLocal() as db:
        survey = db.query(SurveyConfig).filter(SurveyConfig.survey_id == _uuid(survey_id)).one()
        survey.config_data = {**survey.config_data, **sections}
        db.commit()


def _uuid(value):
    from uuid import UUID

    return UUID(value)


def _sent(*categories):
    return [{**BASE, "sampling_category": category} for category in categories]


class TestProgress:
    def test_groups_furthest_behind_come_first(self, client):  # noqa: F811
        survey_id = _survey(
            "viewer", submissions=_sent("processor", "processor", "processor", "producer")
        )
        _configure(
            survey_id,
            sampling_frame={
                "mode": "by_variable",
                "variable": "sampling_category",
                "sampling_cols": ["sampling_category"],
                "targets_by_value": {"processor": 2, "producer": 5},
            },
        )
        result = call(client, _token(), "get_progress", survey_id=survey_id)
        overall = result["overall"]
        assert (overall["submissions"], overall["target"], overall["toward_target"]) == (4, 7, 3)
        assert overall["beyond_their_groups_target"] == 1
        groups = result["by_question"]["sampling_category"]["groups"]
        assert [(g["value"], g["submissions"], g["target"]) for g in groups] == [
            ("producer", 1, 5),
            ("processor", 3, 2),
        ]
        assert "by_combination" not in result
        assert result["link"].endswith(f"/surveys/{survey_id}/progress")

    def test_without_targets_there_is_no_percentage(self, client):  # noqa: F811
        result = call(
            client, _token(), "get_progress", survey_id=_survey(submissions=_sent("processor"))
        )
        assert result["overall"]["submissions"] == 1
        assert result["overall"]["percent"] is None and "no targets" in result["note"]

    def test_a_typed_answer_is_named_only_when_the_targets_name_it(self, client):  # noqa: F811
        survey_id = _survey(
            submissions=[
                BASE,
                {**BASE, "value_addition": "Planned place"},
                {**BASE, "value_addition": "Someone's own words"},
            ]
        )
        _configure(
            survey_id,
            sampling_frame={
                "mode": "uploaded",
                "sampling_cols": ["value_addition", "sampling_category"],
                "frame_data": [
                    {
                        "value_addition": "Planned place",
                        "sampling_category": "processor",
                        "target": 4,
                    }
                ],
            },
        )
        result = call(client, _token(), "get_progress", survey_id=survey_id)
        typed = result["by_question"]["value_addition"]
        assert [g["value"] for g in typed["groups"]] == ["Planned place"]
        assert (typed["not_named"]["groups"], typed["not_named"]["submissions"]) == (2, 2)
        assert result["by_combination"]["not_named"]["groups"] == 2
        assert TYPED not in json.dumps(result) and "own words" not in json.dumps(result)


class TestQuestions:
    def test_counts_and_reasons_without_any_answer(self, client):  # noqa: F811
        survey_id = _survey(
            "viewer", submissions=[{**BASE, "revenue_2026": "-99"}] * 3 + [BASE] * 3
        )
        _flag(survey_id, 1, {**SHORT, "field": "years_active", "check": "assistant_1"})
        with TestingSessionLocal() as db:
            db.add(
                ValidationRule(
                    survey_id=_uuid(survey_id),
                    rule_name="Too long in business",
                    rule_data={"check_id": "assistant_1", "issue": "x"},
                )
            )
            db.add(
                SubmissionHistory(
                    survey_id=_uuid(survey_id),
                    kobo_id=1,
                    deprecated_uuid="before",
                    data_delta=[
                        {"op": "replace", "path": "/value_addition", "old": TYPED, "value": "New"}
                    ],
                )
            )
            db.commit()
        result = call(client, _token(), "get_question_quality", survey_id=survey_id, limit=50)
        rows = {q["question"]: q for q in result["questions"]}
        assert result["submissions"] == 6 and result["total"] == len(rows)
        revenue = rows["revenue_2026"]
        assert revenue["dont_know"] == 3 and "many_dk" in revenue["look_at_it_for"]
        assert rows["years_active"]["flagged_by"] == {"Too long in business": 1}
        assert rows["value_addition"]["submissions_corrected_in_kobo"] == 1
        assert TYPED not in json.dumps(result)

    def test_pages_and_names(self, client):  # noqa: F811
        survey_id = _survey(submissions=[BASE])
        token = _token()
        first = call(client, token, "get_question_quality", survey_id=survey_id, limit=2)
        assert len(first["questions"]) == 2 and first["next_offset"] == 2
        one = call(
            client, token, "get_question_quality", survey_id=survey_id, questions=["years_active"]
        )
        assert [q["question"] for q in one["questions"]] == ["years_active"]
        wrong = call(client, token, "get_question_quality", survey_id=survey_id, questions=["nope"])
        assert "nope" in wrong["error"]


@pytest.mark.parametrize("tool", ["get_progress", "get_question_quality", "make_test_copy"])
def test_someone_elses_survey_is_closed(client, tool):  # noqa: F811
    assert "access" in call(client, _token(), tool, survey_id=_survey("none"))["error"]
    hidden = _survey()
    _configure(hidden, mcp_access_enabled=False)
    assert "turned off" in call(client, _token(), tool, survey_id=hidden)["error"]


def test_the_form_check_names_each_problem_once(client):  # noqa: F811
    from tests.market_actors_form import MARKET_ACTORS

    survey_id = _survey("viewer")
    never = {
        "type": "integer",
        "name": "never_asked",
        "label": "Never asked",
        "relevant": "${sampling_category} = 'nobody'",
    }
    _configure(survey_id, kobo_tool={**MARKET_ACTORS, "survey": [*MARKET_ACTORS["survey"], never]})
    report = call(client, _token(), "pretest_form", survey_id=survey_id)
    found = next(f for f in report["findings"] if "never_asked" in f["questions"])
    assert found["kind"] == "never_shown" and found["cause"] and found["fix"]
    read = {
        (problem["problem"], one["question"])
        for problem in report["form_problems"]
        for one in problem["found"]
    }
    assert ("unbounded_numeric", "never_asked") in read
    assert (
        not {
            ("condition_missing_choice", "never_asked"),
            ("unreachable_question", "never_asked"),
        }
        & read
    )


class TestCopies:
    def test_an_editor_makes_one_of_their_own(self, client):  # noqa: F811
        survey_id, token = _survey("editor", submissions=[BASE]), _token()
        made = call(client, token, "make_test_copy", survey_id=survey_id, with_ai=False)
        assert made["name"] == "Market actors (test 1)" and made["submissions"] > 50
        listed = {s["survey_id"]: s for s in call(client, token, "list_surveys")["surveys"]}
        assert listed[made["survey_id"]]["sample"] is True
        assert listed[made["survey_id"]]["your_access"] == "owner"
        assert listed[survey_id]["submissions"] == 1
        again = call(client, token, "make_test_copy", survey_id=made["survey_id"], with_ai=False)
        assert "test data already" in again["error"]

    def test_a_viewer_cannot(self, client):  # noqa: F811
        said = call(client, _token(), "make_test_copy", survey_id=_survey("viewer"), with_ai=False)
        assert "editor access" in said["error"]
