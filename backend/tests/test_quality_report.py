"""Tests for the reproducible survey data quality report (GET /api/surveys/{id}/report)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from database.models import Base, SubmissionCurrent, SurveyConfig, User, ValidationRule
from services.quality_report import build_quality_report_html
from tests.test_api_endpoints import (
    TEST_USER_ID,
    TestingSessionLocal,
    engine,
    override_current_user,
    override_get_db,
)


@pytest.fixture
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


def _create_survey(db, *, owner_id=TEST_USER_ID, name="Household Survey 2026"):
    if db.get(User, owner_id) is None:
        db.add(
            User(
                user_id=owner_id,
                email=f"{owner_id}@example.org",
                username=f"user_{str(owner_id)[:8]}",
                full_name="Test Owner",
                is_active=True,
            )
        )
        db.flush()
    survey = SurveyConfig(
        survey_id=uuid4(),
        survey_name=name,
        kobo_asset_id="aKoboProject123",
        user_id=owner_id,
        config_data={
            "core_identifiers": {
                "enumerator": "enumerator_id",
                "date_interview": "today",
                "start_time": "start",
                "end_time": "end",
            },
            "global_parameters": {
                "data_collection_start_date": "2026-10-01",
                "data_collection_end_date": "2026-10-31",
                "min_survey_duration_minutes": 10,
                "max_survey_duration_minutes": 90,
            },
            "quality_checks": {
                "flag_weekend": True,
                "weekend_days": [5, 6],
                "flag_office_hours": True,
                "office_hours_start": "07:00",
                "office_hours_end": "19:00",
                "flag_dk_percentage": True,
                "dk_percentage_threshold": 20,
                "flag_outliers": True,
                "outlier_variables": ["income"],
                "outlier_method": "iqr",
                "outlier_threshold": 3.0,
            },
        },
    )
    db.add(survey)
    db.commit()
    db.refresh(survey)
    return survey


def _add_submission(
    db,
    survey_id,
    kobo_id: int,
    *,
    enum_id: str = "enum_a",
    minutes: int = 25,
    day: int = 10,
    issues: list[dict] | None = None,
    status: str | None = None,
    dk_count: int = 0,
    dk_eligible: int = 10,
    rule_hash: str = "abc123def4567890",
):
    start = datetime(2026, 10, day, 9, 0, tzinfo=UTC)
    end = start + timedelta(minutes=minutes)
    sub = SubmissionCurrent(
        _id=kobo_id,
        survey_id=survey_id,
        _uuid=f"uuid-{kobo_id}",
        _submission_time=end,
        end=end,
        submission_data={
            "enumerator_id": enum_id,
            "today": f"2026-10-{day:02d}",
            "start": start.isoformat(),
            "end": end.isoformat(),
        },
        data_quality_issues=issues or [],
        kobo_validation_status=status,
        dk_count=dk_count,
        dk_eligible_count=dk_eligible,
        validation_rule_hash=rule_hash,
    )
    db.add(sub)
    return sub


def test_report_is_self_contained_complete_and_reproducible(client):
    with TestingSessionLocal() as db:
        survey = _create_survey(db)
        rule = ValidationRule(
            survey_id=survey.survey_id,
            rule_name="Income consistency",
            # As the app and MCP store a check (routers/validation_rules.py).
            rule_data={
                "syntax": "xlsform",
                "check_id": "rule_income",
                "check_expression": "${income} < 0 and ${hh_size} > 1",
                "issue": "Income cannot be negative",
                "variables_involved": ["income", "hh_size"],
            },
            is_active=True,
        )
        db.add(rule)
        _add_submission(
            db,
            survey.survey_id,
            1,
            enum_id="enum_a",
            minutes=4,
            day=5,
            issues=[{"check": "duration_too_short", "message": "Too short"}],
            status=None,
            dk_count=3,
            dk_eligible=10,
        )
        _add_submission(
            db,
            survey.survey_id,
            2,
            enum_id="enum_b",
            minutes=32,
            day=6,
            issues=[],
            status="Approved",
            dk_count=0,
            dk_eligible=10,
        )
        db.commit()
        survey_id = survey.survey_id

        # Reproducibility: identical inputs + timestamp produce byte-for-byte identical HTML.
        subs = (
            db.query(SubmissionCurrent)
            .filter(SubmissionCurrent.survey_id == survey_id)
            .order_by(SubmissionCurrent._id)
            .all()
        )
        rules = db.query(ValidationRule).filter(ValidationRule.survey_id == survey_id).all()
        fixed_time = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC)
        html_a = build_quality_report_html(
            survey=survey,
            submissions=subs,
            rules=rules,
            rule_hash="deadbeef01234567",
            generated_at=fixed_time,
        )
        html_b = build_quality_report_html(
            survey=survey,
            submissions=subs,
            rules=rules,
            rule_hash="deadbeef01234567",
            generated_at=fixed_time,
        )
        assert html_a == html_b

    response = client.get(f"/api/surveys/{survey_id}/report")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    body = response.text

    # Self-contained: no external stylesheets, fonts, or scripts.
    assert body.startswith("<!DOCTYPE html>")
    assert "<link " not in body
    assert "<script" not in body
    assert "@import" not in body
    assert "@media print" in body

    # Required sections and content.
    assert "Household Survey 2026" in body
    assert "aKoboProject123" in body
    assert "Validation rule hash" in body
    assert "Income consistency" in body
    # What a check tests, not only its message: someone else can run it again.
    assert "Income cannot be negative — ${income} &lt; 0 and ${hh_size} &gt; 1" in body
    assert "Interview too short" in body
    assert "enum_a" in body
    assert "enum_b" in body
    assert "Duration &amp; Don't-Know Distributions" in body
    assert "Methodology Appendix" in body


def test_report_handles_zero_flagged_and_escapes_html(client):
    with TestingSessionLocal() as db:
        survey = _create_survey(db, name='<script>alert("xss")</script> Clean Survey')
        _add_submission(
            db,
            survey.survey_id,
            10,
            enum_id="<b>enum</b>",
            minutes=20,
            issues=[],
            status="Approved",
        )
        db.commit()
        survey_id = survey.survey_id

    response = client.get(f"/api/surveys/{survey_id}/report")
    assert response.status_code == 200
    body = response.text
    assert "No submissions were flagged by any check in this period." in body
    assert "<script>alert" not in body
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in body
    assert "&lt;b&gt;enum&lt;/b&gt;" in body


def test_report_filters_by_date_range_and_enforces_permissions(client):
    other_owner = uuid4()
    with TestingSessionLocal() as db:
        owned = _create_survey(db, name="Date Filtered Survey")
        _add_submission(db, owned.survey_id, 1, enum_id="early_enum", day=2)
        _add_submission(db, owned.survey_id, 2, enum_id="late_enum", day=20)
        private = _create_survey(db, owner_id=other_owner, name="Private Survey")
        db.commit()
        owned_id, private_id = owned.survey_id, private.survey_id

    filtered = client.get(
        f"/api/surveys/{owned_id}/report",
        params={"start_date": "2026-10-15", "end_date": "2026-10-25", "download": "true"},
    )
    assert filtered.status_code == 200
    assert "attachment;" in filtered.headers["content-disposition"]
    assert "late_enum" in filtered.text
    assert "early_enum" not in filtered.text

    denied = client.get(f"/api/surveys/{private_id}/report")
    assert denied.status_code in (403, 404)


def test_report_includes_data_cleaning_log(client):
    from database.models import SubmissionHistory

    with TestingSessionLocal() as db:
        survey = _create_survey(db, name="Cleaned Survey")
        sub1 = _add_submission(
            db,
            survey.survey_id,
            101,
            enum_id="enum_a",
            issues=[{"check": "duration_too_short", "message": "Too short"}],
            status="Not Approved",
        )
        sub1.reviewer_notes = "Confirmed duplicate with enumerator"
        _add_submission(
            db,
            survey.survey_id,
            102,
            enum_id="enum_b",
            issues=[],
            status="Approved",
        )
        db.add(
            SubmissionHistory(
                survey_id=survey.survey_id,
                kobo_id=102,
                timestamp=datetime(2026, 10, 12, 14, 30, tzinfo=UTC),
                deprecated_uuid="old-uuid-102",
                data_delta=[
                    {
                        "op": "replace",
                        "path": "/hh/monthly_income",
                        "old": "950000",
                        "value": "95000",
                    },
                    {"op": "replace", "path": "/meta/instanceID", "old": "a", "value": "b"},
                ],
            )
        )
        db.commit()
        survey_id = survey.survey_id

    response = client.get(f"/api/surveys/{survey_id}/report")
    assert response.status_code == 200
    body = response.text
    assert "Data Cleaning Log" in body
    assert "hh/monthly_income" in body
    assert "950000" in body
    assert "95000" in body
    # Internal Kobo metadata patches are excluded from the cleaning log.
    assert "meta/instanceID" not in body
    # Rejected submission and reviewer note appear in the decisions table.
    assert "#101" in body
    assert "Confirmed duplicate with enumerator" in body
