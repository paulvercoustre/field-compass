"""Test copies of a survey: made-up fieldwork, kept apart from the real thing."""

import uuid
from collections import Counter
from copy import deepcopy
from datetime import date
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from database.models import (
    AIUsage,
    PretestRun,
    SubmissionCurrent,
    SurveyConfig,
    ValidationRule,
)
from forms.schema import load_form_schema
from linter.form_source import schema_from_payload
from pretest import writer
from pretest.fieldwork import DAYS, INTERVIEWS, Fieldwork
from pretest.interview import Interviewer
from pretest.played import Person
from pretest.respondents import Played
from services import new_surveys, sample_survey, suggested_checks, test_copies
from services.ai_client import CallUsage
from services.ai_errors import RATE_LIMITED, AIError
from services.ai_service import ai_service
from tests.lint_forms import _choice, _q, form
from tests.test_api_endpoints import TestingSessionLocal, _ensure_test_user
from tests.test_mcp_server import client  # noqa: F401 -- fixture

TODAY = date(2026, 12, 21)
SAMPLE = new_surveys.default_config(sample_survey.form())
YES_NO = [_choice("yn", "yes"), _choice("yn", "no")]


def fieldwork(config=None, people=(), words=None, **options):
    config = config or SAMPLE
    schema = schema_from_payload(config["kobo_tool"])
    return Fieldwork(schema, config, TODAY, people=people, words=words, **options)


def of_form(source, **options):
    return Fieldwork(load_form_schema(source), {}, TODAY, **options)


def answers(made, name):
    return [each.data[name] for each in made if name in each.data]


# --------------------------------------------------------------------------
# The interviews
# --------------------------------------------------------------------------


