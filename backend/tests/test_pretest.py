"""
The pilot pre-test (pretest/): made-up interviews through a form, what they
find, and the people an AI plays.
"""

import json
import re
import uuid
from datetime import date
from types import SimpleNamespace
from typing import ClassVar

import pytest

from database.models import PretestRun, SubmissionCurrent, SurveyConfig, ValidationRule
from forms.schema import load_form_schema
from pretest import writer
from pretest.expressions import Unreadable, constants, evaluate, holds
from pretest.interview import Form, Interviewer
from pretest.played import Person, play
from pretest.report import Pretest
from pretest.respondents import Played
from services import sample_survey
from services.ai_client import CallUsage
from services.ai_errors import RATE_LIMITED, AIError
from services.ai_service import AIService
from tests.lint_forms import GROUPED_API, GROUPED_STORED, HEALTHY, UNREACHABLE, _choice, _q, form
from tests.test_api_endpoints import TestingSessionLocal, _ensure_test_user
from tests.test_mcp_server import (  # noqa: F401 -- fixture
    _token,
    call,
    client,
)

TODAY = date(2026, 12, 21)  # a Monday
YES_NO = [_choice("yn", "yes", "Yes"), _choice("yn", "no", "No")]


def value(expression, answers=None, **options):
    given = answers or {}
    return evaluate(expression, lambda name: given.get(name, ""), today=TODAY, **options)


class TestExpressions:
    @pytest.mark.parametrize(
        ("expression", "current", "expected"),
        [
            (". >= 0 and . <= 120", "50", True),
            (". >= 0 and . <= 120", "121", False),
            (". > 0.5", "0.6", True),
            ("(. >= 0) or . = -99", "-99", True),
            ("regex(., '^[0-9]{3}$')", "123", True),
            ("regex(., '[0-9]{3}')", "1234", False),  # the whole answer, as in ODK
            ("not(selected(., 'dk') and count-selected(.) > 1)", "dk rice", False),
            (". <= today()", "2026-12-21", True),
            (". <= today()", "2026-12-22", False),
            (". > date('2020-01-01')", "2019-12-31", False),
            ("string-length(.) = 3", "a.b", True),
        ],
    )
    def test_constraints(self, expression, current, expected):
        found = holds(expression, lambda name: "", today=TODAY, current=current)
        assert found is expected

    def test_calculations(self):
        assert value("int((today() - ${dob}) div 365.25)", {"dob": "1996-12-20"}) == 30
        assert value("if(${a} = 0, 0, 10 div ${a})", {"a": "0"}) == 0
        assert value("sum(${ages})", {"ages": ["3", "", "4"]}) == 7
        assert value("count(${roster})", {"roster": [{"age": "3"}, {}]}) == 2

    def test_a_blank_is_not_a_number(self):
        assert not value("${a} >= 0")
        assert value("${a} = ''")

    def test_what_it_cannot_read_is_said_not_guessed(self):
        for expression in ("pulldata('x', 'y', 'z', ${a})", "${a} >", "other_name = 1"):
            with pytest.raises(Unreadable):
                value(expression)

    def test_the_values_an_expression_names(self):
        assert constants("${age} >= 60 and ${b1} = 'x y' and . != -99") == (
            "60",
            "x y",
            "99",
            "-99",
        )


def interview(source, answers, **options):
    interviewer = Interviewer(Form(load_form_schema(source)), TODAY)
    return interviewer.run(Played(answers), **options)


