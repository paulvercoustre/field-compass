"""
Automatic updates from Kobo (services/kobo_updates.py): when each survey is
read, one update at a time, whose key, what happens when Kobo says no, and
what AI work an automatic pull leaves for a refresh (services/automatic_work.py).
"""

from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from database.models import (
    Base,
    Notification,
    Run,
    SubmissionCurrent,
    SurveyConfig,
    UpdateSchedule,
    User,
)
from etl.data_merger import merge_submission, parse_kobo_submission
from etl.kobo_fetcher import KoboFetcher, KoboFetchError
from etl.pipeline import ETLPipeline, PipelineTasks
from services import automatic_work, kobo_updates, pull_worker
from services.runs import sweep_runs
from tests.test_api_endpoints import (
    TEST_USER_ID,
    TestingSessionLocal,
    _ensure_test_user,
    engine,
    override_current_user,
    override_get_db,
)

NOW = datetime(2026, 12, 12, 9, 0)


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

    # The worker's own sessions (run_update, execute_pull) on the test database.
    monkeypatch.setattr(services.database, "SessionLocal", TestingSessionLocal)
    monkeypatch.setenv("AUTO_UPDATES_ENABLED", "true")
    session = TestingSessionLocal()
    yield session
    session.close()


@pytest.fixture
def owner(db):
    return _ensure_test_user(db)


def _survey(db, *, owner_id=TEST_USER_ID, **schedule_fields):
    survey = SurveyConfig(
        survey_id=uuid4(),
        survey_name=f"Household {uuid4().hex[:6]}",
        kobo_asset_id="aHousehold",
        user_id=owner_id,
        config_data={"special_values": {"dk_value": -99, "dk_string_value": "dk"}},
    )
    db.add(survey)
    db.flush()
    fields = {
        "enabled": True,
        "failures": 0,
        "pull_due": False,
        "next_at": NOW - timedelta(minutes=1),
        "last_new_at": NOW,
        **schedule_fields,
    }
    db.add(UpdateSchedule(survey_id=survey.survey_id, **fields))
    db.commit()
    return survey


def _schedule(db, survey) -> UpdateSchedule:
    db.expire_all()
    schedule = db.get(UpdateSchedule, survey.survey_id)
    assert schedule is not None
    return schedule


class _Task:
    def __init__(self):
        self.sent = []

    def apply_async(self, args=None, kwargs=None, task_id=None):
        self.sent.append(args or kwargs)
        return SimpleNamespace(id=task_id or "task")


# --- How often ----------------------------------------------------------------------


class TestPace:
    def test_hourly_while_data_comes_in_then_less(self):
        schedule = UpdateSchedule(last_new_at=NOW - timedelta(days=1))
        assert kobo_updates.pace(schedule, NOW) == kobo_updates.ACTIVE
        assert (
            timedelta(hours=1)
            <= kobo_updates.plan_next(schedule, NOW) - NOW
            <= timedelta(minutes=65)
        )

        schedule.last_new_at = NOW - timedelta(days=10)
        assert kobo_updates.pace(schedule, NOW) == kobo_updates.QUIET
        assert kobo_updates.plan_next(schedule, NOW) - NOW <= timedelta(minutes=65)

        schedule.last_new_at = NOW - timedelta(days=40)
        assert kobo_updates.pace(schedule, NOW) == kobo_updates.DORMANT
        assert kobo_updates.plan_next(schedule, NOW) - NOW >= timedelta(days=1)

    def test_a_slow_pull_is_read_less_often(self):
        schedule = UpdateSchedule(last_new_at=NOW)
        # Ten minutes a pull: not more than a twelfth of the time.
        assert kobo_updates.plan_next(schedule, NOW, 600) - NOW >= timedelta(hours=2)

    def test_retries_wait_longer_each_time_up_to_a_day(self):
        delays = [kobo_updates.retry_delay(n) for n in (1, 2, 3, 6, 12)]
        assert delays == [
            timedelta(hours=1),
            timedelta(hours=2),
            timedelta(hours=4),
            timedelta(days=1),
            timedelta(days=1),
        ]

    def test_a_quiet_survey_is_read_in_full_once_a_day(self):
        quiet = UpdateSchedule(
            last_new_at=NOW - timedelta(days=5), pulled_at=NOW - timedelta(hours=2), kobo_count=3
        )
        assert not kobo_updates._needs_full_pull(quiet, NOW)
        quiet.pulled_at = NOW - timedelta(hours=25)
        assert kobo_updates._needs_full_pull(quiet, NOW)
        quiet.pulled_at, quiet.pull_due = NOW, True
        assert kobo_updates._needs_full_pull(quiet, NOW)

    def test_a_dormant_survey_is_read_in_full_at_its_daily_look(self):
        dormant = UpdateSchedule(
            last_new_at=NOW - timedelta(days=40), pulled_at=NOW - timedelta(hours=2), kobo_count=3
        )
        assert not kobo_updates._needs_full_pull(dormant, NOW)
        dormant.pulled_at = NOW - timedelta(days=1, minutes=3)  # at its last daily look
        assert kobo_updates._needs_full_pull(dormant, NOW)


