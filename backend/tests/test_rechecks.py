"""
Re-checks without Kobo (services/rechecks.py): saving checks or settings
checks the submissions already in again, seconds later, with the pull's rule
and code, one run at a time and never beside a pull.
"""

from copy import deepcopy
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from database.models import (
    Base,
    Run,
    SubmissionCurrent,
    SurveyConfig,
    UpdateSchedule,
    ValidationRule,
)
from etl.pipeline import ETLPipeline
from services import rechecks
from services.runs import RECHECK, RunAlreadyActive, run_summary, start_pull
from tests.test_api_endpoints import (
    TEST_USER_ID,
    TestingSessionLocal,
    _ensure_test_user,
    engine,
    override_current_user,
    override_get_db,
)

SATURDAY = "2023-10-28"


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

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


@pytest.fixture
def db(client, monkeypatch):
    import services.database

    # The worker's own sessions (run_recheck, dispatch_due) on the test database.
    monkeypatch.setattr(services.database, "SessionLocal", TestingSessionLocal)
    session = TestingSessionLocal()
    _ensure_test_user(session)
    yield session
    session.close()


class _Kobo:
    def __init__(self, ages):
        self.ages = ages

    def get_asset_submissions(self, **_):
        return [
            {
                "_id": number,
                "_uuid": f"uuid-{number}",
                "_submission_time": f"{SATURDAY}T10:00:00Z",
                "end": f"{SATURDAY}T10:15:00Z",
                "today": SATURDAY,
                "enumerator_id": "E1",
                "age": age,
            }
            for number, age in enumerate(self.ages, start=1)
        ]

    def get_asset_info(self, asset_uid):
        return None


@pytest.fixture
def survey(db):
    """Three submissions pulled, aged 30, 12 and 15; automatic updates stopped."""
    survey = SurveyConfig(
        survey_id=uuid4(),
        survey_name="Household",
        kobo_asset_id="aHousehold",
        user_id=TEST_USER_ID,
        config_data={
            "core_identifiers": {"date_interview": "today", "enumerator": "enumerator_id"},
            "special_values": {"dk_value": -99, "dk_string_value": "dk"},
        },
    )
    db.add(survey)
    db.add(
        UpdateSchedule(
            survey_id=survey.survey_id,
            enabled=True,
            failures=2,
            pull_due=False,
            stopped_reason="kobo_auth",
        )
    )
    db.commit()
    stats = ETLPipeline(db, kobo_fetcher=_Kobo([30, 12, 15])).run_pipeline(str(survey.survey_id))
    assert stats["validated"] == 3
    return survey


def _flagged(db, check):
    db.expire_all()
    return sorted(
        row._id
        for row in db.query(SubmissionCurrent)
        if any(issue["check"] == check for issue in row.data_quality_issues or [])
    )


def _flagged_by(db, rule_id):
    db.expire_all()
    return sorted(
        row._id
        for row in db.query(SubmissionCurrent)
        if any(
            (issue.get("metadata") or {}).get("rule_id") == rule_id
            for issue in row.data_quality_issues or []
        )
    )


def _add_child_check(db, survey):
    db.add(
        ValidationRule(
            survey_id=survey.survey_id,
            rule_name="Child",
            rule_data={
                "syntax": "xlsform",
                "check_id": "child",
                "check_expression": "${age} < 18",
                "issue": "Under 18",
            },
            is_active=True,
        )
    )


def _due(db, survey):
    db.expire_all()
    schedule = db.get(UpdateSchedule, survey.survey_id)
    return rechecks._naive(schedule.recheck_at) if schedule else None


def _recheck(db, survey):
    """The re-check, run when it is due, as its task would."""
    return rechecks.recheck(db, survey.survey_id, _due(db, survey))


def test_a_saved_check_runs_on_the_submissions_already_in(client, db, survey, rechecks_sent):
    response = client.post(
        f"/api/surveys/{survey.survey_id}/rules",
        json={
            "rule_name": "Child",
            "rule_data": {"syntax": "xlsform", "check_expression": "${age} < 18", "issue": "x"},
        },
    )
    assert response.status_code == 201, response.text

    # Sent once the save is committed, to start when it is due; no pull planned.
    assert rechecks_sent.sent == [(str(survey.survey_id), rechecks.DEBOUNCE.total_seconds())]
    due = _due(db, survey)
    assert due is not None and due <= datetime.utcnow() + rechecks.DEBOUNCE
    assert not db.get(UpdateSchedule, survey.survey_id).pull_due

    # Updates from Kobo are stopped: the re-check needs none.
    assert _recheck(db, survey) == "rechecked"
    assert _flagged_by(db, response.json()["rule_id"]) == [2, 3]
    run = db.query(Run).filter(Run.kind == RECHECK).one()
    assert run.status == "finished" and run.started_by_user_id is None
    summary = run_summary(db, run)
    assert summary["recheck"] == {"total": 3, "processed": 3, "validated": 3, "needs_review": 2}
    assert _due(db, survey) is None


