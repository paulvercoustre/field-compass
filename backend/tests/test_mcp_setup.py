"""
Setting up from an assistant: what is still to do, the user's Kobo projects,
adding one as a survey, and turning its suggested checks on.
"""

from unittest.mock import patch
from uuid import UUID

import pytest

from database.models import AppEvent, SurveyConfig
from services import app_events
from services.auth import encrypt_api_key
from services.survey_config import built_in_checks, is_new_survey
from tests.test_api_endpoints import TEST_USER_ID, TestingSessionLocal, _ensure_test_user
from tests.test_mcp_server import (  # noqa: F401 -- fixture
    PROCESSOR,
    _survey,
    _token,
    call,
    client,
    rpc,
)
from tests.test_suggested_checks import _config as _suggesting_config
from tests.test_suggested_checks import _interviews, _store

ASSET = "aSetupProject01"


def _choice(list_name, name, label):
    return {"list_name": list_name, "name": name, "label": [label]}


ASSET_PAYLOAD = {
    "uid": ASSET,
    "name": "Household survey",
    "content": {
        "translations": [None],
        "survey": [
            {"type": "start", "name": "start", "$kuid": "k1"},
            {"type": "end", "name": "end", "$kuid": "k2"},
            {"type": "today", "name": "today", "$kuid": "k3"},
            {
                "type": "select_one",
                "name": "enumerator_id",
                "label": ["Enumerator"],
                "select_from_list_name": "enums",
                "$kuid": "k4",
            },
            # Two consent questions: no basis for choosing, so neither is.
            {
                "type": "select_one",
                "name": "consent",
                "label": ["Consent"],
                "select_from_list_name": "yn",
                "$kuid": "k5",
            },
            {
                "type": "select_one",
                "name": "informed_consent",
                "label": ["Informed consent"],
                "select_from_list_name": "yn",
                "$kuid": "k6",
            },
            {"type": "integer", "name": "hh_size", "label": ["Household size"], "$kuid": "k7"},
            {
                "type": "select_multiple",
                "name": "crops",
                "label": ["Crops"],
                "select_from_list_name": "crop_list",
                "$kuid": "k8",
            },
        ],
        "choices": [
            _choice("enums", "E01", "Amina"),
            _choice("yn", "yes", "Yes"),
            _choice("yn", "no", "No"),
            _choice("crop_list", "maize", "Maize"),
            _choice("crop_list", "dont_know", "Don't know"),
        ],
    },
}

PROJECTS = [
    {
        "uid": ASSET,
        "name": "Household survey",
        "asset_type": "survey",
        "deployment_status": "deployed",
        "date_modified": "2026-12-01T10:00:00Z",
        "deployment__submission_count": 12,
    },
    {
        "uid": "aDraftProject01",
        "name": "Endline",
        "asset_type": "survey",
        "deployment_status": "draft",
        "date_modified": "2026-12-10T10:00:00Z",
    },
]


def _connect_kobo():
    with TestingSessionLocal() as db:
        user = _ensure_test_user(db)
        user.kobo_api_token_encrypted = encrypt_api_key("kobo-key")
        db.commit()


def _kobo(payload=ASSET_PAYLOAD):
    return patch("services.kobo_projects.KoboFetcher.get_asset_info", return_value=payload)


def _error(result):
    assert "error" in result, result
    return result["error"]