class TestInterview:
    @pytest.mark.parametrize("source", [GROUPED_API, GROUPED_STORED])
    def test_answers_come_out_as_kobo_keys_them(self, source):
        people = [{"member_name": "Ada"}, {"member_name": "Ben"}]
        walk = interview(
            source,
            {"enumerator_id": "E01", "consent": "yes", "full_name": "Ada", "hh_roster": people},
        )
        assert walk.data["main/full_name"] == "Ada"
        assert walk.data["main/hh_roster"] == [
            {"main/hh_roster/member_name": "Ada"},
            {"main/hh_roster/member_name": "Ben"},
        ]
        assert walk.data["main/hh_count"] == "2"

    @pytest.mark.parametrize("source", [GROUPED_API, GROUPED_STORED])
    def test_a_groups_condition_hides_what_is_in_it(self, source):
        walk = interview(source, {"enumerator_id": "E01", "consent": "no", "full_name": "Ada"})
        assert "full_name" not in walk.shown and "main/full_name" not in walk.data

    def test_a_refused_answer_is_kept_out(self):
        walk = interview(HEALTHY, {"consent": "yes", "age": 150})
        assert [(r.name, r.answer) for r in walk.refused] == [("age", "150")]
        assert "age" not in walk.data
        assert walk.blank == ["enumerator_id", "district"]

    def test_one_refused_answer_is_not_blamed_on_the_next(self):
        source = form(
            _q("integer", "size", required="yes", constraint=". < 12"),
            _q("integer", "women", required="yes", constraint=". <= ${size}"),
        )
        walk = interview(source, {"size": 14, "women": 8})
        assert [refusal.name for refusal in walk.refused] == ["size"]
        assert walk.data == {"women": "8"}

    def test_a_calculation_further_down_is_up_to_date(self):
        source = form(
            _q("integer", "a"),
            _q("text", "why", relevant="${double} > 10"),
            _q("calculate", "double", calculation="${a} * 2"),
        )
        assert "why" in interview(source, {"a": 6}).shown
        assert "why" not in interview(source, {"a": 5}).shown

    def test_a_condition_inside_a_repeat_reads_its_own_entry(self):
        source = form(
            _q("integer", "age", roster_name="people", group_path="people"),
            _q("text", "job", roster_name="people", group_path="people", relevant="${age} > 17"),
        )
        entries = [{"age": 30, "job": "farmer"}, {"age": 5, "job": "none"}]
        assert interview(source, {"people": entries}).data["people"] == [
            {"people/age": "30", "people/job": "farmer"},
            {"people/age": "5"},
        ]

    def test_a_choice_filter_narrows_the_options(self):
        source = form(
            _q("select_one regions", "region"),
            _q("select_one towns", "town", choice_filter="region=${region}"),
            choices=[
                _choice("regions", "n"),
                _choice("regions", "s"),
                {**_choice("towns", "t1"), "region": "n"},
                {**_choice("towns", "t2"), "region": "s"},
            ],
        )
        assert interview(source, {"region": "n", "town": "t1"}).data["town"] == "t1"
        assert "town" not in interview(source, {"region": "n", "town": "t2"}).data


# --------------------------------------------------------------------------
# A survey pre-tested
# --------------------------------------------------------------------------


def _survey(db, source, checks=(), **config):
    survey = SurveyConfig(
        survey_name=f"Pre-test {uuid.uuid4()}",
        user_id=_ensure_test_user(db).user_id,
        config_data={"kobo_tool": source, "core_identifiers": {}, **config},
    )
    db.add(survey)
    db.flush()
    for name, formula in checks:
        db.add(
            ValidationRule(
                survey_id=survey.survey_id,
                rule_name=name,
                rule_data={"syntax": "xlsform", "check_expression": formula, "issue": name},
                is_active=True,
            )
        )
    db.commit()
    return survey


def pretested(source, checks=(), **config):
    with TestingSessionLocal() as db:
        survey = _survey(db, source, checks, **config)
        return Pretest(db, survey, load_form_schema(source), today=TODAY).run()


def kinds(report):
    return {(f.kind, *f.questions) for f in report.findings}


def statuses(report):
    return {check.name: check.status for check in report.checks}