# --- One at a time --------------------------------------------------------------------


class TestClaiming:
    def test_the_most_overdue_first_and_one_at_a_time(self, db, owner):
        later = _survey(db, next_at=NOW - timedelta(minutes=1))
        first = _survey(db, next_at=NOW - timedelta(minutes=30))
        assert kobo_updates.claim_next(db, NOW) == first.survey_id
        # Still under way: nothing else is handed out, by this beat or a second one.
        assert kobo_updates.claim_next(db, NOW) is None
        schedule = _schedule(db, first)
        assert schedule.failures == 1 and schedule.next_at == NOW + timedelta(hours=1)

        # A claim whose task never ran lapses.
        assert kobo_updates.claim_next(db, NOW + timedelta(minutes=16)) == later.survey_id

    def test_an_automatic_pull_under_way_holds_the_rest(self, db, owner):
        busy = _survey(db)
        _survey(db)
        db.add(Run(survey_id=busy.survey_id, kind="pull", automatic=True, status="running"))
        db.commit()
        assert kobo_updates.claim_next(db, NOW) is None

    def test_off_stopped_and_unlinked_surveys_are_left(self, db, owner):
        _survey(db, enabled=False)
        _survey(db, stopped_reason=kobo_updates.NO_KEY)
        _survey(db, next_at=None)
        unlinked = _survey(db)
        unlinked.kobo_asset_id = None
        _survey(db, next_at=NOW + timedelta(minutes=5))
        db.commit()
        assert kobo_updates.claim_next(db, NOW) is None

    def test_off_on_the_server_nothing_is_handed_out(self, db, owner, monkeypatch):
        _survey(db)
        monkeypatch.setenv("AUTO_UPDATES_ENABLED", "false")
        task = _Task()
        assert kobo_updates.dispatch_next(task=task, now=NOW) is None
        assert task.sent == []

    def test_dispatch_sends_the_claimed_survey(self, db, owner):
        survey = _survey(db)
        task = _Task()
        assert kobo_updates.dispatch_next(task=task, now=NOW) == survey.survey_id
        assert task.sent == [[str(survey.survey_id)]]


# --- One update -------------------------------------------------------------------------


class _Fetcher:
    marker: object = (3, 103)
    made_with: dict = {}

    def __init__(self, api_token, api_url):
        type(self).made_with = {"api_token": api_token, "api_url": api_url}

    def submission_marker(self, asset_uid):
        if isinstance(self.marker, Exception):
            raise self.marker
        return self.marker


class _Pipeline:
    outcome: object = None
    made_with: dict = {}

    def __init__(self, db, **kwargs):
        type(self).made_with = kwargs

    def run_pipeline(self, **kwargs):
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return {
            "fetched": 4,
            "latest_id": 104,
            "created": 1,
            "updated": 3,
            "edited": 0,
            "hfc_flagged": 0,
            "errors": 0,
            "duration_seconds": 2.0,
        }


