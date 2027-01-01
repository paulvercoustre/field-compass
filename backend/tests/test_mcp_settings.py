"""
A survey's settings from an assistant: reading them, and its owner changing
them, checked against the form as the settings page checks them.
"""

from uuid import UUID

import pytest

from database.models import SurveyConfig, UpdateSchedule
from services.survey_config import built_in_checks
from tests.test_api_endpoints import TestingSessionLocal
from tests.test_mcp_server import (  # noqa: F401 -- fixture
    _survey,
    _token,
    call,
    client,
    rpc,
)


def _config(survey_id):
    with TestingSessionLocal() as db:
        return db.get(SurveyConfig, UUID(survey_id)).config_data


def _change(client, survey_id, **changes):  # noqa: F811
    return call(client, _token(), "update_survey_settings", survey_id=survey_id, changes=changes)


def _by_answer(question, *answers):
    groups = [{"answer": answer, "target": 5} for answer in answers]
    return {"kind": "by_answer", "question": question, "answers": groups}


def _by_group(*groups):
    return {
        "kind": "by_combination",
        "combinations": [{"answers": group, "target": 5} for group in groups],
    }


def test_read_as_the_checks_read_them(client):  # noqa: F811
    settings = call(client, _token(), "get_survey_settings", survey_id=_survey())
    assert settings["you_can_change_them"] is True
    assert settings["identifiers"]["enumerator"] == "enumerator_id"
    assert settings["identifiers"]["consent"] is None
    assert settings["dont_know"] == {
        "numeric_codes": [-99],
        "answer_options": ["dont_know"],
        "text_answers": [],
    }
    assert settings["checks"]["weekend"]["on"] is False
    assert settings["settings_page"].endswith("/settings")


def test_viewers_read_but_only_the_owner_changes(client):  # noqa: F811
    for level in ("viewer", "editor"):
        survey_id = _survey(level)
        assert (
            call(client, _token(), "get_survey_settings", survey_id=survey_id)[
                "you_can_change_them"
            ]
            is False
        )
        said = _change(client, survey_id, dont_know={"numeric_codes": [-98]})
        assert "Only the survey's owner" in said["error"]


def test_the_dont_know_code_of_number_answers(client):  # noqa: F811
    survey_id = _survey()
    result = _change(client, survey_id, dont_know={"numeric_codes": [-98, -999, -98]})
    assert result["saved"] is True
    assert result["dont_know"]["numeric_codes"] == [-98, -999]
    config = _config(survey_id)
    assert config["special_values"]["dk_value"] == [-98, -999]
    # Left out: left as it was.
    assert config["special_values"]["dk_string_value"] == ["dont_know"]
    # The stored submissions are checked again with the new code.
    with TestingSessionLocal() as db:
        assert db.get(UpdateSchedule, UUID(survey_id)).recheck_at is not None

    assert (
        _change(client, survey_id, dont_know={"numeric_codes": []})["dont_know"]["numeric_codes"]
        == []
    )


def test_the_dont_know_answers_of_text_questions(client):  # noqa: F811
    survey_id = _survey()
    typed = [" Ne sait pas ", "ne sait pas.", "dk", ""]
    result = _change(client, survey_id, dont_know={"text_answers": typed})
    assert result["dont_know"]["text_answers"] == ["Ne sait pas", "dk"]
    special = _config(survey_id)["special_values"]
    assert special["dk_text_values"] == ["Ne sait pas", "dk"]
    assert special["dk_string_value"] == ["dont_know"]


def test_identifiers_options_and_dates_are_checked_against_the_form(client):  # noqa: F811
    survey_id = _survey()
    before = _config(survey_id)
    said = _change(
        client,
        survey_id,
        identifiers={"consent": "consent_given"},
        dont_know={"answer_options": ["Don't know"]},
        collection_period={"start": "2026-12-20", "end": "2026-12-01"},
        interview_length={"min_minutes": 60, "max_minutes": 30},
    )["error"]
    assert "Nothing was saved" in said
    assert "no question named 'consent_given'" in said
    assert "use its name, not its label" in said
    assert "ends before it starts" in said
    assert "below the longest" in said
    assert _config(survey_id) == before


def test_identifiers_period_and_length(client):  # noqa: F811
    survey_id = _survey()
    result = _change(
        client,
        survey_id,
        identifiers={"enumerator": "", "date_interview": "today"},
        collection_period={"start": "2026-12-01", "end": "2026-12-31"},
        interview_length={"min_minutes": 15},
    )
    assert result["identifiers"]["enumerator"] is None
    assert result["identifiers"]["date_interview"] == "today"
    assert result["collection_period"] == {"start": "2026-12-01", "end": "2026-12-31"}
    assert result["interview_length"] == {"min_minutes": 15, "max_minutes": None}
    config = _config(survey_id)
    assert config["core_identifiers"]["uuid"] == "_uuid"
    assert dict(built_in_checks(config))["duration_too_short"] is True

    # Cleared as the settings page clears them.
    _change(
        client, survey_id, collection_period={"end": ""}, interview_length={"min_minutes": None}
    )
    params = _config(survey_id)["global_parameters"]
    assert params["data_collection_start_date"] == "2026-12-01"
    assert params["data_collection_end_date"] == ""
    assert params["min_survey_duration_minutes"] is None


