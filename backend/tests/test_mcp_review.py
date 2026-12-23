"""
The daily review from an assistant: the flagged submissions, each enumerator's
results and a decision, with the app's own answers and access rules.
"""

import json
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest
import requests

import routers.submissions as submissions_router
from database.models import SubmissionCurrent, SurveyConfig, User, ValidationRule
from services import rechecks, sample_survey
from tests.market_actors_form import BASE
from tests.test_api_endpoints import TEST_USER_ID, TestingSessionLocal, _ensure_test_user
from tests.test_mcp_server import (  # noqa: F401 -- fixture
    PROCESSOR,
    _survey,
    _token,
    call,
    client,
    rpc,
)

TOOLS = ("list_flagged_submissions", "get_enumerator_results", "review_submission")
SHORT = {
    "check": "duration_too_short",
    "field": "end",
    "value": 7.5,
    "message": "Interview too short (7.50 min < 20 min)",
}


class FakeKobo:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def update_validation_status(self, asset_uid, submission_id, validation_status):
        if self.error:
            raise self.error
        self.calls.append((asset_uid, submission_id, validation_status))
        return {}


@pytest.fixture
def kobo(monkeypatch):
    fetcher = FakeKobo()
    monkeypatch.setattr(submissions_router, "_kobo_fetcher_for", lambda survey, user: fetcher)
    return fetcher


def _flag(survey_id, submission_id, *issues, status=None):
    with TestingSessionLocal() as db:
        sub = db.get(SubmissionCurrent, (UUID(survey_id), submission_id))
        sub.data_quality_issues = list(issues)
        sub.kobo_validation_status = status
        db.commit()


def _stored(survey_id, submission_id):
    with TestingSessionLocal() as db:
        sub = db.get(SubmissionCurrent, (UUID(survey_id), submission_id))
        return sub.kobo_validation_status, sub.qa_status


def _recheck(survey_id):
    with TestingSessionLocal() as db:
        later = datetime.utcnow() + timedelta(minutes=1)
        assert rechecks.recheck(db, UUID(survey_id), now=later) == "rechecked"


def _list(client, survey_id, **arguments):  # noqa: F811
    return call(client, _token(), "list_flagged_submissions", survey_id=survey_id, **arguments)


def _review(client, survey_id, submission_id, decision):  # noqa: F811
    return call(
        client,
        _token(),
        "review_submission",
        survey_id=survey_id,
        submission_id=submission_id,
        decision=decision,
    )


@pytest.fixture
def team(client):  # noqa: F811
    """1 and 3 are enum_1's, 2 and 4 enum_2's; 1 and 2 need review, 3 is on hold, 4 is clean."""
    survey_id = _survey(
        submissions=[{**BASE, "enumerator_id": e} for e in ("enum_1", "enum_2", "enum_1", "enum_2")]
    )
    weekend = {
        "check": "interview_on_weekend",
        "field": "today",
        "value": "2026-12-05",
        "message": "Interview conducted on weekend: Saturday",
    }
    _flag(survey_id, 1, SHORT)
    _flag(survey_id, 2, SHORT, weekend)
    _flag(survey_id, 3, SHORT, status="On Hold")
    return survey_id


def test_the_tools_say_what_they_do_and_type_every_parameter(client):  # noqa: F811
    listed = {t["name"]: t for t in rpc(client, _token(), "tools/list")["result"]["tools"]}
    for name in TOOLS:
        for parameter, schema in listed[name]["inputSchema"]["properties"].items():
            options = schema.get("anyOf", [schema])
            assert all("type" in option for option in options), f"{name}.{parameter}"
            assert schema["description"], f"{name}.{parameter}"
    for name in TOOLS[:2]:
        assert listed[name]["annotations"]["readOnlyHint"] is True
    hints = listed["review_submission"]["annotations"]
    assert (hints["readOnlyHint"], hints["destructiveHint"], hints["openWorldHint"]) == (
        False,
        True,
        True,
    )