@pytest.fixture
def kobo(db, monkeypatch):
    """The owner has a key; Kobo answers with _Fetcher's marker; pulls run _Pipeline."""
    import etl.kobo_fetcher
    import etl.pipeline
    import services.auth

    monkeypatch.setattr(services.auth, "get_user_kobo_token", lambda user: "owner-key")
    monkeypatch.setattr(etl.kobo_fetcher, "KoboFetcher", _Fetcher)
    monkeypatch.setattr(etl.pipeline, "ETLPipeline", _Pipeline)
    _Fetcher.marker = (3, 103)
    _Pipeline.outcome = None
    return _Fetcher


def _claimed(db, survey):
    assert kobo_updates.claim_next(db, NOW) == survey.survey_id


class TestAnUpdate:
    def test_a_quiet_survey_with_nothing_new_is_only_looked_at(self, db, owner, kobo):
        survey = _survey(
            db,
            last_new_at=NOW - timedelta(days=5),
            pulled_at=NOW - timedelta(hours=3),
            kobo_count=3,
            kobo_latest_id=103,
        )
        _claimed(db, survey)
        assert kobo_updates.run_update(survey.survey_id, now=NOW) == "unchanged"
        schedule = _schedule(db, survey)
        assert schedule.checked_at == NOW and schedule.failures == 0
        assert schedule.claimed_at is None
        assert NOW + timedelta(hours=1) <= schedule.next_at <= NOW + timedelta(minutes=65)
        assert db.query(Run).count() == 0

    def test_something_new_is_pulled_with_the_owners_key_telling_nobody(self, db, owner, kobo):
        survey = _survey(
            db,
            last_new_at=NOW - timedelta(days=5),
            pulled_at=NOW - timedelta(hours=3),
            kobo_count=3,
            kobo_latest_id=102,
        )
        _claimed(db, survey)
        assert kobo_updates.run_update(survey.survey_id, now=NOW) == "pulled"
        run = db.query(Run).one()
        assert run.automatic and run.started_by_user_id is None and run.status == "finished"
        assert _Pipeline.made_with["automatic"] is True
        assert _Pipeline.made_with["started_by_user_id"] == TEST_USER_ID
        schedule = _schedule(db, survey)
        assert (schedule.kobo_count, schedule.kobo_latest_id, schedule.failures) == (4, 104, 0)
        assert schedule.pulled_at is not None and schedule.next_at > datetime.utcnow()
        assert db.query(Notification).count() == 0

    def test_an_active_survey_is_pulled_every_time(self, db, owner, kobo):
        survey = _survey(db, pulled_at=NOW - timedelta(hours=1), kobo_count=3, kobo_latest_id=103)
        _claimed(db, survey)
        assert kobo_updates.run_update(survey.survey_id, now=NOW) == "pulled"

    def test_someones_refresh_under_way_is_left_to_finish(self, db, owner, kobo):
        survey = _survey(db)
        db.add(Run(survey_id=survey.survey_id, kind="pull", status="running"))
        db.commit()
        _claimed(db, survey)
        assert kobo_updates.run_update(survey.survey_id, now=NOW) == "busy"
        schedule = _schedule(db, survey)
        assert schedule.failures == 0 and schedule.claimed_at is None


