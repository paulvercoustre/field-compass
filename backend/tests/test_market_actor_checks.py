"""
The consistency checks a review of a market-actors survey asked for, run the
way a pull runs them: saved through the rules service, checked by the engine.
"""

from copy import deepcopy

import pytest

from etl.hfc_engine import HFCEngine
from rules.service import create_rule
from tests.market_actors_form import BASE, CHECKS, MARKET_ACTORS


@pytest.fixture
def survey(test_db, test_survey_config):
    config = deepcopy(test_survey_config.config_data)
    config["kobo_tool"] = MARKET_ACTORS
    config["special_values"] = {"dk_value": [-99, -98], "dk_string_value": ["dont_know"]}
    test_survey_config.config_data = config
    test_db.commit()
    return test_survey_config


@pytest.fixture
def engine(test_db, survey):
    ids = {}
    for name, formula, message, _ in CHECKS:
        rule, report = create_rule(
            test_db,
            survey,
            None,
            rule_name=name,
            rule_data={"syntax": "xlsform", "check_expression": formula, "issue": message},
        )
        assert report.ok, (name, report.errors)
        ids[name] = rule.rule_data["check_id"]
    test_db.commit()
    engine = HFCEngine(test_db, survey)
    engine.preload_rules()
    engine.check_ids = ids
    return engine


def _custom(engine, answers):
    issues = engine.run_checks({**answers, "_uuid": "u1"}, "u1")
    by_id = {check_id: name for name, check_id in engine.check_ids.items()}
    return {by_id[i.check]: i for i in issues if i.check in by_id}


def test_a_consistent_submission_flags_nothing(engine):
    assert _custom(engine, BASE) == {}


@pytest.mark.parametrize("name, _formula, _message, flagging", CHECKS, ids=[c[0] for c in CHECKS])
def test_each_check_flags_its_problem(engine, name, _formula, _message, flagging):
    flagged = _custom(engine, {**BASE, **flagging})
    assert name in flagged
    issue = flagged[name]
    assert issue.metadata["values"]
    assert set(flagging) <= set(issue.metadata["values"]) | {"respondent_gender"}


def test_messages_show_what_was_compared(engine):
    flagged = _custom(engine, {**BASE, "oil_sell_price_afghan": "13990"})
    assert flagged["Sales don't add up to revenue"].message == (
        "Sales add up to 29,630,000 AFN but revenue is 4,000,000 AFN: "
        "check the units (per tola, per bottle)."
    )
    flagged = _custom(engine, {**BASE, "rose_area_jerib": "0.5"})
    assert flagged["Implausible yield per jerib"].message == "4,000 kg of petals per jerib."


def test_dont_know_revenue_is_not_judged(engine):
    flagged = _custom(engine, {**BASE, "oil_sell_price_afghan": "13990", "revenue_2026": "-99"})
    assert "Sales don't add up to revenue" not in flagged
    assert "Revenue jumped five-fold" not in flagged


def test_skipped_questions_do_not_stop_a_check(engine):
    trader = {
        key: value
        for key, value in BASE.items()
        if not key.startswith(("petals_harvested", "rose_area"))
    }
    trader.update(activities="trade", sampling_category="processor")
    assert "Processor that doesn't distil" in _custom(engine, trader)
    # The oil balance reads a harvest a trader was never asked: coalesce makes it 0.
    flagged = _custom(engine, {**trader, "oil_produced_grams_2026": "25000"})
    assert "More oil than the petals allow" in flagged


def test_a_check_on_a_repeat_flags_each_entry(test_db, survey):
    create_rule(
        test_db,
        survey,
        None,
        rule_name="Share over 100%",
        rule_data={
            "syntax": "xlsform",
            "check_expression": "${buyer_share_pct} > 100",
            "issue": "${buyer_kind} takes ${buyer_share_pct}% of sales",
            "roster_name": "buyers",
        },
    )
    test_db.commit()
    engine = HFCEngine(test_db, survey)
    answers = {
        "buyers": [
            {"buyers/buyer_kind": "trader", "buyers/buyer_share_pct": "60"},
            {"buyers/buyer_kind": "exporter", "buyers/buyer_share_pct": "140"},
        ]
    }
    issues = [i for i in engine.run_checks({**answers, "_uuid": "u"}, "u") if i.metadata]
    assert [(i.message, i.metadata.get("entry")) for i in issues] == [
        ("Entry 2: exporter takes 140% of sales", 2)
    ]