def test_a_changed_setting_is_applied_without_a_pull(client, db, survey):
    config = deepcopy(survey.config_data)
    config["quality_checks"] = {"flag_weekend": True, "weekend_days": [5, 6]}

    response = client.put(f"/api/surveys/{survey.survey_id}", json={"config_data": config})

    assert response.status_code == 200, response.text
    assert _recheck(db, survey) == "rechecked"
    assert _flagged(db, "interview_on_weekend") == [1, 2, 3]


def test_a_burst_of_saves_is_one_recheck(db, survey):
    now = datetime.utcnow()
    _add_child_check(db, survey)
    rechecks.request(db, survey, now)
    db.commit()
    rechecks.request(db, survey, now + timedelta(seconds=2))
    db.commit()

    # The first save's task wakes while the second's wait runs: it leaves it.
    assert rechecks.recheck(db, survey.survey_id, now + rechecks.DEBOUNCE) == "later"
    assert rechecks.recheck(db, survey.survey_id, now + timedelta(seconds=5)) == "rechecked"
    assert rechecks.recheck(db, survey.survey_id, now + timedelta(seconds=6)) == "nothing"
    assert db.query(Run).filter(Run.kind == RECHECK).count() == 1


def test_the_app_is_told_one_is_about_to_start(client, db, survey):
    """Nothing runs yet, but the app should keep reading: its findings are seconds away."""
    assert client.get("/api/activity").json()["active"] is False
    rechecks.request(db, survey)
    db.commit()
    assert client.get("/api/activity").json()["active"] is True
    due = _due(db, survey)
    # Its task was lost: beat, every minute, sends it again once overdue.
    resent = due + rechecks.OVERDUE + timedelta(seconds=60)
    assert rechecks.starting(db, [survey.survey_id], resent)
    assert not rechecks.starting(db, [survey.survey_id], due + timedelta(minutes=5))


def test_only_what_is_out_of_date_is_checked(db, survey):
    _add_child_check(db, survey)
    rechecks.request(db, survey)
    db.commit()
    assert _recheck(db, survey) == "rechecked"

    # Saved again, nothing the checks read changed: nothing to do, no run to show.
    rechecks.request(db, survey)
    db.commit()
    assert _recheck(db, survey) == "up_to_date"
    assert db.query(Run).filter(Run.kind == RECHECK).count() == 1
    assert _due(db, survey) is None


def test_the_ai_reviews_findings_stay(db, survey):
    row = db.get(SubmissionCurrent, (survey.survey_id, 1))
    ai_finding = {
        "check": "qual_relevance",
        "field": "comments",
        "value": "n/a",
        "message": "Off topic",
        "metadata": {"source": "llm_qualitative_v1"},
    }
    row.data_quality_issues = [*(row.data_quality_issues or []), ai_finding]
    _add_child_check(db, survey)
    rechecks.request(db, survey)
    db.commit()

    assert _recheck(db, survey) == "rechecked"

    db.expire_all()
    assert ai_finding in db.get(SubmissionCurrent, (survey.survey_id, 1)).data_quality_issues


def test_never_beside_a_pull(db, survey, rechecks_sent):
    pull = start_pull(db, survey, None)
    _add_child_check(db, survey)
    rechecks.request(db, survey)
    db.commit()

    assert _recheck(db, survey) == "busy"
    assert _due(db, survey) is not None  # still due

    # The pull ends: the re-check due meanwhile is sent.
    pull.status = "background"
    db.commit()
    rechecks_sent.sent.clear()
    rechecks.after_run(db, survey.survey_id)
    assert rechecks_sent.surveys == [str(survey.survey_id)]
    assert _recheck(db, survey) == "rechecked"


def test_a_pull_waits_for_a_running_recheck(db, survey):
    db.add(Run(survey_id=survey.survey_id, kind=RECHECK, status="running", stats={}))
    db.commit()

    with pytest.raises(RunAlreadyActive, match="being checked again"):
        start_pull(db, survey, None)


def test_beat_sends_a_recheck_whose_task_was_lost(db, survey, rechecks_sent):
    _add_child_check(db, survey)
    rechecks.request(db, survey, datetime.utcnow() - timedelta(minutes=5))
    db.commit()
    rechecks_sent.sent.clear()

    assert rechecks.dispatch_due() == 1
    assert rechecks_sent.surveys == [str(survey.survey_id)]
    assert rechecks.run_recheck(survey.survey_id) == "rechecked"
    assert rechecks.dispatch_due() == 0


def test_a_recheck_can_be_stopped(db, survey, monkeypatch):
    import services.runs

    monkeypatch.setattr(rechecks, "_PROGRESS_EVERY", 1)
    monkeypatch.setattr(services.runs, "stop_requested", lambda db, run_id: True)
    _add_child_check(db, survey)
    rechecks.request(db, survey)
    db.commit()

    assert _recheck(db, survey) == "stopped"
    run = db.query(Run).filter(Run.kind == RECHECK).one()
    assert run.status == "stopped" and run.stats["processed"] == 1
    # Stopping is not failing: not tried again.
    assert _due(db, survey) is None
    assert db.get(UpdateSchedule, survey.survey_id).recheck_failures == 0