def test_checks_are_stored_with_their_values(client):  # noqa: F811
    survey_id = _survey()
    _change(client, survey_id, collection_period={"start": "2026-12-01", "end": "2026-12-31"})
    result = _change(
        client,
        survey_id,
        checks={
            "out_of_period": True,
            "weekend": {"on": True, "days": [5, 4]},
            "office_hours": {"on": True, "start": "07:30"},
            "dont_know_rate": {"on": True, "threshold": 30},
            "outliers": {"on": True, "questions": ["years_active", "rose_area_jerib"]},
        },
    )
    checks = result["checks"]
    assert checks["weekend"] == {"on": True, "days": [4, 5], "day_names": ["Friday", "Saturday"]}
    assert checks["office_hours"] == {"on": True, "start": "07:30", "end": "17:00"}
    assert checks["dont_know_rate"] == {"on": True, "threshold": 30}
    stored = _config(survey_id)["quality_checks"]
    assert stored["outlier_variables"] == ["years_active", "rose_area_jerib"]
    assert stored["outlier_method"] == "auto"
    on = {key for key, is_on in built_in_checks(_config(survey_id)) if is_on}
    assert {
        "date_out_of_range",
        "interview_on_weekend",
        "interview_out_of_office_hours",
        "dk_percentage_high",
        "outliers",
    } <= on

    _change(client, survey_id, checks={"weekend": {"on": False}})
    assert _config(survey_id)["quality_checks"]["flag_weekend"] is False
    assert _config(survey_id)["quality_checks"]["weekend_days"] == [4, 5]


def test_limits_given_for_a_check_that_is_off_are_kept(client):  # noqa: F811
    survey_id = _survey()
    _change(client, survey_id, checks={"outliers": {"on": False, "method": "mad", "threshold": 4}})
    stored = _config(survey_id)["quality_checks"]
    assert stored["flag_outliers"] is False
    assert (stored["outlier_method"], stored["outlier_threshold"]) == ("mad", 4)
    # Turned on later, it uses them.
    result = _change(
        client, survey_id, checks={"outliers": {"on": True, "questions": ["years_active"]}}
    )
    assert result["checks"]["outliers"] == {
        "on": True,
        "questions": ["years_active"],
        "method": "mad",
        "threshold": 4,
        "log_scale_questions": [],
    }


def test_outliers_take_automatic_limits_unless_a_method_or_threshold_is_given(client):  # noqa: F811
    survey_id = _survey()

    def method(**outliers):
        result = _change(client, survey_id, checks={"outliers": {"on": True, **outliers}})
        return result["checks"]["outliers"]["method"]

    assert method(questions=["years_active"]) == "auto"
    assert method(threshold=2.5) == "iqr"
    # It is on: its method is kept.
    assert method(questions=["years_active", "rose_area_jerib"]) == "iqr"
    assert method(method="auto") == "auto"


def test_a_log_scale_for_some_of_the_outlier_questions(client):  # noqa: F811
    survey_id = _survey()
    outliers = {
        "on": True,
        "questions": ["years_active", "rose_area_jerib"],
        "log_scale_questions": ["rose_area_jerib"],
    }
    result = _change(client, survey_id, checks={"outliers": outliers})["checks"]["outliers"]
    # Asked for by hand, so not automatic limits.
    assert (result["method"], result["log_scale_questions"]) == ("iqr", ["rose_area_jerib"])
    # Left out, it stays, for the questions still checked.
    result = _change(client, survey_id, checks={"outliers": {"on": True, "method": "mad"}})
    assert result["checks"]["outliers"]["log_scale_questions"] == ["rose_area_jerib"]
    result = _change(
        client, survey_id, checks={"outliers": {"on": True, "questions": ["years_active"]}}
    )
    assert result["checks"]["outliers"]["log_scale_questions"] == []


def test_settings_sent_are_what_the_privacy_notice_says(client):  # noqa: F811
    """
    What reaches the assistant goes to its AI provider, and the privacy notice
    (site/privacy/, sub-processors) and the assistant page (site/assistant/)
    say what that is: a survey's identifiers, don't-know codes, collection
    period, targets, interview length and checks with their limits. A section added
    here is one to add there too.
    """
    settings = call(client, _token(), "get_survey_settings", survey_id=_survey())
    assert set(settings) == {
        "survey_id",
        "name",
        "you_can_change_them",
        "identifiers",
        "dont_know",
        "collection_period",
        "targets",
        "interview_length",
        "checks",
        "also_on",
        "settings_page",
    }


