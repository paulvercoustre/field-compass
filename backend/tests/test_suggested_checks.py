"""
Suggested checks (services/suggested_checks.py): limits read from the data,
what each would flag, turning them on by hand and by themselves, and the
defaults new surveys start from.
"""

from datetime import date, datetime, time, timedelta
from itertools import count
from uuid import UUID, uuid4

import pytest

from database.models import (
    SubmissionCurrent,
    SurveyAccess,
    SurveyConfig,
    UpdateSchedule,
    User,
    ValidationRule,
)
from etl.hfc_engine import MIN_OUTLIER_ANSWERS, HFCEngine
from etl.pipeline import ETLPipeline
from services import suggested_checks
from services.survey_config import built_in_check_of, built_in_checks, get_quality_checks
from tests.test_api_endpoints import (  # noqa: F401 -- fixture
    TEST_USER_ID,
    TestingSessionLocal,
    client,
)

_ids = count(70_000)


def _q(type_, name, label=None, **extra):
    return {"type": type_, "name": name, "label::English (en)": label or name, **extra}


FORM = {
    "survey": [
        _q("start", "start"),
        _q("end", "end"),
        _q("today", "today"),
        _q("select_one yn", "consent", "Does the respondent consent?", required="yes"),
        _q("text", "enumerator_id", "Enumerator ID"),
        _q("integer", "age", "Respondent age"),
        _q("integer", "hh_size", "Household size"),
        _q("integer", "income", "Monthly income"),
        _q("integer", "phone", "Phone number"),
        _q("select_multiple crops", "crops", "Crops grown"),
    ],
    "choices": [
        {"list_name": "yn", "name": "yes", "label::English (en)": "Yes"},
        {"list_name": "yn", "name": "no", "label::English (en)": "No"},
        {"list_name": "crops", "name": "maize", "label::English (en)": "Maize"},
        {"list_name": "crops", "name": "rice", "label::English (en)": "Rice"},
        {"list_name": "crops", "name": "dk", "label::English (en)": "Don't know"},
    ],
}


def _config(new=True, **extra):
    config = {
        "core_identifiers": {
            "uuid": "_uuid",
            "enumerator": "enumerator_id",
            "date_interview": "today",
            "start_time": "start",
            "end_time": "end",
        },
        "special_values": {"dk_value": [-99], "dk_string_value": ["dk"]},
        "global_parameters": {
            "data_collection_start_date": "2026-03-01",
            "data_collection_end_date": "2026-03-28",
        },
        "kobo_tool": FORM,
        **extra,
    }
    return suggested_checks.mark_new(config) if new else config


def _answers(n, day, *, minutes=45.0, start=time(9, 0), **answers):
    """One interview's answers, on ``day``, ``minutes`` long."""
    begun = datetime.combine(day, start)
    data = {
        "start": begun.isoformat(),
        "end": (begun + timedelta(minutes=minutes)).isoformat(),
        "today": day.isoformat(),
        "consent": "yes",
        "enumerator_id": f"E{n % 4}",
        "age": 25 + n % 30,
        "hh_size": 3 + n % 5,
        "income": 1000 + 10 * (n % 40),
        "phone": 700_000_000 + n,
        "crops": "maize",
    }
    data.update(answers)
    return data


def _working_days(first=date(2026, 3, 1), weeks=4, off=(4, 5)):
    """Every day of ``weeks`` weeks from ``first`` but the days ``off`` (Friday and Saturday)."""
    return [
        day
        for day in (first + timedelta(days=i) for i in range(7 * weeks))
        if day.weekday() not in off
    ]


def _interviews():
    """
    70 interviews on Sunday to Thursday over four weeks, and one on a Friday.
    Three are rushed, two have no enumerator, one says "dk" with an answer,
    one is dated after the collection period, and ten are mostly "don't know".
    """
    interviews = []
    days = _working_days()
    for n in range(70):
        day = days[n % len(days)]
        answers = _answers(n, day, minutes=38 + (n * 7) % 18, start=time(8 + n % 8, 15))
        if n in (3, 17, 41):
            answers["end"] = (
                datetime.fromisoformat(answers["start"]) + timedelta(minutes=8)
            ).isoformat()
        if n in (5, 6):
            answers["enumerator_id"] = ""
        if n == 9:
            answers["crops"] = "maize dk"
        if n == 12:
            answers["income"] = 250_000
        if 20 <= n < 30:
            answers.update(crops="dk", income=-99, age=-99)
        interviews.append(answers)
    interviews.append(_answers(70, date(2026, 3, 6)))  # a Friday
    interviews.append(_answers(71, date(2026, 4, 2)))  # after the collection period
    return interviews