class TestGetSetup:
    def test_kobo_first_and_never_in_the_chat(self, client):  # noqa: F811
        setup = call(client, _token(), "get_setup")
        assert setup["kobo"] == {"connected": False, "server": None}
        assert setup["next_step"]["step"] == "Connect Kobo"
        assert setup["next_step"]["link"].endswith("/account/kobo")
        assert "not in this chat" in setup["next_step"]["how"]

    def test_then_a_survey(self, client):  # noqa: F811
        _connect_kobo()
        setup = call(client, _token(), "get_setup")
        assert setup["kobo"] == {"connected": True, "server": "kf.kobotoolbox.org"}
        assert setup["surveys"] == []
        assert setup["next_step"]["step"] == "Add a survey"

    def test_then_each_survey_says_its_own_next_step(self, client):  # noqa: F811
        _connect_kobo()
        token = _token()
        waiting = _survey()
        with TestingSessionLocal() as db:
            db.get(SurveyConfig, UUID(waiting)).survey_name = "Waiting"
            db.commit()
        with_data = _survey(submissions=[{"enumerator_id": "E01"}])
        shared = _survey("viewer", submissions=[{"enumerator_id": "E01"}])
        surveys = {s["survey_id"]: s for s in call(client, token, "get_setup")["surveys"]}

        assert surveys[waiting]["to_do"]["step"] == "Wait for submissions"
        assert surveys[with_data]["submissions"] == 1
        assert surveys[with_data]["to_do"]["step"] == "Turn checks on"
        assert surveys[with_data]["to_do"]["link"].endswith(
            f"/surveys/{with_data}/settings/quality"
        )
        # Viewers can't do the steps, as in the app.
        assert surveys[shared]["to_do"] is None

        saved = call(
            client,
            token,
            "create_checks",
            survey_id=with_data,
            checks=[{"name": "Processor that does not distil", "formula": PROCESSOR}],
        )
        assert saved["saved"], saved
        step = {s["survey_id"]: s for s in call(client, token, "get_setup")["surveys"]}[with_data]
        assert step["checks_on"] is True
        assert step["to_do"]["step"] == "Review a submission"
        assert step["to_do"]["link"].endswith("/submissions?review=needs_review")


class TestKoboProjects:
    def test_listed_with_the_survey_that_reads_each(self, client):  # noqa: F811
        _connect_kobo()
        token = _token()
        with patch("services.kobo_projects.KoboFetcher.list_survey_assets", return_value=PROJECTS):
            listed = call(client, token, "list_kobo_projects")
            assert [p["project_id"] for p in listed["projects"]] == [ASSET, "aDraftProject01"]
            assert listed["projects"][0]["submissions"] == 12
            assert listed["projects"][0]["already_a_survey"] is None
            with _kobo():
                call(client, token, "add_survey", kobo_project=ASSET)
            listed = call(client, token, "list_kobo_projects")
        assert listed["projects"][0]["already_a_survey"] == "Household survey"

    def test_sends_only_what_the_privacy_notice_says(self, client):  # noqa: F811
        """
        What reaches the assistant goes to its AI provider, and the privacy notice
        (site/privacy/, sub-processors) says exactly what that is: the Kobo server,
        and each project's name and ID, status, submission count and when it was
        last changed. A field added here is one to add there too.
        """
        _connect_kobo()
        token = _token()
        assets = [{**PROJECTS[0], "owner__username": "field_team", "settings": {"country": "AF"}}]
        with patch("services.kobo_projects.KoboFetcher.list_survey_assets", return_value=assets):
            listed = call(client, token, "list_kobo_projects")
        assert set(listed) == {"projects", "more_projects"}
        assert set(listed["projects"][0]) == {
            "project_id",
            "name",
            "status",
            "submissions",
            "last_changed",
            # The name of a survey of yours that reads it, not Kobo's.
            "already_a_survey",
        }
        assert "field_team" not in str(listed) and "AF" not in str(listed)
        assert set(call(client, token, "get_setup")["kobo"]) == {"connected", "server"}

    def test_not_before_kobo_is_connected(self, client):  # noqa: F811
        assert "/account/kobo" in _error(call(client, _token(), "list_kobo_projects"))


