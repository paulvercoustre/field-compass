"""How many submissions need review in each survey, for the welcome page."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from database.models import SubmissionCurrent, SurveyConfig, User
from services.review_queue import NEEDS_REVIEW, review_state
from tests.test_api_endpoints import (  # noqa: F401 -- fixtures
    TestingSessionLocal,
    client,
    test_survey,
)

ISSUE = [{"rule_id": "r", "message": "m"}]


def _add(db, survey_id, number, issues, status):
    now = datetime.now(UTC)
    row = SubmissionCurrent(
        _id=number,
        survey_id=survey_id,
        _uuid=str(uuid4()),
        _submission_time=now,
        end=now,
        submission_data={},
        data_quality_issues=issues,
        kobo_validation_status=status,
    )
    db.add(row)
    return row


def test_counts_what_the_review_queue_calls_needs_review(client, test_survey):  # noqa: F811
    survey_id = UUID(test_survey["survey_id"])
    cases = [
        (ISSUE, None),
        (ISSUE, ""),
        (ISSUE, "  "),
        (ISSUE, "validation_status_approved"),
        ([], None),
        (None, None),
    ]
    with TestingSessionLocal() as db:
        rows = [_add(db, survey_id, n, *case) for n, case in enumerate(cases, 1)]
        db.commit()
        expected = sum(review_state(r) == NEEDS_REVIEW for r in rows)
    assert expected == 3
    assert client.get("/api/surveys/to-review").json() == {str(survey_id): expected}


def test_says_nothing_about_a_survey_the_user_cannot_open(client):  # noqa: F811
    with TestingSessionLocal() as db:
        other = User(email=f"{uuid4()}@example.org", username=str(uuid4()), password_hash="x")
        db.add(other)
        db.flush()
        survey = SurveyConfig(
            user_id=other.user_id, survey_name="Theirs", kobo_asset_id="a", config_data={}
        )
        db.add(survey)
        db.flush()
        _add(db, survey.survey_id, 1, ISSUE, None)
        db.commit()
    assert client.get("/api/surveys/to-review").json() == {}