def _user(**extra):
    name = uuid4().hex[:8]
    return User(user_id=uuid4(), email=f"{name}@example.org", username=name, **extra)


def _survey(db, config=None):
    survey = SurveyConfig(
        survey_id=uuid4(),
        survey_name=f"Suggested {uuid4().hex[:6]}",
        kobo_asset_id="aSuggested",
        config_data=config if config is not None else _config(),
    )
    db.add(survey)
    db.commit()
    return survey


def _store(db, survey, interviews, validation=None):
    for data in interviews:
        db.add(
            SubmissionCurrent(
                _id=next(_ids),
                survey_id=survey.survey_id,
                _uuid=str(uuid4()),
                _submission_time=datetime.fromisoformat(data["end"]),
                end=datetime.fromisoformat(data["end"]),
                submission_data=data,
                kobo_validation_status=validation,
            )
        )
    db.commit()


# --- Limits read from the data ----------------------------------------------------------


class TestTooShort:
    def test_a_third_of_the_median_rounded_down_to_five_minutes(self):
        assert suggested_checks.too_short_limit([45.0] * 20) == 15
        assert suggested_checks.too_short_limit([40.0] * 20) == 10  # 13.3
        assert suggested_checks.too_short_limit([60.0] * 10 + [90.0] * 11) == 30

    def test_at_least_five_minutes(self):
        assert suggested_checks.too_short_limit([9.0] * 20) == 5

    def test_not_from_a_handful(self):
        assert suggested_checks.too_short_limit([45.0] * 19) is None

    def test_says_how_long_most_take(self, test_db):
        survey = _survey(test_db)
        days = _working_days()
        lengths = [38 + (n * 17) % 18 for n in range(40)]
        _store(
            test_db, survey, [_answers(n, days[n % 20], minutes=m) for n, m in enumerate(lengths)]
        )

        (short,) = [
            s
            for s in suggested_checks.suggest(test_db, survey).items
            if s.key == "duration_too_short"
        ]
        assert short.settings == {"global_parameters": {"min_survey_duration_minutes": 15}}
        assert short.why == "Most take 42 to 52 minutes. One under 15 minutes was probably rushed."
        assert short.setting == "Under 15 minutes"


class TestWeekend:
    @staticmethod
    def _dates(off, weeks=3, per_day=4, extra=()):
        days = _working_days(weeks=weeks, off=off)
        return [day for day in days for _ in range(per_day)] + list(extra)

    def test_saturday_and_sunday(self):
        assert suggested_checks.weekend_days(self._dates(off=(5, 6))) == [5, 6]

    def test_friday_only_in_afghanistan(self):
        assert suggested_checks.weekend_days(self._dates(off=(4,))) == [4]

    def test_friday_and_saturday_with_a_catch_up_interview(self):
        friday = date(2026, 3, 13)
        assert friday.weekday() == 4
        assert suggested_checks.weekend_days(self._dates(off=(4, 5), extra=[friday])) == [4, 5]

    def test_not_from_too_few_interviews_or_days(self):
        assert suggested_checks.weekend_days(self._dates(off=(4,))[:49]) is None
        one_week = self._dates(off=(4,), weeks=1, per_day=10)
        assert suggested_checks.weekend_days(one_week) is None

    def test_nothing_when_every_day_is_worked(self):
        assert suggested_checks.weekend_days(self._dates(off=())) is None

    def test_bursts_are_not_a_weekend(self):
        # Fieldwork on three days a week: four quiet days is not a weekend.
        assert suggested_checks.weekend_days(self._dates(off=(0, 1, 2, 3), per_day=6)) is None

    def test_the_suggestion_names_the_days(self, test_db):
        survey = _survey(test_db)
        _store(test_db, survey, _interviews())
        by_key = suggested_checks.suggest(test_db, survey).by_key()
        weekend = by_key["interview_on_weekend"]
        assert weekend.settings == {
            "quality_checks": {"flag_weekend": True, "weekend_days": [4, 5]}
        }
        assert weekend.why == "Few interviews on Fridays and Saturdays: 1 of 72."
        assert weekend.flagged == 1