@pytest.mark.usefixtures("client")
class TestTheForm:
    def test_a_sound_form_has_nothing_to_report(self):
        report = pretested(HEALTHY)
        assert report.findings == [] and report.complete
        assert report.questions_reached == report.questions == 5

    def test_the_same_every_time(self):
        assert pretested(HEALTHY).as_dict() == pretested(HEALTHY).as_dict()

    @pytest.mark.parametrize("count", ["5", 5, "${size}"])
    def test_a_repeat_has_as_many_entries_as_the_form_sets(self, count):
        source = form(
            _q("integer", "size", constraint=". = 5", required="yes"),
            {"type": "begin_repeat", "name": "people", "repeat_count": count},
            _q("text", "fifth", relevant="position(..) = 5"),
            _q("text", "sixth", relevant="position(..) = 6"),
            {"type": "end_repeat"},
        )
        report = pretested(source)
        assert [f.questions for f in report.findings if f.kind == "never_shown"] == [["sixth"]]
        # Someone played has no more entries than they gave.
        walk = interview(source, {"size": 5, "people": [{"fifth": "x"}]})
        assert "fifth" not in walk.shown

    @pytest.mark.parametrize("count", ["0", 0])
    def test_a_repeat_the_form_sets_to_none(self, count):
        source = form(
            {"type": "begin_repeat", "name": "people", "repeat_count": count},
            _q("text", "name"),
            {"type": "end_repeat"},
        )
        assert ("never_shown", "name") in kinds(pretested(source))

    def test_a_question_no_one_reaches(self):
        assert ("never_shown", "child_age") in kinds(pretested(UNREACHABLE))

    def test_one_finding_for_a_broken_gate_and_what_waits_on_it(self):
        source = form(
            _q("select_one yn", "a"),
            _q("integer", "b", relevant="${a} = 'maybe'"),
            _q("integer", "c", relevant="${a} = 'maybe'"),
            _q("integer", "d", relevant="${b} > 3"),
            choices=YES_NO,
        )
        (finding,) = pretested(source).findings
        assert finding.questions == ["b", "c"]
        assert "1 more question" in finding.details

    def test_a_question_behind_narrow_conditions_is_found(self):
        source = form(
            _q("select_one many", "town"),
            _q("integer", "age", constraint=". >= 0 and . <= 120", relevant="${town} = 't37'"),
            _q("text", "exact", relevant="${age} = 83"),
            choices=[_choice("many", f"t{number}") for number in range(60)],
        )
        report = pretested(source)
        assert report.findings == []
        assert report.questions_reached == 3

    def test_a_condition_that_never_skips(self):
        source = form(
            _q("select_one yn", "a", required="yes"),
            _q("text", "b", relevant="not(selected(${a}, 'typo'))"),
            choices=YES_NO,
        )
        assert kinds(pretested(source)) == {("always_shown", "b")}

    def test_a_constraint_that_refuses_everything(self):
        source = form(_q("integer", "a", required="yes", constraint=". > 10 and . < 5"))
        (finding,) = pretested(source).findings
        assert (finding.kind, finding.severity) == ("refuses_all", "error")

    def test_earlier_answers_that_leave_the_interview_stuck(self):
        source = form(
            _q("integer", "adults", required="yes", constraint=". >= 0 and . <= 20"),
            _q("integer", "women", required="yes", constraint=". > 0 and . <= ${adults}"),
        )
        (finding,) = pretested(source).findings
        assert finding.kind == "sometimes_refuses_all"
        assert "`adults` = 0" in finding.details

    def test_a_filter_that_leaves_no_options(self):
        source = form(
            _q("select_one regions", "region", required="yes"),
            _q("select_one towns", "town", required="yes", choice_filter="region=${region}"),
            choices=[
                _choice("regions", "n"),
                _choice("regions", "s"),
                {**_choice("towns", "t1"), "region": "n"},
            ],
        )
        (finding,) = pretested(source).findings
        assert finding.kind == "no_options" and "`region` is s" in finding.details

    def test_what_it_cannot_work_out_is_listed_and_not_a_finding(self):
        source = form(
            _q("text", "a"),
            _q("text", "b", relevant="pulldata('f', 'x', 'y', ${a}) = 1"),
        )
        report = pretested(source)
        assert report.findings == []
        assert [(row["question"], row["what"]) for row in report.not_tested] == [
            ("b", "skip logic")
        ]

    def test_out_of_time_it_says_so(self):
        with TestingSessionLocal() as db:
            survey = _survey(db, UNREACHABLE)
            schema = load_form_schema(UNREACHABLE)
            report = Pretest(db, survey, schema, today=TODAY, seconds=0).run()
        assert not report.complete and report.findings == []