class TestTargets:
    def test_a_total(self, client):  # noqa: F811
        survey_id = _survey()
        result = _change(client, survey_id, targets={"kind": "total", "total": 400})
        assert result["targets"] == {"kind": "total", "total": 400}
        progress = call(client, _token(), "get_progress", survey_id=survey_id)
        assert progress["overall"]["target"] == 400

    def test_by_answer_replaces_a_total(self, client):  # noqa: F811
        survey_id = _survey()
        _change(client, survey_id, targets={"kind": "total", "total": 400})
        answers = [{"answer": "processor", "target": 5}]
        targets = {"kind": "by_answer", "question": "sampling_category", "answers": answers}
        result = _change(client, survey_id, targets=targets)
        assert result["targets"] == {**targets, "total": 5}
        # As useCollectionTargets.ts stores it.
        frame = _config(survey_id)["sampling_frame"]
        assert frame["mode"] == "by_variable" and frame["total_target"] is None
        assert frame["variable"] == "sampling_category"
        assert frame["sampling_cols"] == ["sampling_category"]
        assert frame["targets_by_value"] == {"processor": 5}
        assert _change(client, survey_id, targets={"kind": "none"})["targets"] == {"kind": "none"}

    def test_by_combination_is_stored_as_an_uploaded_file(self, client):  # noqa: F811
        survey_id = _survey()
        groups = [
            {"answers": {"sampling_category": "processor", "years_active": "3"}, "target": 7},
            {"answers": {"sampling_category": "processor", "years_active": "4"}, "target": 2},
        ]
        result = _change(
            client, survey_id, targets={"kind": "by_combination", "combinations": groups}
        )
        assert result["targets"] == {"kind": "by_combination", "total": 9, "combinations": groups}
        frame = _config(survey_id)["sampling_frame"]
        assert frame["mode"] == "uploaded"
        assert frame["sampling_cols"] == ["sampling_category", "years_active"]
        progress = call(client, _token(), "get_progress", survey_id=survey_id)
        assert progress["overall"]["target"] == 9
        assert len(progress["by_combination"]["groups"]) == 2

    @pytest.mark.parametrize(
        ("targets", "says"),
        [
            ({"kind": "total"}, "how many interviews"),
            ({"kind": "by_answer", "question": "sampling_category"}, "each answer's target"),
            (_by_answer("sampling_category", "Processor"), "no answer option named Processor"),
            (_by_answer("nope", "a"), "no question named 'nope'"),
            (_by_answer("activities", "grow"), "takes several answers"),
            (_by_answer("years_active", "3"), "by_combination instead"),
            (_by_answer("sampling_category", "processor", "processor"), "twice"),
            (
                _by_group({"sampling_category": "processor"}, {"years_active": "3"}),
                "same questions",
            ),
            (_by_group({"buyer_share_pct": "3"}), "in a repeat"),
            (_by_group({"years_active": "3"}, {"years_active": "3"}), "twice"),
        ],
    )
    def test_what_cannot_be_counted_is_refused(self, client, targets, says):  # noqa: F811
        survey_id = _survey()
        before = _config(survey_id)
        assert says in _change(client, survey_id, targets=targets)["error"]
        assert _config(survey_id) == before

    def test_only_the_owner_sets_them(self, client):  # noqa: F811
        said = _change(client, _survey("editor"), targets={"kind": "total", "total": 5})
        assert "Only the survey's owner" in said["error"]


@pytest.mark.parametrize(
    ("checks", "says"),
    [
        ({"out_of_period": True}, "Set the collection period"),
        ({"outliers": {"on": True, "questions": ["activities"]}}, "number questions only"),
        (
            {
                "outliers": {
                    "on": True,
                    "questions": ["years_active"],
                    "log_scale_questions": ["rose_area_jerib"],
                }
            },
            "A log scale is for",
        ),
        ({"outliers": {"on": True}}, "Say which number questions"),
        ({"office_hours": {"on": True, "start": "8am"}}, "HH:MM"),
        ({"dont_know_rate": {"on": True, "threshold": 150}}, "at most 100"),
        ({"weekend": {"on": True, "days": [7]}}, "0 (Monday) to 6 (Sunday)"),
    ],
)
def test_checks_that_cannot_run_are_refused(client, checks, says):  # noqa: F811
    survey_id = _survey()
    assert says in _change(client, survey_id, checks=checks)["error"]


def test_tools_that_change_what_is_there_are_destructive(client):  # noqa: F811
    tools = {t["name"]: t for t in rpc(client, _token(), "tools/list")["result"]["tools"]}
    destructive = {name for name, t in tools.items() if t["annotations"].get("destructiveHint")}
    assert destructive == {
        "update_survey_settings",
        "turn_on_suggested_checks",
        "update_check",
        "set_check_active",
        "delete_check",
        "review_submission",
    }
    read_only = {name for name, t in tools.items() if t["annotations"].get("readOnlyHint")}
    # Every other tool only reads, or only adds.
    assert set(tools) - destructive - read_only == {
        "add_survey",
        "add_sample_survey",
        "make_test_copy",
        "create_checks",
    }