class TestOfficeHours:
    def test_widened_to_whole_hours(self):
        starts = [time(7, 42)] + [time(9 + n % 8, 10) for n in range(60)] + [time(17, 55)]
        assert suggested_checks.office_hours(starts, days=10) == ("07:00", "18:00")

    def test_ignores_the_odd_one_with_enough_data(self):
        starts = [time(8 + n % 9, 30) for n in range(300)] + [time(22, 0)]
        # The 99th percentile is 16:30, so 22:00 is outside.
        assert suggested_checks.office_hours(starts, days=20) == ("08:00", "17:00")

    def test_not_with_too_little_data_or_round_the_clock(self):
        assert suggested_checks.office_hours([time(9, 0)] * 49, days=10) is None
        assert suggested_checks.office_hours([time(9, 0)] * 60, days=4) is None
        assert suggested_checks.office_hours([time(h % 24, 0) for h in range(100)], days=10) is None


def test_office_hours_with_starts_that_carry_a_zone(test_db):
    """Kobo's start carries the phone's offset: read as the time on the phone, never compared across zones."""
    survey = _survey(test_db)
    days = _working_days()
    interviews = [_answers(n, days[n % 20], start=time(8 + n % 8, 15)) for n in range(60)]
    for answers in interviews:
        answers["start"] += "+04:30"
    interviews[0]["start"] = interviews[0]["start"].replace("T08:15", "T06:05")
    _store(test_db, survey, interviews)

    office = suggested_checks.suggest(test_db, survey).by_key()["interview_out_of_office_hours"]
    assert office.settings["quality_checks"]["office_hours_start"] == "06:00"
    assert office.flagged == 0


class TestOutliers:
    def test_numeric_questions_answered_thirty_times_not_identifiers(self, test_db):
        survey = _survey(test_db)
        days = _working_days()
        interviews = [_answers(n, days[n % 20]) for n in range(MIN_OUTLIER_ANSWERS)]
        for answers in interviews[:2]:
            del answers["hh_size"]
        _store(test_db, survey, interviews)

        outliers = suggested_checks.suggest(test_db, survey).by_key()["outliers"]
        qc = outliers.settings["quality_checks"]
        # hh_size has 28 answers; the phone number names someone.
        assert qc["outlier_variables"] == ["age", "income"]
        assert (qc["outlier_method"], qc["outlier_threshold"]) == ("auto", 3)

    def test_no_limits_before_thirty_answers(self, test_db):
        config = _config(
            quality_checks={"flag_outliers": True, "outlier_variables": ["income"]},
        )
        survey = _survey(test_db, config)
        days = _working_days()
        _store(test_db, survey, [_answers(n, days[n % 20]) for n in range(MIN_OUTLIER_ANSWERS - 1)])

        def flags():
            engine = HFCEngine(test_db, survey)
            engine.precompute_outlier_statistics()
            return [
                i.check
                for i in engine.run_checks({"income": 900_000}, "x")
                if i.check.startswith("outlier_")
            ]

        assert flags() == []
        _store(test_db, survey, [_answers(99, days[0])])
        assert flags() == ["outlier_income"]


# --- Counting -------------------------------------------------------------------------


class _Fetcher:
    def __init__(self, interviews):
        self.interviews = interviews

    def get_asset_submissions(self, **_):
        return [
            {
                **data,
                "_id": 80_000 + n,
                "_uuid": f"suggested-{n}",
                "_submission_time": data["end"] + "Z",
            }
            for n, data in enumerate(self.interviews)
        ]

    def get_asset_info(self, asset_uid):
        return None


def _flagged_by_pull(db, survey):
    """How many stored submissions each check flagged, as the pull stored it."""
    flagged: dict[str, int] = {}
    for sub in db.query(SubmissionCurrent).filter(SubmissionCurrent.survey_id == survey.survey_id):
        keys = set()
        for issue in sub.data_quality_issues or []:
            key = built_in_check_of(issue["check"])
            if key is None and issue["check"].startswith("linter_"):
                kind = next(
                    k
                    for k in suggested_checks._FORM_RULES
                    if issue["check"].startswith(f"linter_{k}_")
                )
                key = suggested_checks.FORM_KEY_PREFIX + kind
            if key:
                keys.add(key)
        for key in keys:
            flagged[key] = flagged.get(key, 0) + 1
    return flagged