@pytest.mark.usefixtures("client")
class TestTheChecks:
    SOURCE = form(
        _q("start", "start"),
        _q("end", "end"),
        _q("today", "today"),
        _q("integer", "size", required="yes", constraint=". > 0 and . < 40"),
        _q("integer", "children", required="yes", constraint=". >= 0"),
        _q("select_one yn", "farms", required="yes"),
        _q("integer", "land", relevant="${farms} = 'yes'"),
        _q("integer", "wage", relevant="${farms} = 'no'"),
        choices=YES_NO,
    )

    def test_custom_checks(self):
        report = pretested(
            self.SOURCE,
            [
                ("fires", "${children} > ${size}"),
                ("rare", "${children} = 7 and ${size} = 8"),
                ("wrong way round", "${size} > 0"),
                ("wrong way round, or not", "${size} * 3 + ${children} != 1234"),
                ("stopped by the form", "${size} > 100"),
                ("impossible", "${size} > 5 and ${size} < 3"),
                ("never together", "${land} > ${wage}"),
                ("no such question", "${gone} > 1"),
                ("left blank", "is-blank(${land})"),
                ("required left blank", "is-blank(${size})"),
            ],
        )
        assert statuses(report) == {
            "fires": "fires",
            "rare": "fires",
            "wrong way round": "always",
            # Flags everyone met, but arithmetic can't be tried in full: not called a fault.
            "wrong way round, or not": "not_tested",
            "stopped by the form": "prevented",
            "impossible": "never",
            "never together": "never",
            "no such question": "broken",
            "left blank": "fires",
            "required left blank": "prevented",
        }
        details = {check.name: check.details for check in report.checks}
        assert "No interview had all the answers" in details["never together"]

    def test_an_older_python_style_check(self):
        with TestingSessionLocal() as db:
            survey = _survey(db, self.SOURCE)
            data = {
                "check_id": "old",
                "check_expression": "(size > 38) & (children == 0)",
                "variables_involved": ["size", "children"],
            }
            rule = ValidationRule(
                survey_id=survey.survey_id, rule_name="old", rule_data=data, is_active=True
            )
            db.add(rule)
            db.commit()
            schema = load_form_schema(self.SOURCE)
            report = Pretest(db, survey, schema, today=TODAY).run()
        assert [(c.status, c.example) for c in report.checks] == [
            ("fires", {"size": "39", "children": "0"})
        ]

    def test_built_in_checks(self):
        report = pretested(
            self.SOURCE,
            core_identifiers={"date_interview": "today", "start_time": "start", "end_time": "fin"},
            quality_checks={
                "flag_weekend": True,
                "weekend_days": [4],
                "flag_out_of_period": True,
                "flag_office_hours": True,
                "flag_empty_percentage": True,
                "flag_outliers": True,
                "outlier_variables": ["land"],
            },
            global_parameters={
                "data_collection_start_date": "2026-12-01",
                "min_survey_duration_minutes": 10,
            },
        )
        assert statuses(report) == {
            "date_out_of_range": "fires",
            "interview_on_weekend": "fires",
            "interview_out_of_office_hours": "fires",
            "duration_too_short": "broken",  # the form has no `fin`
            "empty_percentage_high": "prevented",
            "outlier_land": "not_tested",
        }

    @pytest.mark.parametrize(
        ("source", "special_values"),
        [
            (  # only inside a repeat
                form(
                    _q("begin_repeat", "member", repeat_count="2"),
                    _q("integer", "age", required="yes"),
                    _q("end_repeat", ""),
                ),
                {"dk_value": -99},
            ),
            (form(_q("text", "why", required="yes")), {"dk_value": -99, "dk_string_value": []}),
            (
                form(_q("text", "why", required="yes")),
                {"dk_value": [], "dk_string_value": [], "dk_text_values": ["ne sait pas"]},
            ),
            (
                form(
                    _q("integer", "size", required="yes", constraint=". >= 0 or . = -999"),
                ),
                {"dk_value": [-99, -999]},
            ),
            (
                form(
                    _q("select_one yn", "farms", required="yes"),
                    choices=[_choice("yn", "yes", "Yes"), _choice("yn", "-99", "Don't know")],
                ),
                {"dk_value": -99},
            ),
        ],
        ids=["repeat", "text", "typed", "second code", "numeric option"],
    )
    def test_dont_know_answers_wherever_the_engine_counts_them(self, source, special_values):
        report = pretested(
            source,
            special_values=special_values,
            quality_checks={"flag_dk_percentage": True, "dk_percentage_threshold": 100},
        )
        assert statuses(report)["dk_percentage_high"] == "fires"

    @pytest.mark.parametrize(
        ("logic_missing", "expected"), [(False, "fires"), (True, "not_tested")]
    )
    def test_a_stored_form_without_its_logic(self, logic_missing, expected):
        """The form just read from Kobo decides, not the stored copy."""
        stored = form(_q("select_one yn", "farms"), _q("integer", "land"), choices=YES_NO)
        live = form(
            _q("select_one yn", "farms"),
            _q("integer", "land", relevant="${farms} = 'yes'"),
            choices=YES_NO,
        )
        checks = {"flag_empty_percentage": True, "empty_percentage_threshold": 50}
        with TestingSessionLocal() as db:
            survey = _survey(
                db, stored, [("left blank", "is-blank(${land})")], quality_checks=checks
            )
            schema = load_form_schema(stored if logic_missing else live)
            report = Pretest(db, survey, schema, logic_missing=logic_missing, today=TODAY).run()
        assert report.form_logic_missing is logic_missing
        found = statuses(report)
        assert found["empty_percentage_high"] == expected
        assert found["left blank"] == expected


