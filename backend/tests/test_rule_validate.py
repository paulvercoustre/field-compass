"""Checking a formula check against the form before it is saved."""

import pytest

from forms.schema import load_form_schema
from rules.validate import validate_check
from tests.market_actors_form import CHECKS, MARKET_ACTORS

SCHEMA = load_form_schema(MARKET_ACTORS)


def _report(formula, message="Check this", roster=None, schema=SCHEMA):
    return validate_check(formula, message, roster, schema)


def _errors(formula, **kwargs):
    return [problem.message for problem in _report(formula, **kwargs).errors]


def _warnings(formula, **kwargs):
    return [problem.message for problem in _report(formula, **kwargs).warnings]


@pytest.mark.parametrize("name, formula, message, _flagging", CHECKS)
def test_every_market_actor_check_is_valid(name, formula, message, _flagging):
    report = _report(formula, message)
    assert report.errors == [], name
    assert report.warnings == [], name


def test_unreadable_formula_is_the_only_error():
    assert _errors("${activities} = ") == [_errors("${activities} = ")[0]]
    assert "Couldn't read" in _errors("${activities} = ")[0]


def test_unknown_question_suggests_the_closest():
    errors = _errors("${revenue_2027} > 0")
    assert errors == ["The form has no question `revenue_2027`. Did you mean `${revenue_2026}`?"]


def test_unknown_question_in_the_message():
    report = _report("${revenue_2026} > 0", message="Revenue ${revenu}")
    assert [(p.where, p.message.split(".")[0]) for p in report.errors] == [
        ("message", "The form has no question `revenu`")
    ]


def test_unknown_choice_in_selected_lists_the_options():
    errors = _errors("selected(${activities}, 'distill')")
    assert errors[0].startswith("'distill' isn't an option of `activities`. Did you mean 'distil'?")
    assert "'grow', 'buy_petals', 'distil'" in errors[0]


def test_unknown_choice_in_a_comparison():
    assert _errors("${loan_applied} = 'dk'")[0].startswith("'dk' isn't an option of `loan_applied`")
    assert _errors("'dk' = ${loan_applied}")  # either side
    assert _errors("${loan_applied} = ''") == []  # empty is a test, not a choice


def test_equality_on_a_select_multiple_warns():
    warnings = _warnings("${activities} = 'grow'")
    assert len(warnings) == 1 and "selected(${activities}, 'grow')" in warnings[0]


def test_equality_with_an_exclusive_option_does_not_warn():
    assert _warnings("${assets_main} = 'none'") == []
    assert _warnings("${energy_sources} = 'dont_know'") == []


def test_selected_on_a_question_that_is_not_a_select_warns():
    assert "not a select question" in _warnings("selected(${revenue_2026}, '5')")[0]


def test_arithmetic_on_a_question_that_is_not_a_number_warns():
    assert "not a number" in _warnings("${sampling_category} * 2 > 1")[0]
    assert _warnings("${revenue_2026} * 2 > ${revenue_2025}") == []


def test_repeat_question_outside_its_repeat_is_an_error():
    errors = _errors("${buyer_share_pct} > 50")
    assert errors and "inside the repeat `buyers`" in errors[0]


def test_repeat_question_in_its_repeat_or_an_aggregate_is_fine():
    assert _errors("${buyer_share_pct} > 50", roster="buyers") == []
    assert _errors("sum(${buyer_share_pct}) > 100") == []
    assert _errors("count(${buyers}) > 10") == []


def test_a_repeat_read_without_count_is_an_error():
    assert "count(${buyers})" in _errors("${buyers} > 10")[0]


def test_unknown_repeat():
    report = _report("${buyer_share_pct} > 50", roster="buyer")
    assert report.errors[0].where == "roster_name"
    assert "Did you mean `buyers`?" in report.errors[0].message


def test_a_group_is_not_a_question():
    schema = load_form_schema(
        {
            "survey": [
                {"type": "begin_group", "name": "profile"},
                {"type": "integer", "name": "age"},
                {"type": "end_group", "name": ""},
            ]
        }
    )
    assert "is a group" in _errors("${profile} > 1", schema=schema)[0]


def test_without_a_stored_form_only_the_syntax_is_checked():
    report = _report("${anything} > 1", schema=load_form_schema({}))
    assert report.ok
    assert "no stored form" in report.warnings[-1].message


def test_no_question_and_no_message_warn():
    warnings = _warnings("1 > 0", message="")
    assert any("reads no question" in w for w in warnings)
    assert any("Add a message" in w for w in warnings)


def test_references_cover_formula_and_message():
    report = _report("${revenue_2026} > 0", message="${revenue_2025} then ${revenue_2026}")
    assert report.references == ["revenue_2026", "revenue_2025"]


def test_or_other_from_file_date_sub_and_regex_validation():
    schema = load_form_schema(
        {
            "survey": [
                {"type": "select_one crops or_other", "name": "crop"},
                {"type": "select_multiple_from_file districts.csv", "name": "districts"},
                {"type": "date", "name": "visit_date"},
                {"type": "text", "name": "phone"},
            ],
            "choices": [{"list_name": "crops", "name": "rose", "label": "Rose"}],
        }
    )
    assert _errors("${crop} = 'other'", schema=schema) == []
    assert _warnings("selected(${districts}, 'd1')", schema=schema) == []
    assert _warnings("today() - ${visit_date} > 7", schema=schema) == []
    assert _errors("regex(${phone}, '(')", schema=schema)


def test_invalid_aggregates_and_deep_formulas_report_errors_without_crashing():
    assert _errors("sum(${buyers}) > 1")
    assert _errors("sum(${buyer_share_pct} * 2) > 100")
    assert _errors("1+" * 1000 + "1")
    report = validate_check("${revenue_2026} > 0", "ok", ["buyers"], SCHEMA)  # type: ignore[arg-type]
    assert not report.ok and report.errors[0].where == "roster_name"