class TestFieldwork:
    def test_it_looks_like_a_data_collection(self):
        made = fieldwork().run()
        assert len(made) == INTERVIEWS
        days = {each.visit.start.date() for each in made}
        assert len(days) == DAYS and max(days) < TODAY
        assert all(day.weekday() < 5 for day in days)
        assert len(set(answers(made, "enumerator_id"))) == 6
        # Most people agree to take part, or there would be nothing to see.
        assert Counter(answers(made, "consent"))["yes"] >= 85
        # The times an enumerator's phone gives never overlap.
        for number in range(6):
            theirs = [m.visit for m in made if m.visit.enumerator == number]
            theirs.sort(key=lambda visit: visit.start)
            assert all(a.end <= b.start for a, b in pairwise(theirs))

    def test_the_form_takes_every_interview(self):
        work = fieldwork()
        interviewer = Interviewer(work.form, TODAY)
        for each in work.run():
            given = {key.rsplit("/", 1)[-1]: value for key, value in each.data.items()}
            walk = interviewer.run(Played(given))
            assert not walk.refused and not walk.blank

    def test_the_same_every_time(self):
        assert [m.data for m in fieldwork().run()] == [m.data for m in fieldwork().run()]

    def test_one_enumerator_rushes(self):
        minutes = {}
        for each in fieldwork().run():
            minutes.setdefault(each.visit.enumerator, []).append(each.visit.minutes)
        assert [who for who, times in minutes.items() if min(times) < 8] == [2]

    def test_interviews_keep_to_the_surveys_own_length(self):
        limits = {"min_survey_duration_minutes": 45, "max_survey_duration_minutes": 90}
        made = fieldwork({**SAMPLE, "global_parameters": limits}).run()
        normal = [m.visit.minutes for m in made if m.visit.enumerator != 2]
        assert min(normal) > 45 and max(normal) < 90
        # However little room they leave.
        limits = {"min_survey_duration_minutes": 45, "max_survey_duration_minutes": 50}
        made = fieldwork({**SAMPLE, "global_parameters": limits}).run()
        assert all(45 < m.visit.minutes < 50 for m in made if m.visit.enumerator != 2)

    def test_the_rushed_ones_are_under_a_low_limit_too(self):
        limits = {"min_survey_duration_minutes": 5}
        made = fieldwork({**SAMPLE, "global_parameters": limits}).run()
        rushed = [m.visit.minutes for m in made if m.visit.minutes < 5]
        assert len(rushed) >= 5
        assert {m.visit.enumerator for m in made if m.visit.minutes < 5} == {2}

    def test_people_the_ai_wrote_come_back_varied(self):
        person = Person(
            "a widow",
            {"consent": "yes", "hh_size": "2", "children_under_5": "1", "income_last_month": "150"},
        )
        words = {"comments": ["The road is cut.", "Nothing to add."]}
        made = fieldwork(people=[person], words=words).run()
        assert set(answers(made, "hh_size")) == {"2"}
        incomes = set(answers(made, "income_last_month"))
        assert len(incomes) > 5
        assert sum(len(value) > 3 and value.endswith("00") for value in incomes) >= 1  # typed zeros
        assert set(answers(made, "comments")) <= set(words["comments"])

    def test_an_answer_the_form_refuses_is_typed_again(self):
        source = form(_q("integer", "size", required="yes", constraint=". > 0 and . < 12"))
        made = of_form(source, people=[Person("a large family", {"size": "14"})]).run()
        assert len(made) == INTERVIEWS
        assert all(0 < int(value) < 12 for value in answers(made, "size"))

    def test_none_is_ticked_alone(self):
        source = form(
            _q("select_multiple shocks", "shocks", required="yes"),
            choices=[_choice("shocks", n) for n in ("flood", "drought", "none", "dont_know")],
        )
        for value in answers(of_form(source).run(), "shocks"):
            assert value in ("none", "dont_know") or not {"none", "dont_know"} & {*value.split()}

    def test_a_form_that_cannot_be_got_through_still_gives_interviews(self):
        source = form(
            _q("select_one yn", "ok"),
            _q("integer", "stuck", required="yes", constraint=". > 5 and . < 5"),
            choices=YES_NO,
        )
        assert len(of_form(source).run()) == INTERVIEWS

    def test_an_endless_form_is_given_up(self):
        assert fieldwork(seconds=-1).run() == []

    def test_places_come_from_the_targets_file(self):
        rows = [{"region": "north", "target": 40}, {"region": "south", "target": 60}]
        frame = {"mode": "uploaded", "sampling_cols": ["region"], "frame_data": rows}
        made = fieldwork({**SAMPLE, "sampling_frame": frame}).run()
        assert set(answers(made, "region")) == {"north", "south"}


# --------------------------------------------------------------------------
# The copy
# --------------------------------------------------------------------------


def _source(config=None, check=True, **columns):
    with TestingSessionLocal() as db:
        survey = SurveyConfig(
            survey_name=f"Household {uuid.uuid4()}",
            user_id=_ensure_test_user(db).user_id,
            config_data=config or suggested_checks.mark_new(SAMPLE),
            **columns,
        )
        db.add(survey)
        db.flush()
        rule = {"syntax": "xlsform", "check_expression": "${hh_head_age} < 30", "issue": "Young"}
        if check:
            db.add(
                ValidationRule(
                    survey_id=survey.survey_id,
                    rule_name="Young head",
                    rule_data=rule,
                    is_active=True,
                )
            )
        db.commit()
        return survey.survey_id


def _copy(client, survey_id, **body):  # noqa: F811
    return client.post(f"/api/surveys/{survey_id}/test-copies", json={"with_ai": False, **body})


def _rows(survey_id):
    with TestingSessionLocal() as db:
        return (
            db.query(SubmissionCurrent)
            .filter(SubmissionCurrent.survey_id == uuid.UUID(str(survey_id)))
            .count()
        )