class TestFailures:
    def test_no_key_stops_at_once_and_tells_the_owner(self, db, owner, kobo, monkeypatch):
        import services.auth
        from services import mailer

        sent = []
        monkeypatch.setattr(services.auth, "get_user_kobo_token", lambda user: None)
        monkeypatch.setattr(mailer, "send", sent.append)
        survey = _survey(db)
        _claimed(db, survey)
        assert kobo_updates.run_update(survey.survey_id, now=NOW) == "stopped"

        schedule = _schedule(db, survey)
        assert schedule.stopped_reason == kobo_updates.NO_KEY and schedule.next_at is None
        note = db.query(Notification).one()
        assert note.user_id == TEST_USER_ID and "automatic updates from Kobo stopped" in note.title
        assert note.link == {"view": "userSettings", "tab": "kobo"}
        assert len(sent) == 1 and survey.survey_name in sent[0].subject
        # Stopped: not handed out again.
        assert kobo_updates.claim_next(db, NOW + timedelta(days=2)) is None

    def test_a_refused_key_is_tried_once_more_before_stopping(self, db, owner, kobo):
        kobo.marker = KoboFetchError("401", status=401)
        survey = _survey(
            db,
            last_new_at=NOW - timedelta(days=5),
            pulled_at=NOW - timedelta(hours=2),
            kobo_count=3,
        )
        _claimed(db, survey)
        assert kobo_updates.run_update(survey.survey_id, now=NOW) == "failed"
        schedule = _schedule(db, survey)
        assert schedule.stopped_reason is None and schedule.next_at == NOW + timedelta(hours=1)
        assert "Kobo rejected the API key" in schedule.last_error
        assert db.query(Notification).count() == 0

        later = NOW + timedelta(hours=1)
        assert kobo_updates.claim_next(db, later) == survey.survey_id
        assert kobo_updates.run_update(survey.survey_id, now=later) == "stopped"
        assert _schedule(db, survey).stopped_reason == kobo_updates.KOBO_AUTH

    def test_a_pull_kobo_refuses_counts_the_same(self, db, owner, kobo):
        _Pipeline.outcome = KoboFetchError("403", status=403)
        survey = _survey(db, failures=1)
        _claimed(db, survey)
        assert kobo_updates.run_update(survey.survey_id, now=NOW) == "stopped"
        run = db.query(Run).one()
        assert run.status == "failed" and run.stats["cause"] == kobo_updates.KOBO_AUTH
        # The run itself told nobody; the owner heard once, about the stop.
        assert db.query(Notification).one().kind == "paused"

    def test_kobo_down_warns_after_a_day_and_stops_after_a_week(self, db, owner, kobo):
        kobo.marker = KoboFetchError("503", status=503)
        survey = _survey(
            db,
            last_new_at=NOW - timedelta(days=5),
            pulled_at=NOW - timedelta(hours=2),
            kobo_count=3,
            failures=kobo_updates.WARN_AFTER_FAILURES - 1,
        )
        _claimed(db, survey)
        assert kobo_updates.run_update(survey.survey_id, now=NOW) == "failed"
        assert "couldn't update from Kobo for a day" in db.query(Notification).one().title

        schedule = _schedule(db, survey)
        schedule.failures = kobo_updates.STOP_AFTER_FAILURES - 1
        schedule.next_at = NOW
        db.commit()
        _claimed(db, survey)
        assert kobo_updates.run_update(survey.survey_id, now=NOW) == "stopped"
        assert _schedule(db, survey).stopped_reason == kobo_updates.UNAVAILABLE

    def test_a_task_that_dies_is_tried_again_later_not_at_once(self, db, owner):
        survey = _survey(db)
        _claimed(db, survey)
        # The task never reports back; its claim lapses after a quarter of an hour.
        assert kobo_updates.claim_next(db, NOW + timedelta(minutes=20)) is None
        assert kobo_updates.claim_next(db, NOW + timedelta(hours=1)) == survey.survey_id
        assert _schedule(db, survey).failures == 2


class TestStartingAgain:
    def test_saving_a_kobo_key_starts_stopped_updates_again(self, client, db, owner):
        survey = _survey(db, stopped_reason=kobo_updates.KOBO_AUTH, failures=2, next_at=None)
        response = client.put("/api/users/me/kobo-api-key", json={"kobo_api_token": "a" * 40})
        assert response.status_code == 200, response.text
        schedule = _schedule(db, survey)
        assert schedule.stopped_reason is None and schedule.failures == 0
        assert schedule.pull_due and schedule.next_at is not None

    def test_the_owners_own_refresh_starts_them_again(self, db, owner, kobo):
        survey = _survey(db, stopped_reason=kobo_updates.KOBO_AUTH, next_at=None)
        run = Run(
            survey_id=survey.survey_id,
            kind="pull",
            started_by_user_id=TEST_USER_ID,
            status="queued",
            stats={},
        )
        db.add(run)
        db.commit()
        assert pull_worker.execute_pull(run.run_id) is not None
        schedule = _schedule(db, survey)
        assert schedule.stopped_reason is None and schedule.next_at is not None

    def test_someone_elses_refresh_says_nothing_of_the_owners_key(self, db, owner, kobo):
        editor = User(user_id=uuid4(), email="ed@example.invalid", username="ed", password_hash="x")
        db.add(editor)
        db.commit()
        survey = _survey(db, stopped_reason=kobo_updates.KOBO_AUTH, next_at=None)
        run = Run(
            survey_id=survey.survey_id,
            kind="pull",
            started_by_user_id=editor.user_id,
            status="queued",
            stats={},
        )
        db.add(run)
        db.commit()
        assert pull_worker.execute_pull(run.run_id) is not None
        schedule = _schedule(db, survey)
        assert schedule.stopped_reason == kobo_updates.KOBO_AUTH and schedule.next_at is None
        # But Kobo was read: the page says so.
        assert schedule.checked_at is not None