class TestAddSurvey:
    def test_with_what_the_new_survey_page_fills_in(self, client):  # noqa: F811
        _connect_kobo()
        token = _token()
        with _kobo():
            added = call(client, token, "add_survey", kobo_project=ASSET)
        assert added["name"] == "Household survey"
        assert added["recognised"] == {
            "enumerator": "enumerator_id",
            "date_interview": "today",
            "start_time": "start",
            "end_time": "end",
            "consent": None,
        }
        assert added["dont_know_options"] == ["dont_know"]
        assert "the consent question" in added["not_recognised"]
        assert added["links"]["settings"].endswith(f"/surveys/{added['survey_id']}/settings")

        with TestingSessionLocal() as db:
            survey = db.get(SurveyConfig, UUID(added["survey_id"]))
            assert survey.user_id == TEST_USER_ID
            assert survey.kobo_asset_id == ASSET
            config = survey.config_data
            assert config["core_identifiers"]["consent"] == ""
            assert config["special_values"] == {"dk_value": [-99], "dk_string_value": ["dont_know"]}
            assert config["kobo_tool"]["label_column_survey"] == "label"
            assert [row["name"] for row in config["kobo_tool"]["survey"]][:4] == [
                "start",
                "end",
                "today",
                "enumerator_id",
            ]
            # It turns its suggested checks on by itself, and is counted, as any new survey is.
            assert is_new_survey(config)
            assert (
                db.query(AppEvent).filter(AppEvent.kind == app_events.SURVEY_CREATED).count() == 1
            )

        # The assistant can go on to write its checks.
        assert added["survey_id"] in [
            s["survey_id"] for s in call(client, token, "list_surveys")["surveys"]
        ]
        form = call(client, token, "get_form", survey_id=added["survey_id"])
        assert "hh_size" in str(form)

    def test_from_a_link_and_with_a_name(self, client):  # noqa: F811
        _connect_kobo()
        with _kobo():
            added = call(
                client,
                _token(),
                "add_survey",
                kobo_project=f"https://kf.kobotoolbox.org/#/forms/{ASSET}/summary",
                name="  Baseline  ",
            )
        assert added["name"] == "Baseline"

    def test_once_per_project(self, client):  # noqa: F811
        _connect_kobo()
        token = _token()
        with _kobo():
            first = call(client, token, "add_survey", kobo_project=ASSET)
            again = _error(call(client, token, "add_survey", kobo_project=ASSET))
        assert first["survey_id"] in again

    def test_a_colleagues_survey_of_the_project_is_said_not_refused(self, client):  # noqa: F811
        _connect_kobo()
        shared = _survey("editor")
        with TestingSessionLocal() as db:
            db.get(SurveyConfig, UUID(shared)).kobo_asset_id = ASSET
            db.commit()
        with _kobo():
            added = call(client, _token(), "add_survey", kobo_project=ASSET)
        assert added["also_read_by"] == ["Market actors"]

    def test_names_stay_unique(self, client):  # noqa: F811
        _connect_kobo()
        token = _token()
        other = {**ASSET_PAYLOAD, "uid": "aOtherProject1"}
        with _kobo():
            call(client, token, "add_survey", kobo_project=ASSET)
        with _kobo(other):
            refused = _error(call(client, token, "add_survey", kobo_project="aOtherProject1"))
        assert "another name" in refused

    @pytest.mark.parametrize(
        ("connected", "project", "says"),
        [
            (False, ASSET, "/account/kobo"),
            (True, "not a project", "isn't a Kobo project"),
        ],
    )
    def test_refused_without_kobo_or_a_project(self, client, connected, project, says):  # noqa: F811
        if connected:
            _connect_kobo()
        assert says in _error(call(client, _token(), "add_survey", kobo_project=project))

    def test_a_form_without_questions(self, client):  # noqa: F811
        _connect_kobo()
        empty = {**ASSET_PAYLOAD, "content": {"survey": [], "choices": []}}
        with _kobo(empty):
            said = _error(call(client, _token(), "add_survey", kobo_project=ASSET))
        assert "no form questions" in said


class TestTurnOnSuggestedChecks:
    def _survey_with_data(self, level="owner"):
        survey_id = _survey(level)
        with TestingSessionLocal() as db:
            survey = db.get(SurveyConfig, UUID(survey_id))
            survey.config_data = _suggesting_config(new=False)
            db.commit()
            _store(db, survey, _interviews())
        return survey_id

    def test_turns_on_what_the_data_supports(self, client):  # noqa: F811
        survey_id = self._survey_with_data()
        result = call(client, _token(), "turn_on_suggested_checks", survey_id=survey_id)
        assert result["turned_on"], result
        assert all("of 72 submissions" in item["flags"] for item in result["turned_on"])
        with TestingSessionLocal() as db:
            config = db.get(SurveyConfig, UUID(survey_id)).config_data
            on = {key for key, is_on in built_in_checks(config) if is_on}
        assert "duration_too_short" in on and "interview_on_weekend" in on

        again = call(client, _token(), "turn_on_suggested_checks", survey_id=survey_id)
        assert again["turned_on"] == []

    def test_viewers_cannot(self, client):  # noqa: F811
        survey_id = self._survey_with_data("viewer")
        said = _error(call(client, _token(), "turn_on_suggested_checks", survey_id=survey_id))
        assert "editor access" in said


def test_tools_are_listed_with_setup_first(client):  # noqa: F811
    names = [t["name"] for t in rpc(client, _token(), "tools/list")["result"]["tools"]]
    assert names[:5] == [
        "get_setup",
        "list_kobo_projects",
        "add_survey",
        "add_sample_survey",
        "turn_on_suggested_checks",
    ]