class TestTheCopy:
    def test_it_is_a_survey_apart(self, client):  # noqa: F811
        source = _source(kobo_asset_id="aReal")
        reply = _copy(client, source)
        assert reply.status_code == 201, reply.text
        made = reply.json()
        assert made["survey_name"].endswith("(test 1)")
        assert (_rows(source), _rows(made["survey_id"])) == (0, INTERVIEWS)
        listed = {row["survey_id"]: row for row in client.get("/api/surveys").json()}
        row = listed[made["survey_id"]]
        assert row["is_sample"] and row["kobo_asset_id"] is None
        assert row["test_copy"] == {"of": str(source), "number": 1}
        assert listed[str(source)]["test_copy"] is None
        with TestingSessionLocal() as db:
            real = db.get(SurveyConfig, source)
            assert real.kobo_asset_id == "aReal" and "sample" not in real.config_data

    def test_a_survey_with_no_check_yet_gets_the_suggested_ones(self, client):  # noqa: F811
        made = _copy(client, _source(check=False)).json()["survey_id"]
        with TestingSessionLocal() as db:
            survey = db.get(SurveyConfig, uuid.UUID(made))
            turned_on = suggested_checks.state_of(survey)["turned_on"]["checks"]
            assert "duration_too_short" in [check["key"] for check in turned_on]

    def test_checks_already_chosen_are_kept_as_they_are(self, client):  # noqa: F811
        chosen = {"flag_dk_percentage": True, "flag_llm_qualitative": True}
        made = _copy(client, _source({**SAMPLE, "quality_checks": chosen})).json()["survey_id"]
        with TestingSessionLocal() as db:
            survey = db.get(SurveyConfig, uuid.UUID(made))
            assert survey.config_data["quality_checks"] == {
                "flag_dk_percentage": True,
                "flag_llm_qualitative": False,  # it would be paid for
            }
            assert suggested_checks.state_of(survey) == {}
            assert [rule.rule_name for rule in survey.validation_rules] == ["Young head"]

    def test_no_colleague_is_named_in_it(self, client):  # noqa: F811
        source = _source()
        made = _copy(client, source).json()["survey_id"]
        with TestingSessionLocal() as db:
            tool = db.get(SurveyConfig, uuid.UUID(made)).config_data["kobo_tool"]
            real = db.get(SurveyConfig, source).config_data["kobo_tool"]
            assert "Joseph" in str(real) and "Joseph" not in str(tool)
            row = db.query(SubmissionCurrent).filter_by(survey_id=uuid.UUID(made)).first()
            assert row.submission_data["enumerator_id"].startswith("enumerator_")

    @pytest.mark.parametrize("column", ["relevant", "choice_filter", "repeat_count"])
    def test_codes_the_forms_logic_reads_are_kept(self, column):
        config = deepcopy(SAMPLE)
        config["kobo_tool"]["survey"][-1][column] = "if(${enumerator_id} = 'e1', 1, 2)"
        tool = test_copies.latest_form(SurveyConfig(config_data=config), None)["kobo_tool"]
        codes = [row["name"] for row in SAMPLE["kobo_tool"]["choices"]]
        assert [row["name"] for row in tool["choices"]] == codes
        assert "Joseph" not in str(tool)

    def test_another_one_replaces_nothing(self, client):  # noqa: F811
        source = _source()
        first, second = (_copy(client, source).json() for _ in range(2))
        assert second["survey_name"].endswith("(test 2)")
        assert _rows(first["survey_id"]) == INTERVIEWS
        # A number isn't used again while a later copy has it.
        client.delete(f"/api/surveys/{first['survey_id']}")
        assert _copy(client, source).json()["survey_name"].endswith("(test 3)")

    def test_what_cannot_be_copied(self, client):  # noqa: F811
        source = _source()
        copy = _copy(client, source).json()["survey_id"]
        assert "test data already" in _copy(client, copy).json()["detail"]
        with patch.object(test_copies, "MAX_COPIES", 1):
            assert "Delete one" in _copy(client, source).json()["detail"]
        empty = _copy(client, _source({"kobo_tool": {}}))
        assert empty.status_code == 400 and "no form" in empty.json()["detail"]

    def test_the_sample_survey_is_still_the_sample(self, client):  # noqa: F811
        _copy(client, _source())
        with TestingSessionLocal() as db:
            survey, _ = sample_survey.add(db, _ensure_test_user(db), today=TODAY)
            assert test_copies.mark_of(survey) is None

    def test_the_form_is_read_from_kobo_first(self):
        source = SurveyConfig(kobo_asset_id="aReal", config_data={"kobo_tool": {"survey": []}})
        config = test_copies.latest_form(source, lambda _: form(_q("integer", "new_question")))
        assert [row["name"] for row in config["kobo_tool"]["survey"]] == ["new_question"]
        assert source.config_data == {"kobo_tool": {"survey": []}}