# --- The API ---------------------------------------------------------------------------


class TestTheApi:
    def test_status_and_the_owners_switch(self, client, db, owner):
        survey = _survey(db, checked_at=NOW, next_at=NOW + timedelta(hours=1))
        status = client.get(f"/api/surveys/{survey.survey_id}/kobo-updates").json()
        assert status["automatic"] and status["can_change"] and status["stopped"] is None
        assert status["checked_at"].startswith("2026-12-12T09:00")

        off = client.put(f"/api/surveys/{survey.survey_id}/kobo-updates", json={"enabled": False})
        assert off.status_code == 200 and off.json()["automatic"] is False
        assert kobo_updates.claim_next(db, NOW + timedelta(days=1)) is None

        on = client.put(f"/api/surveys/{survey.survey_id}/kobo-updates", json={"enabled": True})
        assert on.json()["automatic"] is True
        assert _schedule(db, survey).pull_due

    def test_why_it_stopped_in_the_owners_words(self, client, db, owner):
        survey = _survey(db, stopped_reason=kobo_updates.KOBO_AUTH)
        stopped = client.get(f"/api/surveys/{survey.survey_id}/kobo-updates").json()["stopped"]
        assert stopped["text"].startswith("Kobo refused your API key")
        assert stopped["action"] == "open_kobo_settings"

    def test_someone_else_cannot_turn_it_off(self, client, db, owner):
        other = User(user_id=uuid4(), email="o@example.invalid", username="o", password_hash="x")
        db.add(other)
        db.commit()
        survey = _survey(db, owner_id=other.user_id)
        response = client.put(
            f"/api/surveys/{survey.survey_id}/kobo-updates", json={"enabled": False}
        )
        assert response.status_code in (403, 404)

    def test_a_new_survey_is_pulled_at_once(self, client, db, owner, monkeypatch):
        import services.auth
        from services import pull_worker as worker

        task = _Task()
        monkeypatch.setattr(services.auth, "get_user_kobo_token", lambda user: "owner-key")
        monkeypatch.setattr(worker, "run_pull_task", task)
        response = client.post(
            "/api/surveys",
            json={"survey_name": "Market survey", "kobo_asset_id": "aMarket", "config_data": {}},
        )
        assert response.status_code == 201, response.text
        first = response.json()["first_pull"]
        assert first["status"] == "queued" and first["started_by"]["name"] == "Test User"
        assert task.sent[0]["run_id"] == first["run_id"]
        schedule = _schedule(db, db.get(SurveyConfig, response.json()["survey_id"]))
        assert schedule.pull_due and schedule.next_at is not None

    def test_off_on_the_server_a_new_survey_waits_for_a_refresh(
        self, client, db, owner, monkeypatch
    ):
        import services.auth
        from services import pull_worker as worker

        task = _Task()
        monkeypatch.setenv("AUTO_UPDATES_ENABLED", "false")
        monkeypatch.setattr(services.auth, "get_user_kobo_token", lambda user: "owner-key")
        monkeypatch.setattr(worker, "run_pull_task", task)
        response = client.post(
            "/api/surveys",
            json={"survey_name": "Dev survey", "kobo_asset_id": "aDev", "config_data": {}},
        )
        assert response.status_code == 201, response.text
        assert response.json()["first_pull"] is None and task.sent == []

    def test_without_a_key_the_schedule_pulls_it_instead(self, client, db, owner):
        response = client.post(
            "/api/surveys",
            json={"survey_name": "No key", "kobo_asset_id": "aNoKey", "config_data": {}},
        )
        assert response.status_code == 201
        assert response.json()["first_pull"] is None
        assert db.query(UpdateSchedule).count() == 1

    def test_a_saved_check_is_rechecked_not_pulled(self, client, db, owner, rechecks_sent):
        """The submissions in are checked again without Kobo (services/rechecks.py)."""
        next_at = datetime.utcnow() + timedelta(hours=1)
        survey = _survey(db, next_at=next_at)
        response = client.post(
            f"/api/surveys/{survey.survey_id}/rules",
            json={
                "rule_name": "Age",
                "rule_data": {"syntax": "xlsform", "check_expression": "1 > 2", "issue": "x"},
            },
        )
        assert response.status_code == 201, response.text
        schedule = _schedule(db, survey)
        assert not schedule.pull_due and schedule.next_at == next_at
        assert schedule.recheck_at <= datetime.utcnow() + timedelta(seconds=3)
        assert rechecks_sent.surveys == [str(survey.survey_id)]

    def test_another_project_is_pulled_soon(self, client, db, owner):
        survey = _survey(db, next_at=datetime.utcnow() + timedelta(hours=1))
        response = client.put(
            f"/api/surveys/{survey.survey_id}", json={"kobo_asset_id": "aAnotherProject"}
        )
        assert response.status_code == 200, response.text
        schedule = _schedule(db, survey)
        assert schedule.pull_due and schedule.kobo_count is None
        assert schedule.next_at <= datetime.utcnow() + timedelta(minutes=3)

    def test_review_again_starts_a_pull_now(self, client, db, owner, monkeypatch):
        import services.auth
        from services import pull_worker as worker

        task = _Task()
        monkeypatch.setattr(services.auth, "get_user_kobo_token", lambda user: "owner-key")
        monkeypatch.setattr(worker, "run_pull_task", task)
        survey = _survey(db)
        response = client.post(f"/api/surveys/{survey.survey_id}/ai-checks/rerun").json()
        assert response["started"] and response["run"]["status"] == "queued"
        assert len(task.sent) == 1

    def test_automatic_pulls_are_not_counted_as_use(self, client, db, owner, monkeypatch):
        monkeypatch.setenv("USAGE_ADMIN_EMAILS", "test-user@example.invalid")
        survey = _survey(db)
        db.add(Run(survey_id=survey.survey_id, kind="pull", automatic=True, status="finished"))
        db.add(
            Run(
                survey_id=survey.survey_id,
                kind="pull",
                started_by_user_id=TEST_USER_ID,
                status="finished",
            )
        )
        db.commit()
        response = client.get("/api/admin/usage")
        assert response.status_code == 200, response.text
        assert response.json()["last_7_days"]["pulls"] == 1