def test_counts_agree_with_a_real_pull(test_db):
    survey = _survey(test_db)
    interviews = _interviews()
    pull = ETLPipeline(test_db, kobo_fetcher=_Fetcher(interviews))
    assert pull.run_pipeline(str(survey.survey_id))["errors"] == 0
    assert _flagged_by_pull(test_db, survey) == {}  # no check on

    found = suggested_checks.suggest(test_db, survey)
    assert found.submissions == len(interviews)
    keys = [item.key for item in found.items]
    assert keys == [
        "duration_too_short",
        "dk_percentage_high",
        "outliers",
        "date_out_of_range",
        "interview_on_weekend",
        "interview_out_of_office_hours",
        "form:dk_not_exclusive",
        "form:missing_required",
        "form:unbounded_numeric",
    ]
    suggested_checks.turn_on(test_db, survey, found, keys, user=None)
    test_db.commit()

    assert ETLPipeline(test_db, kobo_fetcher=_Fetcher(interviews)).run_pipeline(
        str(survey.survey_id)
    )["validated"] == len(interviews)
    expected = {item.key: item.flagged for item in found.items if item.flagged}
    assert _flagged_by_pull(test_db, survey) == expected
    assert expected["duration_too_short"] == 3
    assert expected["dk_percentage_high"] == 10
    assert expected["date_out_of_range"] == 1
    assert expected["form:missing_required"] == 2
    assert expected["form:dk_not_exclusive"] == 1


def test_a_check_flagging_over_a_tenth_starts_unticked(test_db):
    survey = _survey(test_db)
    _store(test_db, survey, _interviews())
    by_key = suggested_checks.suggest(test_db, survey).by_key()
    assert by_key["dk_percentage_high"].flagged == 10  # 10 of 72: 14%
    assert by_key["dk_percentage_high"].ticked is False
    assert by_key["duration_too_short"].flagged == 3
    assert by_key["duration_too_short"].ticked is True


def test_rejected_interviews_are_counted_but_not_read_for_limits(test_db):
    survey = _survey(test_db)
    days = _working_days()
    _store(test_db, survey, [_answers(n, days[n % 20], minutes=45) for n in range(30)])
    _store(test_db, survey, [_answers(n, days[0], minutes=2) for n in range(30)], "Not Approved")
    short = suggested_checks.suggest(test_db, survey).by_key()["duration_too_short"]
    assert short.settings["global_parameters"]["min_survey_duration_minutes"] == 15
    assert short.flagged == 30


def test_only_checks_that_are_off(test_db):
    config = _config(quality_checks={"flag_weekend": True, "weekend_days": [4]})
    config["global_parameters"]["min_survey_duration_minutes"] = 10
    survey = _survey(test_db, config)
    _store(test_db, survey, _interviews())
    keys = {item.key for item in suggested_checks.suggest(test_db, survey).items}
    assert "interview_on_weekend" not in keys
    assert "duration_too_short" not in keys
    assert "dk_percentage_high" in keys


def test_no_collection_dates_no_date_check(test_db):
    config = _config()
    config["global_parameters"] = {}
    survey = _survey(test_db, config)
    _store(test_db, survey, _interviews())
    assert "date_out_of_range" not in suggested_checks.suggest(test_db, survey).by_key()


# --- Turning them on, by hand -----------------------------------------------------------


def _client_survey(client, config=None):  # noqa: F811
    response = client.post(
        "/api/surveys",
        json={
            "survey_name": f"S {uuid4().hex[:6]}",
            "kobo_asset_id": "aS",
            "config_data": config or _config(new=False),
        },
    )
    assert response.status_code == 201, response.text
    survey_id = response.json()["survey_id"]
    with TestingSessionLocal() as db:
        survey = db.get(SurveyConfig, UUID(survey_id))
        _store(db, survey, _interviews())
    return survey_id


