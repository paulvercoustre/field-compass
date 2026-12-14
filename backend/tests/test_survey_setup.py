"""The first-run steps: how far a survey is through its setup."""

from uuid import UUID

from database.models import User, ValidationRule
from tests.test_api_endpoints import (  # noqa: F401 -- fixture
    TEST_USER_ID,
    TestingSessionLocal,
    client,
)
from tests.test_review_queue_api import _add


def _survey(client, config_data=None, name="Setup"):  # noqa: F811
    response = client.post(
        "/api/surveys",
        json={
            "survey_name": name,
            "kobo_asset_id": "asset_setup",
            "config_data": config_data or {},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["survey_id"]


def _setup(client, survey_id):  # noqa: F811
    response = client.get(f"/api/surveys/{survey_id}/setup")
    assert response.status_code == 200, response.text
    return response.json()


def test_a_new_survey_has_every_step_ahead(client):  # noqa: F811
    survey_id = _survey(client)
    assert _setup(client, survey_id) == {
        "kobo_connected": False,
        "has_submissions": False,
        "checks_on": False,
        "decided": False,
        "automatic_checks": None,
    }


def test_each_step_counts_once_it_happens(client):  # noqa: F811
    survey_id = _survey(client)
    with TestingSessionLocal() as db:
        user = db.query(User).filter(User.user_id == TEST_USER_ID).one()
        user.kobo_api_token_encrypted = "sealed"
        db.commit()
    _add(survey_id, {})
    assert _setup(client, survey_id) == {
        "kobo_connected": True,
        "has_submissions": True,
        "checks_on": False,
        "decided": False,
        "automatic_checks": None,
    }

    with TestingSessionLocal() as db:
        db.add(
            ValidationRule(
                survey_id=UUID(survey_id),
                rule_name="Too old",
                rule_data={"check_expression": "age > 90"},
                is_active=True,
            )
        )
        db.commit()
    _add(survey_id, {}, validation="Approved")
    setup = _setup(client, survey_id)
    assert setup["checks_on"] and setup["decided"]


def test_a_built_in_check_counts_and_a_rule_turned_off_does_not(client):  # noqa: F811
    on = _survey(client, {"quality_checks": {"flag_weekend": True}})
    assert _setup(client, on)["checks_on"] is True
    off = _survey(client, name="Off")
    with TestingSessionLocal() as db:
        db.add(
            ValidationRule(
                survey_id=UUID(off),
                rule_name="Off",
                rule_data={"check_expression": "age > 90"},
                is_active=False,
            )
        )
        db.commit()
    assert _setup(client, off)["checks_on"] is False