# --- Pulls and the sweep -------------------------------------------------------------------


class TestPullsAndTheSweep:
    def test_an_automatic_pull_with_no_owner_key_says_whose(self, db, owner, kobo, monkeypatch):
        import services.auth

        monkeypatch.setattr(services.auth, "get_user_kobo_token", lambda user: None)
        survey = _survey(db)
        run = Run(survey_id=survey.survey_id, kind="pull", automatic=True, status="queued")
        db.add(run)
        db.commit()
        assert pull_worker.execute_pull(run.run_id) is None
        db.expire_all()
        failed = db.get(Run, run.run_id)
        assert failed.error == "The survey owner has no Kobo API key."
        assert failed.stats["cause"] == kobo_updates.NO_KEY
        assert db.query(Notification).count() == 0

    def test_a_silent_pull_is_failed_after_twenty_minutes(self, db, owner):
        survey = _survey(db)
        now = datetime.utcnow()
        silent = Run(
            survey_id=survey.survey_id,
            kind="pull",
            status="running",
            started_at=now - timedelta(hours=1),
            stats={"heartbeat": (now - timedelta(minutes=25)).isoformat()},
        )
        db.add(silent)
        db.commit()
        assert sweep_runs(db, now)["failed"] == 1

        alive = Run(
            survey_id=survey.survey_id,
            kind="pull",
            status="running",
            started_at=now - timedelta(hours=1),
            stats={"heartbeat": (now - timedelta(minutes=2)).isoformat()},
        )
        db.add(alive)
        db.commit()
        assert sweep_runs(db, now)["failed"] == 0

    def test_automatic_runs_that_brought_nothing_are_forgotten_after_a_week(self, db, owner):
        survey = _survey(db)
        old = datetime.utcnow() - timedelta(days=8)
        for stats in ({"created": 0, "edited": 0}, {"created": 2, "edited": 0}):
            db.add(
                Run(
                    survey_id=survey.survey_id,
                    kind="pull",
                    automatic=True,
                    status="finished",
                    stats=stats,
                    created_at=old,
                )
            )
        db.commit()
        sweep_runs(db)
        assert [run.stats["created"] for run in db.query(Run).all()] == [2]