# --------------------------------------------------------------------------
# With the AI's respondents
# --------------------------------------------------------------------------


class _AI:
    """Writes the same person in every call, and two answers to each open question."""

    def __init__(self, fails=()):
        self.fails, self.calls = fails, []

    def complete_json(self, provider, *, name, record, **kwargs):
        self.calls.append((name, kwargs))
        failed = name in self.fails
        record(CallUsage("gpt-6-luna", "rate_limited" if failed else "ok", 1000, 2000))
        if failed:
            raise AIError(RATE_LIMITED, "slow down")
        if name == "pretest_review":
            return {"clashes": []}
        if name == "pretest_words":
            return {
                "questions": [
                    {"question": "comments", "answers": ["The road is cut.", " "]},
                    {"question": "not_asked", "answers": ["x"]},
                ]
            }
        given = {"consent": "yes", "hh_size": "4", "children_under_5": "6", "comments": "None."}
        pairs = [{"question": key, "answer": value} for key, value in given.items()]
        return {"people": [{"who": "a farmer", "answers": pairs, "repeats": []}]}


@pytest.fixture
def written(client):  # noqa: F811
    def make(ai, survey_id):
        with (
            patch.object(ai_service, "ai", ai),
            patch("routers.pretest.provider_for", return_value=None),
            patch("pretest.writer.operator_provider", return_value=SimpleNamespace()),
        ):
            return _copy(client, survey_id, with_ai=True)

    return make


class TestWithTheAI:
    def test_what_it_wrote_fills_the_copy_as_one_request(self, written, client):  # noqa: F811
        source, ai = _source(), _AI()
        reply = written(ai, source)
        assert reply.status_code == 201, reply.text
        made = reply.json()["survey_id"]
        with TestingSessionLocal() as db:
            usage = db.query(AIUsage).filter(AIUsage.survey_id == source).all()
            assert [row.output_tokens for row in usage] == [2000 * len(ai.calls)]
            run = db.query(PretestRun).filter(PretestRun.survey_id == uuid.UUID(made)).one()
            assert run.people == len(writer.KINDS)
            assert run.respondents[0]["answers"]["hh_size"] == "4"
            rows = db.query(SubmissionCurrent).filter_by(survey_id=uuid.UUID(made))
            said = {row.submission_data.get("comments") for row in rows}
            assert said == {"The road is cut."}
        listed = client.get(f"/api/surveys/{made}/pretest/runs").json()
        assert len(listed) == 1
        assert client.get(f"/api/surveys/{source}/pretest/runs").json() == []

    def test_without_the_extra_open_answers_it_goes_on(self, written):
        reply = written(_AI(fails=("pretest_words",)), _source())
        assert reply.status_code == 201, reply.text

    def test_nobody_written_makes_no_copy(self, written):
        with TestingSessionLocal() as db:
            before = db.query(SurveyConfig).count()
        reply = written(_AI(fails=("pretest_people",)), _source())
        assert reply.status_code == 503 and "slow down" in reply.json()["detail"]
        with TestingSessionLocal() as db:
            assert db.query(SurveyConfig).count() == before + 1  # the survey itself
