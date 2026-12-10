"""A check whose regex() is slow on some answers still runs on the others."""

import pytest

from database.models import SubmissionCurrent, ValidationRule
from etl import hfc_engine
from etl.pipeline import ETLPipeline

# Flags "aaa", and runs out of time on SLOW.
FORMULA = "regex(${code}, '^(a|aa)+$')"
SLOW = "a" * 60 + "b"


class _Fetcher:
    def __init__(self, codes):
        self.codes = codes

    def get_asset_submissions(self, **_):
        return [
            {
                "_id": number,
                "_uuid": f"uuid-{number}",
                "_submission_time": "2023-10-26T10:00:00Z",
                "end": "2023-10-26T10:15:00Z",
                "enumerator_id": "E1",
                "code": code,
            }
            for number, code in enumerate(self.codes)
        ]

    def get_asset_info(self, asset_uid):
        return None


@pytest.fixture
def rule(test_db, test_survey_config):
    rule = ValidationRule(
        survey_id=test_survey_config.survey_id,
        rule_name="Code",
        rule_data={
            "syntax": "xlsform",
            "check_id": "rule_code",
            "check_expression": FORMULA,
            "issue": "Only a's",
        },
        is_active=True,
    )
    test_db.add(rule)
    test_db.commit()
    return rule


@pytest.fixture
def pull(test_db, test_survey_config, rule):
    """Pull submissions with these answers; returns which ones the check flags."""

    def run(*codes):
        stats = ETLPipeline(test_db, kobo_fetcher=_Fetcher(codes)).run_pipeline(
            str(test_survey_config.survey_id)
        )
        assert stats["errors"] == 0
        submissions = test_db.query(SubmissionCurrent).order_by(SubmissionCurrent._id).all()
        return [
            any(issue["check"] == "rule_code" for issue in submission.data_quality_issues)
            for submission in submissions
        ]

    return run


def test_a_slow_answer_hides_no_flag_on_the_others(pull):
    assert pull("aaa", SLOW, "aaa", "b") == [True, False, True, False]


def test_past_the_limit_the_rest_wait_for_the_next_pull(test_db, pull, monkeypatch):
    monkeypatch.setattr(hfc_engine, "_MAX_RULE_TIMEOUTS", 2)
    assert pull(SLOW, SLOW, "aaa", "aaa") == [False, False, False, False]
    hashes = [s.validation_rule_hash for s in test_db.query(SubmissionCurrent)]
    assert hashes.count(None) == 2  # not recorded as checked

    assert pull("b", "b", "aaa", "aaa") == [False, False, True, True]
    assert all(s.validation_rule_hash for s in test_db.query(SubmissionCurrent))


def test_a_check_left_out_keeps_the_flags_it_raised_before(test_db, pull, rule, monkeypatch):
    assert pull("b", "aaa") == [False, True]

    monkeypatch.setattr(hfc_engine, "_MAX_RULE_TIMEOUTS", 1)
    rule.rule_data = {**rule.rule_data, "issue": "Reworded"}  # every submission is due again
    test_db.commit()
    assert pull(SLOW, "aaa") == [False, True]


def test_a_slow_repeat_entry_keeps_the_flags_on_the_entries_before_it(
    test_db, test_survey_config, rule
):
    rule.rule_data = {**rule.rule_data, "roster_name": "people"}
    test_db.commit()
    engine = hfc_engine.HFCEngine(test_db, test_survey_config)

    issues = engine.run_checks({"people": [{"code": "aaa"}, {"code": SLOW}]}, "u1")

    assert [i.metadata["entry"] for i in issues if i.check == "rule_code"] == [1]