@pytest.mark.usefixtures("client")
class TestPeople:
    def played(self, *people, checks=()):
        with TestingSessionLocal() as db:
            survey = _survey(db, HEALTHY, checks)
            pretest = Pretest(db, survey, load_form_schema(HEALTHY), today=TODAY)
            return play(pretest, [Person(f"P{n}", answers) for n, answers in enumerate(people)])

    def test_what_went_wrong_is_counted_over_everyone(self):
        base = {"enumerator_id": "E01", "consent": "yes", "district": "north"}
        result = self.played(
            {**base, "age": "130"},
            {**base, "age": "125", "foods": ["rice"]},
            {**base, "age": "30", "district": "west"},
            {"enumerator_id": "E01", "consent": "no", "age": "40"},
            checks=[("Young", "${age} < 31")],
        )
        found = {(p["kind"], p["subject"]): p for p in result["problems"]}
        assert set(found) == {
            ("answer_refused", "age"),
            ("not_an_option", "district"),
            ("never_asked", "age"),
            ("flagged_by_check", "Young"),
        }
        assert found["answer_refused", "age"]["count"] == 2
        assert found["answer_refused", "age"]["examples"] == ["130", "125"]
        # Answers are shown in words.
        assert {"question": "“Which foods?”", "answer": "Rice"} in result["interviews"][1][
            "answers"
        ]

    def test_an_options_label_counts_as_the_option(self):
        assert self.played({"enumerator_id": "Amina", "consent": "No"})["problems"] == []


# --------------------------------------------------------------------------
# People written by the AI
# --------------------------------------------------------------------------


def _reply(name, **answers):
    pairs = [{"question": q, "answer": a} for q, a in answers.items()]
    repeats = [{"repeat": "hh_roster", "answers": [{"question": "member_name", "answer": "Ada"}]}]
    return {"people": [{"who": name, "answers": pairs, "repeats": repeats}]}


class _AI:
    """
    Writes the same people in every call, or fails the first ones. Then blames
    the form for every clash, or says what ``verdicts`` does by question name.
    """

    def __init__(self, reply, failures=0, verdicts=None):
        self.reply, self.failures, self.verdicts, self.calls = reply, failures, verdicts, []

    def _verdict(self, number, name):
        verdict, answer = (self.verdicts or {}).get(name, ("form_problem", ""))
        why, fix = ("It is true.", "Allow it.") if verdict == "form_problem" else ("", "")
        return {"number": number, "verdict": verdict, "answer": answer, "why": why, "fix": fix}

    def complete_json(self, provider, *, record, **kwargs):
        self.calls.append(kwargs)
        failed = len(self.calls) <= self.failures
        written = 0 if kwargs["name"] == "pretest_review" else 2000
        record(CallUsage("gpt-6-luna", "rate_limited" if failed else "ok", 1000, written))
        if failed:
            raise AIError(RATE_LIMITED, "slow down")
        if kwargs["name"] == "pretest_review":
            if self.verdicts == "fail":
                raise AIError(RATE_LIMITED, "slow down")
            asked = re.findall(r"^(\d+)\. `(\w+)`", kwargs["user"], re.M)
            return {"clashes": [self._verdict(int(n), name) for n, name in asked]}
        return self.reply