def test_apply_turns_on_exactly_what_was_picked(client):  # noqa: F811
    survey_id = _client_survey(client)
    listed = client.get(f"/api/surveys/{survey_id}/suggested-checks")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["checks_on"] is False and body["submissions"] == 72
    weekend = next(s for s in body["suggestions"] if s["key"] == "interview_on_weekend")
    assert weekend["setting"] == "Friday and Saturday"

    with TestingSessionLocal() as db:
        db.query(SubmissionCurrent).update(
            {SubmissionCurrent.validation_rule_hash: "checked-before"}
        )
        db.commit()
    response = client.post(
        f"/api/surveys/{survey_id}/suggested-checks/apply",
        json={"keys": ["interview_on_weekend", "duration_too_short", "made_up"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["checks_on"] is True
    with TestingSessionLocal() as db:
        survey = db.get(SurveyConfig, UUID(survey_id))
        on = {key for key, is_on in built_in_checks(survey.config_data) if is_on}
        assert on == {"interview_on_weekend", "duration_too_short"}
        assert survey.config_data["quality_checks"]["weekend_days"] == [4, 5]
        assert survey.config_data["global_parameters"]["min_survey_duration_minutes"] == 15
        assert (
            db.query(ValidationRule).filter(ValidationRule.survey_id == survey.survey_id).count()
            == 0
        )
        # The stored submissions are checked again soon, all of them.
        assert db.get(UpdateSchedule, survey.survey_id).pull_due is True
        hashes = {
            s.validation_rule_hash
            for s in db.query(SubmissionCurrent).filter_by(survey_id=survey.survey_id)
        }
        assert hashes == {None}
        record = survey.config_data["suggested_checks"]["turned_on"]
        assert record["automatic"] is False and record["by"] == str(TEST_USER_ID)
        assert [c["key"] for c in record["checks"]] == [
            "duration_too_short",
            "interview_on_weekend",
        ]


def test_a_check_earlier_in_the_same_second_is_still_before(test_db):
    survey = _survey(test_db)
    _store(test_db, survey, _interviews())
    found = suggested_checks.suggest(test_db, survey)
    record = suggested_checks.turn_on(test_db, survey, found, ["duration_too_short"], user=None)
    test_db.commit()
    at = datetime.fromisoformat(record["at"].removesuffix("Z"))
    # Checked at the start of the second the checks went on in: before them.
    earlier = at.replace(microsecond=0) if at.microsecond else at - timedelta(microseconds=1)
    test_db.query(SubmissionCurrent).update({SubmissionCurrent.last_validated_at: earlier})
    test_db.commit()
    assert len(suggested_checks.not_checked_since_turned_on(test_db, survey)) == 72


def test_approve_clean_waits_for_the_check_again(client, monkeypatch):  # noqa: F811
    from routers import submissions as submissions_router

    monkeypatch.setattr(
        submissions_router, "_kobo_fetcher_for", lambda survey, user: pytest.fail("no Kobo call")
    )
    survey_id = _client_survey(client)
    client.post(
        f"/api/surveys/{survey_id}/suggested-checks/apply", json={"keys": ["interview_on_weekend"]}
    )
    # Stored before the checks went on, and not checked since: not clean yet.
    response = client.post("/api/submissions/approve-clean", params={"survey_id": survey_id})
    assert response.json() == {"approved": 0, "failed": 0}
    facets = client.get("/api/submissions/facets", params={"survey_id": survey_id}).json()
    assert facets["clean"] == {"ready": 0, "waiting": 72}

    with TestingSessionLocal() as db:
        db.query(SubmissionCurrent).filter(SubmissionCurrent.survey_id == UUID(survey_id)).update(
            {SubmissionCurrent.last_validated_at: datetime.utcnow() + timedelta(seconds=5)}
        )
        db.commit()
    facets = client.get("/api/submissions/facets", params={"survey_id": survey_id}).json()
    assert facets["clean"] == {"ready": 72, "waiting": 0}


def test_form_rules_are_adopted_once(client):  # noqa: F811
    survey_id = _client_survey(client)
    apply = lambda: client.post(  # noqa: E731
        f"/api/surveys/{survey_id}/suggested-checks/apply", json={"keys": ["form:missing_required"]}
    )
    assert apply().status_code == 200
    # Adopted: no longer suggested, and not adopted twice.
    assert apply().status_code == 409
    with TestingSessionLocal() as db:
        rules = db.query(ValidationRule).filter(ValidationRule.survey_id == UUID(survey_id)).all()
        assert [rule.rule_name for rule in rules] == ["linter:missing_required:enumerator_id"]
        assert rules[0].is_active
    keys = {
        s["key"]
        for s in client.get(f"/api/surveys/{survey_id}/suggested-checks").json()["suggestions"]
    }
    assert "form:missing_required" not in keys
    assert "form:unbounded_numeric" in keys


def test_undo_puts_back_what_was_there(client):  # noqa: F811
    survey_id = _client_survey(client)
    client.post(
        f"/api/surveys/{survey_id}/suggested-checks/apply",
        json={"keys": ["interview_on_weekend", "form:missing_required"]},
    )
    response = client.post(f"/api/surveys/{survey_id}/suggested-checks/undo")
    assert response.status_code == 200, response.text
    assert response.json()["checks_on"] is False
    with TestingSessionLocal() as db:
        survey = db.get(SurveyConfig, UUID(survey_id))
        assert "flag_weekend" not in (survey.config_data.get("quality_checks") or {})
        assert (
            db.query(ValidationRule).filter(ValidationRule.survey_id == survey.survey_id).count()
            == 0
        )
    assert client.post(f"/api/surveys/{survey_id}/suggested-checks/undo").status_code == 409


def test_undo_keeps_rules_edited_since_turn_on(client):  # noqa: F811
    survey_id = _client_survey(client)
    client.post(
        f"/api/surveys/{survey_id}/suggested-checks/apply",
        json={"keys": ["form:missing_required", "form:dk_not_exclusive"]},
    )
    with TestingSessionLocal() as db:
        rules = (
            db.query(ValidationRule)
            .filter(ValidationRule.survey_id == UUID(survey_id))
            .order_by(ValidationRule.rule_name)
            .all()
        )
        assert len(rules) == 2
        edited_name, untouched_name = rules[0].rule_name, rules[1].rule_name
        rules[0].updated_at = datetime.utcnow() + timedelta(seconds=5)
        db.commit()

    response = client.post(f"/api/surveys/{survey_id}/suggested-checks/undo")
    assert response.status_code == 200, response.text
    with TestingSessionLocal() as db:
        remaining = [
            rule.rule_name
            for rule in db.query(ValidationRule).filter(ValidationRule.survey_id == UUID(survey_id))
        ]
    assert remaining == [edited_name]
    assert untouched_name not in remaining


def test_settings_saves_keep_what_happened(client):  # noqa: F811
    survey_id = _client_survey(client)
    client.post(f"/api/surveys/{survey_id}/suggested-checks/skip")
    config = client.get(f"/api/surveys/{survey_id}").json()["config_data"]
    config.pop("suggested_checks")
    assert client.put(f"/api/surveys/{survey_id}", json={"config_data": config}).status_code == 200
    with TestingSessionLocal() as db:
        state = db.get(SurveyConfig, UUID(survey_id)).config_data["suggested_checks"]
    assert state["skipped_at"]


def test_viewers_cannot_list_or_apply(client):  # noqa: F811
    survey_id = _client_survey(client)
    with TestingSessionLocal() as db:
        survey = db.get(SurveyConfig, UUID(survey_id))
        owner = _user()
        db.add(owner)
        db.flush()
        survey.user_id = owner.user_id
        db.add(
            SurveyAccess(
                survey_id=survey.survey_id, user_id=TEST_USER_ID, permission_level="viewer"
            )
        )
        db.commit()
    assert client.get(f"/api/surveys/{survey_id}/suggested-checks").status_code == 403
    response = client.post(
        f"/api/surveys/{survey_id}/suggested-checks/apply", json={"keys": ["outliers"]}
    )
    assert response.status_code == 403


# --- By themselves ----------------------------------------------------------------------


def _automatic(db, survey):
    return suggested_checks.turn_on_automatically(db, survey.survey_id)


def test_a_new_survey_turns_the_ticked_ones_on_once(test_db):
    survey = _survey(test_db)
    days = _working_days()
    _store(
        test_db,
        survey,
        [_answers(n, days[n % 20]) for n in range(suggested_checks.AUTO_MIN_SUBMISSIONS - 1)],
    )
    assert _automatic(test_db, survey) is None  # not enough yet

    _store(test_db, survey, _interviews())
    found = suggested_checks.suggest(test_db, survey)
    ticked = [item.key for item in found.items if item.ticked]
    record = _automatic(test_db, survey)
    assert record is not None and record["automatic"] is True and record["by"] is None
    assert [c["key"] for c in record["checks"]] == ticked
    test_db.refresh(survey)
    assert {key for key, on in built_in_checks(survey.config_data) if on} >= {"duration_too_short"}

    assert _automatic(test_db, survey) is None
    assert suggested_checks.undo(test_db, survey)
    test_db.commit()
    assert _automatic(test_db, survey) is None  # not again after Undo


def test_never_after_skip_nor_for_surveys_made_before(test_db):
    skipped = _survey(test_db)
    _store(test_db, skipped, _interviews())
    user = _user()
    test_db.add(user)
    suggested_checks.skip(skipped, user)
    test_db.commit()
    assert _automatic(test_db, skipped) is None

    older = _survey(test_db, _config(new=False))
    _store(test_db, older, _interviews())
    assert _automatic(test_db, older) is None
    assert {key for key, on in built_in_checks(older.config_data) if on} == set()


def test_not_when_a_check_is_on_already(test_db):
    survey = _survey(test_db, _config(quality_checks={"flag_office_hours": True}))
    _store(test_db, survey, _interviews())
    assert _automatic(test_db, survey) is None


def test_after_a_pull_through_the_worker(test_db, monkeypatch):
    from services import pull_worker
    from services.runs import start_pull

    survey = _survey(test_db)
    owner = _user(kobo_api_token_encrypted="k")
    test_db.add(owner)
    survey.user_id = owner.user_id
    test_db.commit()
    run = start_pull(test_db, survey, owner)
    test_db.commit()

    monkeypatch.setattr("services.database.SessionLocal", lambda: _Shared(test_db))
    monkeypatch.setattr("services.auth.get_user_kobo_token", lambda user: "token")
    monkeypatch.setattr("services.kobo_servers.require_survey_server", lambda survey, user: None)
    monkeypatch.setattr("etl.kobo_fetcher.KoboFetcher", lambda **_: _Fetcher(_interviews()))
    assert pull_worker.execute_pull(run.run_id) is not None
    test_db.expire_all()
    state = test_db.get(SurveyConfig, survey.survey_id).config_data["suggested_checks"]
    assert state["turned_on"]["automatic"] is True
    assert state["turned_on"]["submissions"] == 72


class _Shared:
    """The test's session, as ``with SessionLocal() as db`` hands it out, left open."""

    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        return False


def test_the_setup_shows_an_automatic_turn_on_to_editors_only(client):  # noqa: F811
    response = client.post(
        "/api/surveys",
        json={"survey_name": "Auto", "kobo_asset_id": "aA", "config_data": _config(new=False)},
    )
    survey_id = response.json()["survey_id"]
    with TestingSessionLocal() as db:
        survey = db.get(SurveyConfig, UUID(survey_id))
        assert survey.config_data["suggested_checks"] == {"auto": True}  # made now: new
        _store(db, survey, _interviews())
        assert suggested_checks.turn_on_automatically(db, survey.survey_id) is not None

    setup = client.get(f"/api/surveys/{survey_id}/setup").json()
    assert setup["checks_on"] is True
    assert setup["automatic_checks"]["submissions"] == 72
    assert "previous" not in setup["automatic_checks"]

    with TestingSessionLocal() as db:
        survey = db.get(SurveyConfig, UUID(survey_id))
        owner = _user()
        db.add(owner)
        db.flush()
        survey.user_id = owner.user_id
        db.add(
            SurveyAccess(
                survey_id=survey.survey_id, user_id=TEST_USER_ID, permission_level="viewer"
            )
        )
        db.commit()
    assert client.get(f"/api/surveys/{survey_id}/setup").json()["automatic_checks"] is None


# --- Defaults --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("new", "weekend", "threshold"),
    [(True, [], 3), (False, [5, 6], 1.5)],
)
def test_new_surveys_start_without_a_weekend_and_with_iqr_3(new, weekend, threshold):
    checks = get_quality_checks(_config(new=new))
    assert (checks.weekend_days, checks.outlier_threshold) == (weekend, threshold)


def test_stored_values_always_win():
    config = _config(quality_checks={"weekend_days": [4], "outlier_threshold": 1.5})
    checks = get_quality_checks(config)
    assert (checks.weekend_days, checks.outlier_threshold) == ([4], 1.5)