@pytest.mark.parametrize(
    "columns, shown",
    [
        ({}, "Processor (distil)"),  # no language chosen: English
        ({"label_column_survey": "label::French (fr)"}, "Transformateur (distil)"),
        (
            {
                "label_column_survey": "label::English (en)",
                "label_column_choices": "label::French (fr)",
            },
            "Transformateur (distil)",
        ),
    ],
)
def test_a_flag_names_the_option_in_the_survey_s_language(test_db, survey, columns, shown):
    from tests.lint_forms import _choice, _q, form

    config = deepcopy(survey.config_data)
    option = {**_choice("kind", "processor", "Processor"), "label::French (fr)": "Transformateur"}
    config["kobo_tool"] = {
        **form(
            _q("select_one kind", "kind", **{"label::French (fr)": "Type"}),
            _q("select_multiple work", "work"),
            choices=[option, _choice("work", "distil")],
        ),
        **columns,
    }
    survey.config_data = config
    _, report = create_rule(
        test_db,
        survey,
        None,
        rule_name="Kind",
        rule_data={
            "syntax": "xlsform",
            "check_expression": "${kind} = 'processor'",
            "issue": "${kind} (${work})",
        },
    )
    assert report.ok, report.errors
    test_db.commit()

    answers = {"kind": "processor", "work": "distil", "_uuid": "u"}
    issue = next(i for i in HFCEngine(test_db, survey).run_checks(answers, "u") if i.metadata)

    assert issue.message == shown
    # What is stored stays the codes: the app shows those with their labels itself.
    assert issue.metadata["values"] == {"kind": "processor", "work": "distil"}


def test_an_unreadable_saved_check_is_skipped(test_db, survey):
    from database.models import ValidationRule

    test_db.add(
        ValidationRule(
            survey_id=survey.survey_id,
            rule_name="broken",
            rule_data={"syntax": "xlsform", "check_id": "broken", "check_expression": "${a} >"},
            is_active=True,
        )
    )
    test_db.commit()
    issues = HFCEngine(test_db, survey).run_checks({**BASE, "_uuid": "u"}, "u")
    assert [i for i in issues if i.check == "broken"] == []


def test_formula_checks_change_the_validation_hash(test_db, survey):
    before = HFCEngine(test_db, survey).compute_validation_hash()
    create_rule(
        test_db,
        survey,
        None,
        rule_name="Low reliability",
        rule_data={"syntax": "xlsform", "check_expression": "${debrief_reliability} = 'low'"},
    )
    test_db.commit()
    assert HFCEngine(test_db, survey).compute_validation_hash() != before


def _days(monkeypatch):
    """Lets a test move today() on, as the engine sees it."""
    from datetime import date

    import etl.hfc_engine as hfc_engine

    class Day(date):
        current = date(2026, 12, 9)

        @classmethod
        def today(cls):
            return cls.current

    monkeypatch.setattr(hfc_engine, "date", Day)
    return Day


def test_a_check_on_today_is_rerun_each_day(test_db, survey, monkeypatch):
    create_rule(
        test_db,
        survey,
        None,
        rule_name="Interview in the future",
        rule_data={"syntax": "xlsform", "check_expression": "${today} > today()"},
    )
    test_db.commit()
    day = _days(monkeypatch)
    first = HFCEngine(test_db, survey).compute_validation_hash()
    assert HFCEngine(test_db, survey).compute_validation_hash() == first
    day.current = day(2026, 12, 10)
    assert HFCEngine(test_db, survey).compute_validation_hash() != first


def test_every_check_is_rerun_each_day(test_db, survey, monkeypatch):
    """Outlier limits follow the data as it comes in: within a day."""
    create_rule(
        test_db,
        survey,
        None,
        rule_name="Low reliability",
        rule_data={"syntax": "xlsform", "check_expression": "${debrief_reliability} = 'low'"},
    )
    test_db.commit()
    day = _days(monkeypatch)
    first = HFCEngine(test_db, survey).compute_validation_hash()
    assert HFCEngine(test_db, survey).compute_validation_hash() == first
    day.current = day(2026, 12, 10)
    assert HFCEngine(test_db, survey).compute_validation_hash() != first