def _service(ai):
    service = AIService()
    service.ai = ai
    return service


class TestTheWriter:
    def written(self, ai, **options):
        schema = load_form_schema(GROUPED_STORED)
        provider = SimpleNamespace(connection_id=None)
        return writer.write_people(_service(ai), schema, None, provider=provider, **options)

    def test_people_with_their_repeats(self):
        people = self.written(_AI(_reply("a farmer", consent="yes")))
        assert len(people) == len(writer.KINDS)
        assert people[0].who == "1. a farmer"
        assert people[0].answers == {"consent": "yes", "hh_roster": [{"member_name": "Ada"}]}

    def test_the_ai_is_not_told_the_forms_logic(self):
        ai = _AI(_reply("someone"))
        writer.write_people(
            _service(ai), load_form_schema(HEALTHY), None, provider=SimpleNamespace()
        )
        told = json.dumps([call for call in ai.calls if call["name"] == "pretest_people"])
        assert "Which foods?" in told
        assert "relevant" not in told and "120" not in told

    def test_a_failed_call_costs_only_its_people(self):
        spent = []
        ai = _AI(_reply("x"), failures=1)
        people = self.written(ai, record=spent.append)
        assert len(people) == len(writer.KINDS) - 1
        assert len(spent) == len(ai.calls)

    def test_every_call_failing_is_an_error(self):
        with pytest.raises(AIError):
            self.written(_AI(_reply("x"), failures=99))


SOME_FORM = form(
    _q("select_one yn", "farms", required="yes"),
    _q("integer", "land", label="Hectares", required="yes", relevant="${farms} = 'yes'", constraint=". <= 5"),
    _q("integer", "age", label="Age", required="yes", constraint=". >= 18"),
    _q("select_multiple src", "sources", label="Sources", constraint="not(selected(., 'none') and count-selected(.) > 1)"),
    _q("begin_repeat", "plots"),
    _q("integer", "size", constraint=". > 0"),
    _q("end_repeat", "plots"),
    choices=[
        _choice("yn", "yes", "Yes"),
        _choice("yn", "no", "No"),
        *(_choice("src", c, c.title()) for c in ("none", "river", "well")),
    ],
)  # fmt: skip


@pytest.mark.usefixtures("client")
class TestWhoseFaultItIs:
    """What the simulated respondents run into is the form's fault only when looked into."""

    def reported(self, answers, verdicts=None, repeats=(), checks=()):
        pairs = [{"question": q, "answer": a} for q, a in answers.items()]
        ai = _AI(
            {"people": [{"who": "x", "answers": pairs, "repeats": list(repeats)}]},
            verdicts=verdicts,
        )
        people = writer.write_people(
            _service(ai), load_form_schema(SOME_FORM), None, provider=SimpleNamespace()
        )
        with TestingSessionLocal() as db:
            survey = _survey(db, SOME_FORM, checks)
            pretest = Pretest(db, survey, load_form_schema(SOME_FORM), today=TODAY)
            problems = play(pretest, people)["problems"]
        reviews = [call for call in ai.calls if call["name"] == "pretest_review"]
        return people[0].answers, {(p["kind"], p["subject"]): p for p in problems}, reviews

    SOUND: ClassVar = {"farms": "yes", "land": "2", "age": "40", "sources": "river"}

    def test_nothing_to_look_into_costs_nothing(self):
        assert self.reported(self.SOUND)[1:] == ({}, [])

    def test_a_form_problem_says_why_and_what_to_change(self):
        _, found, _ = self.reported({**self.SOUND, "land": "12"})
        assert set(found) == {("answer_refused", "land")}
        problem = found["answer_refused", "land"]
        assert (problem["why"], problem["fix"]) == ("It is true.", "Allow it.")
        assert problem["count"] == len(writer.KINDS)

    def test_a_slip_is_put_right_and_not_reported(self):
        given = {"farms": "yes", "sources": "river", "age": "12"}
        verdicts = {"land": ("slip", "3"), "age": ("form_is_right", "")}
        answers, found, _ = self.reported(given, verdicts)
        assert found == {} and answers["land"] == "3" and "age" not in answers

    def test_an_answer_to_a_skipped_question_is_dropped(self):
        answers, found, _ = self.reported(
            {**self.SOUND, "farms": "no"}, {"land": ("form_is_right", "2")}
        )
        assert found == {} and "land" not in answers

    def test_only_the_entry_that_was_wrong_is_put_right(self):
        entries = [
            {"repeat": "plots", "answers": [{"question": "size", "answer": size}]}
            for size in ("0", "4")
        ]
        answers, found, _ = self.reported(self.SOUND, {"size": ("slip", "1")}, entries)
        assert found == {} and answers["plots"] == [{"size": "1"}, {"size": "4"}]

    def test_nothing_is_reported_when_nobody_could_look_into_it(self):
        assert self.reported({**self.SOUND, "land": "12"}, "fail")[1] == {}

    @pytest.mark.parametrize(
        "slip",
        [
            {"land": "about 3"},
            {"land": "1.0"},
            {"land": "not sure"},
            {"sources": "River, Well"},
            {"sources": "none river"},
        ],
    )
    def test_how_an_answer_is_written_is_never_the_forms_fault(self, slip):
        assert self.reported({**self.SOUND, **slip})[1].keys() <= {
            ("required_not_answered", "land")
        }

    def test_a_check_is_doubted_only_when_it_flags_most_people(self):
        everyone = ("Everyone", "${age} > 30")
        nobody = ("Old", "${age} > 90")
        _, found, _ = self.reported(self.SOUND, checks=[everyone, nobody])
        assert set(found) == {("flagged_by_check", "Everyone")}


