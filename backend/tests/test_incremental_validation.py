"""A pull runs the checks on what changed in Kobo, or on everything once the checks change."""

from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from database.models import SubmissionCurrent, ValidationRule
from etl.pipeline import ETLPipeline


def _kobo(number, age=30, **extra):
    return {
        "_id": number,
        "_uuid": f"uuid-{number}",
        "_submission_time": "2023-10-26T10:00:00Z",
        "end": "2023-10-26T10:15:00Z",
        "enumerator_id": "E1",
        "age": age,
        **extra,
    }


class _Fetcher:
    """Kobo, holding these submissions; a test changes them between pulls."""

    def __init__(self, submissions):
        self.submissions = submissions

    def get_asset_submissions(self, **_):
        return [dict(submission) for submission in self.submissions]

    def get_asset_info(self, asset_uid):
        return None


@pytest.fixture
def rule(test_db, test_survey_config):
    rule = ValidationRule(
        survey_id=test_survey_config.survey_id,
        rule_name="Child",
        rule_data={
            "syntax": "xlsform",
            "check_id": "rule_child",
            "check_expression": "${age} < 18",
            "issue": "Under 18",
        },
        is_active=True,
    )
    test_db.add(rule)
    test_db.commit()
    return rule


@pytest.fixture
def kobo():
    return _Fetcher([_kobo(1), _kobo(2), _kobo(3)])


@pytest.fixture
def pull(test_db, test_survey_config, rule, kobo):
    def run():
        stats = ETLPipeline(test_db, kobo_fetcher=kobo).run_pipeline(
            str(test_survey_config.survey_id)
        )
        assert stats["errors"] == 0
        return stats

    return run


def _row(test_db, number):
    return test_db.query(SubmissionCurrent).filter(SubmissionCurrent._id == number).one()


def test_a_pull_of_unchanged_submissions_checks_none(pull):
    assert pull()["validated"] == 3

    for _ in range(2):
        stats = pull()
        assert stats["validated"] == 0
        assert stats["skipped"] == 3


def test_writes_here_do_not_make_the_checks_run_again(test_db, pull):
    """An AI review, a transcript or a reviewer's note moves updated_at, not what Kobo holds."""
    pull()
    submission = _row(test_db, 1)
    submission.reviewer_notes = "Called the household back"
    submission.llm_check_status = "success"
    submission.updated_at = datetime.utcnow() + timedelta(minutes=5)
    test_db.commit()

    assert pull()["validated"] == 0


def test_an_edit_in_kobo_is_checked_alone(test_db, pull, kobo):
    pull()
    kobo.submissions[1] = _kobo(2, age=12, **{"meta/deprecatedID": "uuid:uuid-2"})
    kobo.submissions[1]["_uuid"] = "uuid-2-edited"

    stats = pull()

    assert stats["validated"] == 1
    assert stats["validation_reasons"] == {"submission_edited": 1}
    assert [issue["check"] for issue in _row(test_db, 2).data_quality_issues] == ["rule_child"]
    # Kobo keeps the deprecatedID on the edited submission: nothing new next time
    assert pull()["validated"] == 0


def test_answers_changed_without_an_edit_are_checked(test_db, pull, kobo):
    pull()
    kobo.submissions[2] = _kobo(3, age=12)

    stats = pull()

    assert stats["validated"] == 1
    assert stats["validation_reasons"] == {"data_updated": 1}
    assert [issue["check"] for issue in _row(test_db, 3).data_quality_issues] == ["rule_child"]
    assert pull()["validated"] == 0


def test_a_validation_status_set_in_kobo_is_checked(test_db, pull, kobo):
    """It decides the submission's status, edited before or not."""
    edited = {"meta/deprecatedID": "uuid:uuid-0"}
    kobo.submissions[0] = _kobo(1, **edited)
    pull()
    approved = {"_validation_status": {"uid": "validation_status_approved", "label": "Approved"}}
    kobo.submissions[0] = _kobo(1, **edited, **approved)
    kobo.submissions[1] = _kobo(2, **approved)

    stats = pull()

    assert stats["validated"] == 2
    assert {_row(test_db, 1).qa_status, _row(test_db, 2).qa_status} == {"APPROVED"}
    assert pull()["validated"] == 0


def test_a_changed_setting_re_checks_every_submission(test_db, test_survey_config, pull, kobo):
    """Weekend days, office hours, the sampling frame...: any setting a check reads."""
    saturday = "2023-10-28"
    kobo.submissions = [_kobo(number, today=saturday) for number in (1, 2, 3)]

    def weekend_days(days):
        config = deepcopy(test_survey_config.config_data)
        config["quality_checks"] = {"flag_weekend": True, "weekend_days": days}
        test_survey_config.config_data = config
        test_db.commit()

    def on_weekend():
        return sum(
            any(issue["check"] == "interview_on_weekend" for issue in row.data_quality_issues)
            for row in test_db.query(SubmissionCurrent)
        )

    weekend_days([4])  # Friday
    pull()
    assert on_weekend() == 0

    weekend_days([5, 6])
    stats = pull()

    assert stats["validated"] == 3
    assert on_weekend() == 3
    assert pull()["validated"] == 0


def test_changed_checks_run_on_every_submission(test_db, pull, rule):
    pull()
    rule.rule_data = {**rule.rule_data, "check_expression": "${age} < 40"}
    test_db.commit()

    stats = pull()

    assert stats["validated"] == 3
    assert stats["validation_reasons"] == {"rules_changed": 3}
    assert all(row.data_quality_issues for row in test_db.query(SubmissionCurrent))
    assert pull()["validated"] == 0