class TestKoboMarker:
    def test_reads_the_count_and_the_newest(self, monkeypatch):
        fetcher = KoboFetcher(api_token="t", api_url="https://kobo.example.org/api/v2")
        asked = {}

        def answer(endpoint, params=None, max_retries=3):
            asked.update(endpoint=endpoint, **params)
            return {"count": 12, "results": [{"_id": 812}]}

        monkeypatch.setattr(fetcher, "_make_request", answer)
        assert fetcher.submission_marker("aAsset") == (12, 812)
        assert asked["endpoint"] == "/assets/aAsset/data/" and asked["limit"] == 1

    def test_kobo_refusing_raises_with_its_status(self, monkeypatch):
        import requests

        fetcher = KoboFetcher(api_token="t", api_url="https://kobo.example.org/api/v2")

        def refuse(endpoint, params=None, max_retries=3):
            response = requests.Response()
            response.status_code = 401
            raise requests.HTTPError("401", response=response)

        monkeypatch.setattr(fetcher, "_make_request", refuse)
        with pytest.raises(KoboFetchError) as raised:
            fetcher.submission_marker("aAsset")
        assert raised.value.status == 401
        assert kobo_updates.cause_of(raised.value) == kobo_updates.KOBO_AUTH


# --- A decision made during a pull -------------------------------------------------------------


class TestDecisionsDuringAPull:
    def test_a_decision_stored_after_the_fetch_is_kept(self, test_db, test_survey_config):
        kobo_row = {
            "_id": 7,
            "_uuid": "u7",
            "_submission_time": "2026-12-12T08:00:00Z",
            "end": "2026-12-12T08:00:00Z",
        }
        merge_submission(
            test_db, parse_kobo_submission(kobo_row), str(test_survey_config.survey_id)
        )
        fetched_at = datetime.utcnow()
        row = test_db.query(SubmissionCurrent).one()
        row.kobo_validation_status = "Approved"
        row.updated_at = fetched_at + timedelta(seconds=5)
        test_db.commit()

        # Kobo's copy was read before the decision: it has none yet.
        merge_submission(
            test_db,
            parse_kobo_submission(kobo_row),
            str(test_survey_config.survey_id),
            fetched_at=fetched_at,
        )
        assert test_db.query(SubmissionCurrent).one().kobo_validation_status == "Approved"

        # The next pull reads Kobo after it: Kobo's answer stands.
        merge_submission(
            test_db,
            parse_kobo_submission(kobo_row),
            str(test_survey_config.survey_id),
            fetched_at=datetime.utcnow() + timedelta(minutes=1),
        )
        assert test_db.query(SubmissionCurrent).one().kobo_validation_status is None


# --- What an automatic pull leaves for a refresh ---------------------------------------------


class _FakeFetcher:
    def __init__(self, submissions):
        self.submissions = submissions

    def get_asset_submissions(self, **_):
        return self.submissions

    def get_asset_info(self, asset_uid):
        return {}


class _FakeTask:
    queued: list = []

    @classmethod
    def apply_async(cls, kwargs, task_id):
        cls.queued.append(kwargs["payload"]["submission_id"])
        return SimpleNamespace(id=task_id)


def _kobo_submission(n, comment=None):
    return {
        "_id": 6000 + n,
        "_uuid": f"auto-{n}",
        "_submission_time": "2026-12-10T10:00:00Z",
        "start": "2026-12-10T09:30:00Z",
        "end": "2026-12-10T10:00:00Z",
        "enumerator_id": "E1",
        "comments": comment or f"Answer number {n}",
    }