class TestFlagged:
    def test_most_findings_first_with_who_when_and_a_link(self, client, team):  # noqa: F811
        result = _list(client, team)
        assert (result["total"], result["needs_review"], result["on_hold"]) == (2, 2, 1)
        assert [s["submission_id"] for s in result["submissions"]] == [2, 1]
        assert result["flagged_by"] == {"duration_too_short": 2, "interview_on_weekend": 1}
        last = result["submissions"][1]
        assert last["enumerator"] == "enum_1"
        assert last["sent_at"].startswith("2026-12-01T01:00")
        assert last["link"].endswith(f"/surveys/{team}/submissions/1")
        assert last["findings"] == [
            {
                "check": "duration_too_short",
                "question": "end",
                "value": 7.5,
                "message": "Interview too short (7.50 min < 20 min)",
            }
        ]

    def test_narrowed(self, client, team):  # noqa: F811
        def ids(**arguments):
            return [s["submission_id"] for s in _list(client, team, **arguments)["submissions"]]

        assert ids(status="on_hold") == [3]
        assert ids(check="interview_on_weekend") == [2]
        assert ids(enumerator="enum_1") == [1]
        assert ids(start_date="2026-12-02") == []
        assert ids(start_date="2026-12-01", end_date="2026-12-01") == [2, 1]
        assert "error" in _list(client, team, start_date="yesterday")

    def test_read_on_from_an_earlier_answer(self, client, team):  # noqa: F811
        first = _list(client, team, limit=1)
        assert (first["total"], first["next_offset"]) == (2, 1)
        rest = _list(client, team, limit=1, offset=1)
        assert [s["submission_id"] for s in rest["submissions"]] == [1]
        assert "next_offset" not in rest

    def test_a_custom_check_as_the_checks_wrote_it(self, client):  # noqa: F811
        survey_id = _survey(submissions=[{**BASE, "activities": "trade"}, BASE])
        saved = call(
            client,
            _token(),
            "create_checks",
            survey_id=survey_id,
            checks=[
                {
                    "name": "No distilling",
                    "formula": PROCESSOR,
                    "message": "Does ${activities} only",
                },
                {
                    "name": "Call back",
                    "formula": f"{PROCESSOR} and ${{backcheck_phone}} != ''",
                    "message": "Call ${backcheck_phone}",
                },
            ],
        )
        assert len(saved["saved"]) == 2, saved
        _recheck(survey_id)

        result = _list(client, survey_id, check="Call back")
        assert result["flagged_by"] == {"No distilling": 1, "Call back": 1}
        [submission] = result["submissions"]
        found = {f["check"]: f for f in submission["findings"]}
        assert found["No distilling"]["values"]["activities"] == "trade"
        assert found["No distilling"]["message"].startswith("Does ")
        assert "${" not in found["No distilling"]["message"]
        # A message that quotes a text answer comes as it was written.
        assert found["Call back"]["message"] == "Call ${backcheck_phone}"
        assert found["Call back"]["values"]["backcheck_phone"] == "(text, 10 characters)"
        assert BASE["backcheck_phone"] not in json.dumps(result)

    def test_never_a_text_answer(self, client):  # noqa: F811
        survey_id = _survey(submissions=[BASE])
        phone, words = BASE["backcheck_phone"], BASE["value_addition"]
        with TestingSessionLocal() as db:
            db.add(
                ValidationRule(
                    survey_id=UUID(survey_id),
                    rule_name="Old rule",
                    rule_data={"check_id": "old", "issue": "Look at the phone"},
                    is_active=True,
                )
            )
            db.commit()
        _flag(
            survey_id,
            1,
            {
                "check": "qual_vague",
                "field": "group/value_addition",
                "value": words,
                "message": f"'{words}' is vague",
                "metadata": {"source": "llm_qualitative_v1", "llm_reasoning": words},
            },
            {
                "check": "outlier_backcheck_phone",
                "field": "backcheck_phone",
                "value": phone,
                "message": f"Value {phone} is an outlier",
            },
            {
                "check": "sampling_frame_mismatch",
                "field": "sampling_category, value_addition",
                "value": f"value_addition={words}",
                "message": f"not in sampling frame: {words}",
            },
            {
                "check": "strata_value_not_in_form",
                "field": "value_addition",
                "value": words,
                "message": f"'{words}' is not one of the answers",
            },
            # A formula check deleted since, and an older rule.
            {
                "check": "rule_gone",
                "field": "backcheck_phone",
                "value": phone,
                "message": f"Call {phone}",
                "metadata": {"rule_id": str(uuid4()), "values": {"backcheck_phone": phone}},
            },
            {"check": "old_gone", "field": "backcheck_phone", "value": phone, "message": phone},
            {"check": "old", "field": "backcheck_phone", "value": phone, "message": phone},
            {
                "check": "outlier_revenue_2026",
                "field": "revenue_2026",
                "value": "4000000",
                "message": "Value 4000000 is an outlier",
            },
        )
        result = _list(client, survey_id)
        said = json.dumps(result)
        assert phone not in said and words not in said
        [submission] = result["submissions"]
        found = {f["check"]: f for f in submission["findings"]}
        assert len(found) == 8
        assert found["qual_vague"]["value"] == f"(text, {len(words)} characters)"
        assert found["Old rule"]["message"] == "Look at the phone"
        # A number question's answer can be read, and so can its message.
        assert found["outlier_revenue_2026"]["value"] == "4000000"
        assert found["outlier_revenue_2026"]["message"] == "Value 4000000 is an outlier"

    def test_a_question_no_longer_in_the_form(self, client):  # noqa: F811
        """Its answer can't be told from a text one, even when it is a number."""
        survey_id = _survey(submissions=[BASE])
        number = 712345678
        rule = {"rule_id": str(uuid4()), "values": {"old_phone": number}}
        issue = {"field": "old_phone", "value": number, "message": f"Call {number}"}
        _flag(
            survey_id,
            1,
            {"check": "rule_gone", **issue, "metadata": rule},
            {"check": "outlier_old_phone", **issue},
            {**SHORT, "field": "old_end"},
        )
        result = _list(client, survey_id)
        assert str(number) not in json.dumps(result)
        [submission] = result["submissions"]
        # Minutes the engine measured are not an answer.
        assert submission["findings"][2]["value"] == 7.5

    def test_without_an_enumerator_question(self, client, team):  # noqa: F811
        with TestingSessionLocal() as db:
            survey = db.get(SurveyConfig, UUID(team))
            survey.config_data = {**survey.config_data, "core_identifiers": {}}
            db.commit()
        assert _list(client, team)["submissions"][0]["enumerator"] is None
        assert "enumerator" in _list(client, team, enumerator="enum_1")["error"]
        said = call(client, _token(), "get_enumerator_results", survey_id=team)
        assert "enumerator" in said["error"]


