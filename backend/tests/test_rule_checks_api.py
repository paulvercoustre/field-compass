"""HTTP tests for formula checks: save with validation, validate, preview, permissions."""

from copy import deepcopy
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from database.models import Base, SubmissionCurrent, SurveyAccess, SurveyConfig, User
from tests.market_actors_form import BASE, MARKET_ACTORS
from tests.test_api_endpoints import (
    TEST_USER_ID,
    TestingSessionLocal,
    _ensure_test_user,
    engine,
    override_current_user,
    override_get_db,
)

CONFIG = {
    "core_identifiers": {"uuid": "_uuid", "enumerator": "enumerator_id"},
    "special_values": {"dk_value": [-99], "dk_string_value": ["dont_know"]},
    "kobo_tool": MARKET_ACTORS,
}
FORMULA = "${sampling_category} = 'processor' and not(selected(${activities}, 'distil'))"


@pytest.fixture(scope="function")
def client():
    Base.metadata.create_all(bind=engine)
    from main import app
    from services.auth import get_current_active_user
    from services.database import get_db

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_active_user] = override_current_user
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def _survey(level: str = "owner") -> str:
    """A market-actors survey the test user owns, or holds `level` access to."""
    with TestingSessionLocal() as db:
        _ensure_test_user(db)
        owner_id = TEST_USER_ID
        if level != "owner":
            owner_id = uuid4()
            db.add(
                User(
                    user_id=owner_id,
                    email=f"{owner_id}@example.invalid",
                    username=str(owner_id),
                    password_hash="not-a-real-hash",
                    is_active=True,
                )
            )
        survey = SurveyConfig(
            survey_id=uuid4(),
            survey_name="Market actors",
            kobo_asset_id="aMarketActors0000001",
            user_id=owner_id,
            config_data=CONFIG,
        )
        db.add(survey)
        db.flush()
        if level != "owner":
            db.add(
                SurveyAccess(
                    survey_id=survey.survey_id, user_id=TEST_USER_ID, permission_level=level
                )
            )
        db.commit()
        return str(survey.survey_id)


def _submissions(survey_id: str, *answers: dict) -> None:
    with TestingSessionLocal() as db:
        for index, data in enumerate(answers, start=1):
            db.add(
                SubmissionCurrent(
                    _id=index,
                    survey_id=UUID(survey_id),
                    _uuid=str(uuid4()),
                    _submission_time=datetime(2026, 12, 1) + timedelta(hours=index),
                    end=datetime(2026, 12, 1) + timedelta(hours=index),
                    submission_data=data,
                    qa_status="PENDING_APPROVAL",
                )
            )
        db.commit()


def _create(client, survey_id, formula=FORMULA, message="Not a distiller", name="Processor"):
    return client.post(
        f"/api/surveys/{survey_id}/rules",
        json={
            "rule_name": name,
            "rule_data": {"syntax": "xlsform", "check_expression": formula, "issue": message},
        },
    )