# --- When one fails ------------------------------------------------------------------


def _broken(*_args, **_kwargs):
    raise RuntimeError("the database went away")


def _runs(db):
    db.expire_all()
    return db.query(Run).filter(Run.kind == RECHECK).order_by(Run.created_at).all()


def _minutes_from(start, due):
    return round((due - start).total_seconds() / 60)


def test_a_failed_recheck_is_tried_again_after_a_wait(db, survey, monkeypatch):
    _add_child_check(db, survey)
    rechecks.request(db, survey)
    db.commit()

    with monkeypatch.context() as patched:
        patched.setattr(rechecks, "_check", _broken)
        started = datetime.utcnow()
        assert _recheck(db, survey) == "failed"

    (failed,) = _runs(db)
    assert failed.status == "failed"
    assert failed.error == ("The re-check failed: the database went away Next try in 5 minutes.")
    due = _due(db, survey)
    assert _minutes_from(started, due) == 5
    assert rechecks.recheck(db, survey.survey_id, due - timedelta(minutes=1)) == "later"

    assert rechecks.recheck(db, survey.survey_id, due) == "rechecked"
    assert _flagged_by(db, str(db.query(ValidationRule).one().rule_id)) == [2, 3]
    assert db.get(UpdateSchedule, survey.survey_id).recheck_failures == 0


def test_it_waits_longer_after_each_failure_then_stops(db, survey, monkeypatch):
    _add_child_check(db, survey)
    rechecks.request(db, survey)
    db.commit()

    with monkeypatch.context() as patched:
        patched.setattr(rechecks, "_check", _broken)
        waits = []
        for _ in rechecks.RETRY_AFTER:
            started = datetime.utcnow()
            assert _recheck(db, survey) == "failed"
            waits.append(_minutes_from(started, _due(db, survey)))
        assert waits == [5, 30, 60, 60]

        # One more: left failed, saying why, and no longer due.
        assert _recheck(db, survey) == "failed"
        assert _due(db, survey) is None
        assert _runs(db)[-1].error.endswith(
            "Not tried again after 5 failures in a row: the next change to the checks, "
            "or the next update from Kobo, checks the rest."
        )

    # The next save starts afresh.
    rechecks.request(db, survey)
    db.commit()
    assert db.get(UpdateSchedule, survey.survey_id).recheck_failures == 0
    assert _recheck(db, survey) == "rechecked"


def test_a_failure_before_checking_shows_and_waits_too(db, survey, monkeypatch, rechecks_sent):
    import etl.checking

    monkeypatch.setattr(etl.checking.SubmissionChecks, "__init__", _broken)
    _add_child_check(db, survey)
    rechecks.request(db, survey, datetime.utcnow() - timedelta(minutes=2))
    db.commit()

    assert _recheck(db, survey) == "failed"

    (failed,) = _runs(db)
    assert failed.status == "failed" and "Next try in 5 minutes" in failed.error
    # Due in five minutes, not overdue: beat does not send it every minute meanwhile.
    rechecks_sent.sent.clear()
    assert rechecks.dispatch_due() == 0


def test_a_save_meanwhile_goes_first(db, survey, monkeypatch):
    _add_child_check(db, survey)
    rechecks.request(db, survey)
    db.commit()

    def save_then_break(db, run, survey_id, ids, checks):
        rechecks.request(db, db.get(SurveyConfig, survey_id))
        db.commit()
        raise RuntimeError("the database went away")

    monkeypatch.setattr(rechecks, "_check", save_then_break)
    saved = datetime.utcnow()
    assert _recheck(db, survey) == "failed"

    assert _runs(db)[0].error.endswith("A change saved meanwhile is checked first.")
    assert _due(db, survey) <= saved + timedelta(seconds=5)
    assert db.get(UpdateSchedule, survey.survey_id).recheck_failures == 0


def _lost(db, survey, **stats):
    long_ago = datetime.utcnow() - timedelta(hours=1)
    db.add(
        Run(
            survey_id=survey.survey_id,
            kind=RECHECK,
            status="running",
            stage="checking",
            started_at=long_ago,
            stats={"heartbeat": long_ago.isoformat(), **stats},
        )
    )
    db.commit()


def test_a_recheck_that_lost_its_worker_is_tried_again(db, survey):
    from services.runs import sweep_runs

    _lost(db, survey)
    now = datetime.utcnow()

    assert sweep_runs(db, now)["failed"] == 1

    (failed,) = _runs(db)
    assert failed.status == "failed"
    assert failed.error == ("The re-check stopped without finishing. Next try in 5 minutes.")
    assert _due(db, survey) == now + timedelta(minutes=5)


def test_a_stopped_recheck_that_lost_its_worker_is_not(db, survey):
    from services.runs import sweep_runs

    _lost(db, survey, stop_requested=True)

    assert sweep_runs(db)["failed"] == 1
    assert _due(db, survey) is None