class TestAIWorkOfAnAutomaticPull:
    @pytest.fixture
    def ai_survey(self, test_db, test_survey_config, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-operator")
        config = dict(test_survey_config.config_data)
        config["quality_checks"] = {
            "flag_llm_qualitative": True,
            "llm_qualitative_fields": ["comments"],
            "llm_check_types": ["relevance"],
        }
        test_survey_config.config_data = config
        test_survey_config.kobo_asset_id = "aAuto"
        test_db.commit()
        _FakeTask.queued = []
        return test_survey_config

    def _pull(self, db, survey, submissions, *, automatic):
        pipeline = ETLPipeline(
            db,
            kobo_fetcher=_FakeFetcher(submissions),
            tasks=PipelineTasks(ai_review=_FakeTask),
            automatic=automatic,
        )
        return pipeline.run_pipeline(str(survey.survey_id))

    def _settle(self, db, status="success", error=None, checked_at=None):
        db.query(SubmissionCurrent).update(
            {
                SubmissionCurrent.llm_check_status: status,
                SubmissionCurrent.llm_last_error: error,
                SubmissionCurrent.llm_checked_at: checked_at or datetime.utcnow(),
            }
        )
        db.commit()
        _FakeTask.queued = []

    def test_new_and_changed_answers_are_reviewed(self, test_db, ai_survey):
        stats = self._pull(test_db, ai_survey, [_kobo_submission(1)], automatic=True)
        assert stats["llm_queued"] == 1
        self._settle(test_db)

        changed = [_kobo_submission(1, "Another answer"), _kobo_submission(2)]
        assert self._pull(test_db, ai_survey, changed, automatic=True)["llm_queued"] == 2

    def test_new_review_settings_wait_for_a_refresh(self, test_db, ai_survey):
        submissions = [_kobo_submission(n) for n in range(3)]
        self._pull(test_db, ai_survey, submissions, automatic=True)
        self._settle(test_db)
        config = dict(ai_survey.config_data)
        config["quality_checks"] = {**config["quality_checks"], "llm_check_types": ["coherence"]}
        ai_survey.config_data = config
        test_db.commit()

        stats = self._pull(test_db, ai_survey, submissions, automatic=True)
        assert (stats["llm_queued"], stats["llm_held"]) == (0, 3)
        assert self._pull(test_db, ai_survey, submissions, automatic=False)["llm_queued"] == 3

    def test_stopped_work_waits_for_a_refresh(self, test_db, ai_survey):
        submissions = [_kobo_submission(1)]
        self._pull(test_db, ai_survey, submissions, automatic=True)
        self._settle(test_db, "cancelled", "cancelled: Stopped by Amina.")
        assert self._pull(test_db, ai_survey, submissions, automatic=True)["llm_queued"] == 0
        assert self._pull(test_db, ai_survey, submissions, automatic=False)["llm_queued"] == 1

    def test_a_failure_that_cost_nothing_is_retried_a_billed_one_daily(self, test_db, ai_survey):
        submissions = [_kobo_submission(1)]
        self._pull(test_db, ai_survey, submissions, automatic=True)
        self._settle(test_db, "failed", "timeout: The provider did not answer.")
        assert self._pull(test_db, ai_survey, submissions, automatic=True)["llm_queued"] == 1

        self._settle(test_db, "failed", "bad_response: Unreadable reply.")
        assert self._pull(test_db, ai_survey, submissions, automatic=True)["llm_queued"] == 0
        self._settle(
            test_db,
            "failed",
            "bad_response: Unreadable reply.",
            checked_at=datetime.utcnow() - timedelta(hours=21),
        )
        assert self._pull(test_db, ai_survey, submissions, automatic=True)["llm_queued"] == 1

    def test_the_rules_in_words(self):
        assert automatic_work.may_review(
            "never_checked", input_changed=True, error=None, failed_at=None
        )
        assert not automatic_work.may_review(
            "rules_changed", input_changed=False, error=None, failed_at=None
        )
        assert automatic_work.may_review(
            "rules_changed", input_changed=True, error=None, failed_at=None
        )
        assert not automatic_work.may_review(
            "retry_cancelled", input_changed=False, error=None, failed_at=None
        )