class TestEnumerators:
    def test_the_field_team_pages_figures(self, client, team):  # noqa: F811
        results = call(client, _token(), "get_enumerator_results", survey_id=team)
        page = client.get("/api/performance", params={"survey_id": team}).json()
        assert [e["id"] for e in results["enumerators"]] == ["enum_1", "enum_2"]
        for said, shown in zip(
            [results["team"], *results["enumerators"]],
            [page["team"], *page["enumerators"]],
            strict=True,
        ):
            assert said["flagged_by"] == shown["checks"]
            shared = set(said) & set(shown)
            assert {"submissions", "flagged", "needs_review", "duration_minutes", "dk_rate"} <= (
                shared
            )
            assert {k: said[k] for k in shared} == {k: shown[k] for k in shared}
        first = results["enumerators"][0]
        assert (first["submissions"], first["needs_review"], first["on_hold"]) == (2, 1, 1)
        assert results["no_enumerator_recorded"] is None

    def test_between_two_days(self, client, team):  # noqa: F811
        results = call(
            client, _token(), "get_enumerator_results", survey_id=team, start_date="2026-12-02"
        )
        assert results["enumerators"] == [] and results["team"]["submissions"] == 0


class TestDeciding:
    def test_each_decision_goes_to_kobo_and_is_kept(self, client, team, kobo):  # noqa: F811
        for decision, status, qa_status in (
            ("approved", "Approved", "APPROVED"),
            ("not_approved", "Not Approved", "REJECTED"),
            ("on_hold", "On Hold", "REJECTED"),  # On hold keeps the status there was
            ("undecided", None, "FLAGGED"),
        ):
            was = _stored(team, 1)[0]
            result = _review(client, team, 1, decision)
            assert result["decision"] == (status or "Undecided")
            assert result["was"] == (was or "Undecided")
            assert result["sent_to_kobo"] is True
            assert kobo.calls[-1] == ("aMarket", 1, status)
            assert _stored(team, 1) == (status, qa_status)

    def test_a_decided_submission_leaves_the_list(self, client, team, kobo):  # noqa: F811
        _review(client, team, 2, "approved")
        assert [s["submission_id"] for s in _list(client, team)["submissions"]] == [1]

    def test_nothing_is_kept_when_kobo_refuses(self, client, team, kobo):  # noqa: F811
        kobo.error = requests.ConnectionError("down")
        assert "Kobo" in _review(client, team, 1, "approved")["error"]
        assert _stored(team, 1)[0] is None

    def test_needs_the_users_own_kobo_key(self, client, team):  # noqa: F811
        assert "Kobo API key" in _review(client, team, 1, "approved")["error"]
        assert _stored(team, 1)[0] is None

    def test_only_a_known_decision_on_a_submission_of_the_survey(
        self,
        client,  # noqa: F811
        team,
        kobo,
    ):
        assert "error" in _review(client, team, 1, "flagged")
        assert "not found" in _review(client, team, 99, "approved")["error"]
        assert kobo.calls == []

    def test_a_samples_decisions_stay_here(self, client):  # noqa: F811
        with TestingSessionLocal() as db:
            survey, _ = sample_survey.add(db, _ensure_test_user(db))
            survey_id = str(survey.survey_id)
        _recheck(survey_id)
        flagged = _list(client, survey_id)
        assert flagged["total"] > 0
        submission = flagged["submissions"][0]["submission_id"]
        result = _review(client, survey_id, submission, "not_approved")
        assert result["sent_to_kobo"] is False
        assert _stored(survey_id, submission) == ("Not Approved", "REJECTED")