# --------------------------------------------------------------------------
# From the app and from an assistant
# --------------------------------------------------------------------------


def _sample():
    with TestingSessionLocal() as db:
        survey, _ = sample_survey.add(db, _ensure_test_user(db), today=TODAY)
        return str(survey.survey_id)


def _stored_rows():
    with TestingSessionLocal() as db:
        return db.query(SubmissionCurrent).count()


class TestFromTheApp:
    def test_the_sample_survey(self, client):  # noqa: F811
        survey_id = _sample()
        before = _stored_rows()
        reply = client.post(f"/api/surveys/{survey_id}/pretest")
        assert reply.status_code == 200, reply.text
        report = reply.json()
        assert report["findings"] == [] and report["complete"]
        custom = [c["status"] for c in report["checks"] if not c["built_in"]]
        assert custom and set(custom) <= {"fires", "prevented"}
        assert _stored_rows() == before

    def test_kept_runs_are_the_surveys_own(self, client):  # noqa: F811
        with TestingSessionLocal() as db:
            user = _ensure_test_user(db)
            survey_id, other = (_survey(db, HEALTHY).survey_id for _ in range(2))
            for problems in (1, 0):
                db.add(
                    PretestRun(
                        survey_id=survey_id,
                        created_by=user.user_id,
                        people=2,
                        problems=problems,
                        respondents=[],
                        report={"people": 2, "problems": [], "interviews": []},
                    )
                )
                db.commit()
        runs = f"/api/surveys/{survey_id}/pretest/runs"
        listed = client.get(runs).json()
        assert [row["problems"] for row in listed] == [0, 1]
        assert "report" not in listed[0]
        assert client.get(f"{runs}/{listed[1]['run_id']}").json()["report"]["people"] == 2
        assert client.get(f"/api/surveys/{other}/pretest/runs").json() == []
        missing = client.get(f"/api/surveys/{other}/pretest/runs/{listed[0]['run_id']}")
        assert missing.status_code == 404


class TestFromAnAssistant:
    def test_without_and_with_people(self, client):  # noqa: F811
        survey_id, token = _sample(), _token()
        report = call(client, token, "pretest_form", survey_id=survey_id)
        assert report["questions_reached"] == report["questions"]
        person = {"who": "A widow", "answers": {"consent": "yes", "hh_size": 0}}
        result = call(client, token, "pretest_form", survey_id=survey_id, people=[person])
        assert ("answer_refused", "hh_size") in {
            (p["kind"], p["subject"]) for p in result["problems"]
        }
        assert "interviews" not in result