class TestSaving:
    def test_a_valid_check_is_saved_in_full(self, client):
        survey_id = _survey()
        response = _create(client, survey_id)
        assert response.status_code == 201, response.text
        body = response.json()
        data = body["rule_data"]
        assert data["syntax"] == "xlsform"
        assert data["check_id"] == f"rule_{UUID(body['rule_id']).hex[:8]}"
        assert data["source"] == "manual"
        assert data["created_by"] == str(TEST_USER_ID)
        assert data["variables_involved"] == ["sampling_category", "activities"]
        assert body["warnings"] == []

    def test_a_check_with_errors_is_refused_with_the_report(self, client):
        survey_id = _survey()
        response = _create(client, survey_id, formula="selected(${activities}, 'distill')")
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["ok"] is False
        assert "Did you mean 'distil'?" in detail["errors"][0]["message"]
        assert client.get(f"/api/surveys/{survey_id}/rules").json() == []

    def test_warnings_come_back_with_the_saved_check(self, client):
        survey_id = _survey()
        response = _create(client, survey_id, formula="${activities} = 'grow'")
        assert response.status_code == 201
        assert "selected(${activities}, 'grow')" in response.json()["warnings"][0]["message"]

    def test_a_rename_keeps_the_check_id(self, client):
        survey_id = _survey()
        created = _create(client, survey_id).json()
        response = client.put(
            f"/api/surveys/{survey_id}/rules/{created['rule_id']}",
            json={
                "rule_name": "Renamed",
                "rule_data": {
                    "syntax": "xlsform",
                    "check_expression": FORMULA,
                    "issue": "Changed",
                    "check_id": "renamed",
                },
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["rule_data"]["check_id"] == created["rule_data"]["check_id"]
        assert response.json()["rule_data"]["issue"] == "Changed"

    def test_an_update_with_errors_changes_nothing(self, client):
        survey_id = _survey()
        created = _create(client, survey_id).json()
        response = client.put(
            f"/api/surveys/{survey_id}/rules/{created['rule_id']}",
            json={"rule_data": {"syntax": "xlsform", "check_expression": "${nope} > 1"}},
        )
        assert response.status_code == 422
        saved = client.get(f"/api/surveys/{survey_id}/rules/{created['rule_id']}").json()
        assert saved["rule_data"]["check_expression"] == FORMULA

    def test_older_expression_rules_still_save(self, client):
        survey_id = _survey()
        response = client.post(
            f"/api/surveys/{survey_id}/rules",
            json={
                "rule_name": "Legacy",
                "rule_data": {
                    "check_id": "legacy",
                    "issue": "too old",
                    "check_expression": "years_active > 60",
                    "variables_involved": ["years_active"],
                    "roster_name": None,
                },
            },
        )
        assert response.status_code == 201
        assert response.json()["rule_data"]["check_id"] == "legacy"

    def test_duplicate_names_are_refused(self, client):
        survey_id = _survey()
        assert _create(client, survey_id).status_code == 201
        assert _create(client, survey_id).status_code == 400


class TestPermissions:
    def test_editors_write_checks(self, client):
        survey_id = _survey("editor")
        created = _create(client, survey_id)
        assert created.status_code == 201, created.text
        rule_id = created.json()["rule_id"]
        toggled = client.put(f"/api/surveys/{survey_id}/rules/{rule_id}", json={"is_active": False})
        assert toggled.status_code == 200
        assert client.delete(f"/api/surveys/{survey_id}/rules/{rule_id}").status_code == 200

    def test_viewers_read_and_validate_but_do_not_write(self, client):
        survey_id = _survey("viewer")
        assert _create(client, survey_id).status_code == 403
        assert client.get(f"/api/surveys/{survey_id}/rules").status_code == 200
        validate = client.post(
            f"/api/surveys/{survey_id}/rules/validate", json={"formula": FORMULA}
        )
        assert validate.status_code == 200
        preview = client.post(f"/api/surveys/{survey_id}/rules/preview", json={"formula": FORMULA})
        assert preview.status_code == 403

    def test_strangers_see_nothing(self, client):
        with TestingSessionLocal() as db:
            _ensure_test_user(db)
        survey_id = _survey("viewer")
        with TestingSessionLocal() as db:
            db.query(SurveyAccess).delete()
            db.commit()
        assert client.post(
            f"/api/surveys/{survey_id}/rules/validate", json={"formula": FORMULA}
        ).status_code in (403, 404)


class TestValidateAndPreview:
    def test_validate_reports_errors_and_references(self, client):
        survey_id = _survey()
        body = client.post(
            f"/api/surveys/{survey_id}/rules/validate",
            json={"formula": "${revenue_2026} > ${revenue_2027}", "message": "${revenue_2025}"},
        ).json()
        assert body["ok"] is False
        assert body["references"] == ["revenue_2026", "revenue_2027", "revenue_2025"]
        assert "Did you mean `${revenue_2026}`?" in body["errors"][0]["message"]

    def test_preview_counts_and_shows_examples(self, client):
        survey_id = _survey()
        _submissions(
            survey_id,
            BASE,
            {**BASE, "activities": "grow trade"},
            {**BASE, "activities": "trade"},
            {key: value for key, value in BASE.items() if key != "activities"},
            {**BASE, "sampling_category": "grower", "activities": "grow"},
        )
        body = client.post(
            f"/api/surveys/{survey_id}/rules/preview",
            json={"formula": FORMULA, "message": "Sampled as a processor but does: ${activities}"},
        ).json()
        assert body["report"]["ok"] is True
        assert body["submissions"] == 5
        assert body["flagged"] == 2
        assert body["could_not_tell"] == 1
        assert [example["submission_id"] for example in body["examples"]] == [3, 2]
        assert body["examples"][0]["message"] == "Sampled as a processor but does: trade"
        assert body["examples"][0]["values"] == {
            "sampling_category": "processor",
            "activities": "trade",
        }

    def test_preview_of_an_invalid_check_returns_only_the_report(self, client):
        survey_id = _survey()
        body = client.post(
            f"/api/surveys/{survey_id}/rules/preview", json={"formula": "${nope} > 1"}
        ).json()
        assert body["report"]["ok"] is False
        assert body["submissions"] == 0 and body["examples"] == []


def test_preview_can_redact_free_text(test_db, test_survey_config):
    from rules.preview import preview_check

    test_survey_config.config_data = {**test_survey_config.config_data, **CONFIG}
    test_db.add(
        SubmissionCurrent(
            _id=1,
            survey_id=test_survey_config.survey_id,
            _uuid="u1",
            _submission_time=datetime(2026, 12, 1),
            end=datetime(2026, 12, 1),
            submission_data={**BASE, "value_addition": "Sold to Mr Example in Kabul"},
            qa_status="PENDING_APPROVAL",
        )
    )
    test_db.commit()
    rule = {
        "check_expression": "string-length(${value_addition}) > 5 and ${revenue_2026} > 0",
        "issue": "Says: ${value_addition} (${revenue_2026} AFN)",
    }
    shown = preview_check(test_db, test_survey_config, rule)
    redacted = preview_check(test_db, test_survey_config, rule, redact_text=True)
    assert shown["examples"][0]["values"]["value_addition"] == "Sold to Mr Example in Kabul"
    example = redacted["examples"][0]
    assert example["values"] == {
        "value_addition": "(text, 27 characters)",
        "revenue_2026": "4000000",
    }
    assert example["message"] == "Says: (text, 27 characters) (4,000,000 AFN)"


@pytest.mark.parametrize("redact_text", [False, True])
def test_preview_shows_a_choice_as_its_label(test_db, test_survey_config, redact_text):
    from rules.preview import preview_check

    form = deepcopy(MARKET_ACTORS)
    for choice in form["choices"]:
        if choice["list_name"] == "sampling_category":
            choice["label::English (en)"] = f"A {choice['name']}"
    test_survey_config.config_data = {**test_survey_config.config_data, **CONFIG, "kobo_tool": form}
    test_db.add(
        SubmissionCurrent(
            _id=1,
            survey_id=test_survey_config.survey_id,
            _uuid="u1",
            _submission_time=datetime(2026, 12, 1),
            end=datetime(2026, 12, 1),
            submission_data={**BASE, "sampling_category": "trader"},
            qa_status="PENDING_APPROVAL",
        )
    )
    test_db.commit()
    rule = {
        "check_expression": "${sampling_category} = 'trader'",
        "issue": "Sampled as: ${sampling_category}",
    }
    example = preview_check(test_db, test_survey_config, rule, redact_text=redact_text)["examples"][
        0
    ]
    assert example["message"] == "Sampled as: A trader"
    assert example["values"] == {"sampling_category": "trader"}


def test_preview_redacts_calculated_interpolations_on_unsafe_answers_and_entries_suffix(
    test_db, test_survey_config
):
    from rules.preview import preview_check

    test_survey_config.config_data = {**test_survey_config.config_data, **CONFIG}
    test_db.add(
        SubmissionCurrent(
            _id=1,
            survey_id=test_survey_config.survey_id,
            _uuid="u1",
            _submission_time=datetime(2026, 12, 1),
            end=datetime(2026, 12, 1),
            submission_data={
                **BASE,
                "backcheck_phone": "0799123456",
                "value_addition": "We saw 3 entries",
                "buyers": [{"buyers/buyer_kind": "trader", "buyers/buyer_share_pct": "100"}],
            },
            qa_status="PENDING_APPROVAL",
        )
    )
    test_db.commit()
    rule = {
        "check_expression": "${revenue_2026} > 0 and count(${buyers}) > 0",
        "issue": (
            "Phone {number(${backcheck_phone})}; "
            "leak {if(contains(${value_addition}, 'saw'), 'SAW', 'NO')}; "
            "note ${value_addition}; "
            "rev {${revenue_2026} div 1000}k"
        ),
    }
    redacted = preview_check(test_db, test_survey_config, rule, redact_text=True)
    ex = redacted["examples"][0]
    assert "799" not in ex["message"] and "SAW" not in ex["message"]
    assert "We saw 3 entries" not in ex["message"]
    assert ex["message"] == (
        "Phone (redacted); leak (redacted); note (text, 16 characters); rev 4,000k"
    )
    assert ex["values"]["value_addition"] == "(text, 16 characters)"
    assert ex["values"]["buyers"] == "1 entries"


def test_malformed_types_deep_formulas_and_syntax_downgrades_return_422(client):
    survey_id = _survey()
    deep = client.post(
        f"/api/surveys/{survey_id}/rules/validate",
        json={"formula": "1+" * 1000 + "1"},
    )
    assert deep.status_code == 200 and deep.json()["ok"] is False

    bad_issue = client.post(
        f"/api/surveys/{survey_id}/rules",
        json={
            "rule_name": "Bad types",
            "rule_data": {"syntax": "xlsform", "check_expression": FORMULA, "issue": 123},
        },
    )
    assert bad_issue.status_code == 422

    bad_roster = client.post(
        f"/api/surveys/{survey_id}/rules",
        json={
            "rule_name": "Bad roster",
            "rule_data": {
                "syntax": "xlsform",
                "check_expression": FORMULA,
                "roster_name": ["buyers"],
            },
        },
    )
    assert bad_roster.status_code == 422

    created = _create(client, survey_id).json()
    downgrade = client.put(
        f"/api/surveys/{survey_id}/rules/{created['rule_id']}",
        json={"rule_data": {"check_expression": "sampling_category == 'processor'"}},
    )
    assert downgrade.status_code == 422
    saved = client.get(f"/api/surveys/{survey_id}/rules/{created['rule_id']}").json()
    assert saved["rule_data"]["syntax"] == "xlsform"