class TestAccess:
    def _everything(self, client, survey_id):  # noqa: F811
        return [
            _list(client, survey_id),
            call(client, _token(), "get_enumerator_results", survey_id=survey_id),
            _review(client, survey_id, 1, "approved"),
        ]

    @pytest.mark.parametrize("staff", [False, True])
    def test_never_another_accounts_submissions(self, client, kobo, staff):  # noqa: F811
        """Nor for staff: admin rights open surveys in the app, not to an assistant."""
        mine, theirs = _survey(submissions=[BASE]), _survey("none", submissions=[BASE])
        _flag(theirs, 1, SHORT)
        with TestingSessionLocal() as db:
            db.get(User, TEST_USER_ID).is_admin = staff
            db.commit()
        for answer in self._everything(client, theirs):
            assert answer == {"error": answer.get("error")} and "access" in answer["error"]
        assert kobo.calls == []
        assert _stored(theirs, 1)[0] is None
        # The same number in a survey of one's own is another submission.
        assert _review(client, mine, 1, "approved")["decision"] == "Approved"
        assert _stored(theirs, 1)[0] is None

    def test_viewers_read_and_editors_decide(self, client, kobo):  # noqa: F811
        for level in ("viewer", "editor"):
            survey_id = _survey(level, submissions=[BASE])
            _flag(survey_id, 1, SHORT)
            listed, results, decided = self._everything(client, survey_id)
            assert listed["total"] == 1 and results["team"]["submissions"] == 1
            if level == "viewer":
                assert "editor access" in decided["error"]
                assert kobo.calls == [] and _stored(survey_id, 1)[0] is None
            else:
                assert _stored(survey_id, 1)[0] == "Approved"

    def test_nothing_when_the_owner_turned_assistants_off(self, client, team, kobo):  # noqa: F811
        client.put(f"/api/surveys/{team}/mcp-access", json={"enabled": False})
        for answer in self._everything(client, team):
            assert "turned off" in answer["error"]
        assert kobo.calls == []

    def test_a_token_is_needed(self, client):  # noqa: F811
        for name in TOOLS:
            rpc(client, None, "tools/call", {"name": name, "arguments": {}}, expect=401)
