"""
A sample survey: a household survey with made-up submissions, for trying
Field Compass without a Kobo project (``POST /api/surveys/sample``, and an
assistant's ``add_sample_survey``).

Its form is read the way a Kobo project's is (forms.load_form_schema, then
kobo_form.stored_form), its settings are the ones a new survey gets
(new_surveys.default_config), and its submissions are stored as a pull stores
them, then checked by the same re-check (services/rechecks.py). Problems are
planted in them, the kind a field team makes, so the checks have something to
find:

- Joseph (E04) rushes about a third of his interviews: 6 to 10 minutes,
  where the rest take 30 to 55.
- Leila (E05) works one Saturday; a test interview is dated before the
  collection period starts.
- Two incomes typed with extra zeros, and a household of 24.
- Children under 5 outnumbering the household, heads of household aged 13
  and 14, and "None" or "Don't know" ticked beside a shock.
- Samuel (E06) answers "don't know" to the income questions half the time.

A sample survey has no Kobo project and can't be given one: its submissions
are made up, so nothing is pulled from Kobo and no review decision is sent
there. It is marked in its config (``CONFIG_KEY``), which a settings save
keeps, and it is left out of the usage figures (routers/admin.py). A test copy of
someone's own survey (services/test_copies.py) is a sample too.
"""

from __future__ import annotations

import math
import random
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy.orm import Session

from database.models import SubmissionCurrent, SurveyConfig, User
from forms import load_form_schema
from rules.service import create_rule
from schemas import SurveyFormResponse
from services import app_events, new_surveys, suggested_checks
from services.kobo_form import stored_form

CONFIG_KEY = "sample"
NAME = "Sample: household survey"
# Same data for everyone, but for the dates, which end yesterday.
SEED = 2026
# The field team's clock: interviews are timed in local time, as Kobo has them.
LOCAL = timedelta(hours=3)
_OFFSET = "+03:00"
WORKING_DAYS = 15
PERIOD_AFTER_TODAY = timedelta(days=10)

ENUMERATORS = {
    "E01": "Amina",
    "E02": "Daniel",
    "E03": "Fatima",
    "E04": "Joseph",
    "E05": "Leila",
    "E06": "Samuel",
}
REGIONS = {
    "E01": "north",
    "E02": "north",
    "E03": "south",
    "E04": "south",
    "E05": "east",
    "E06": "east",
}

_CHOICES: dict[str, list[tuple[str, str]]] = {
    "enumerators": list(ENUMERATORS.items()),
    "yes_no": [("yes", "Yes"), ("no", "No")],
    "yes_no_dk": [("yes", "Yes"), ("no", "No"), ("dont_know", "Don't know")],
    "regions": [("north", "North"), ("south", "South"), ("east", "East")],
    "gender": [("female", "Female"), ("male", "Male")],
    "income_sources": [
        ("farming", "Farming"),
        ("livestock", "Livestock"),
        ("trade", "Small trade"),
        ("wage_labour", "Wage labour"),
        ("remittances", "Money from relatives"),
        ("aid", "Aid"),
        ("dont_know", "Don't know"),
    ],
    "water_sources": [
        ("piped", "Piped water"),
        ("borehole", "Borehole"),
        ("protected_well", "Protected well"),
        ("river", "River or pond"),
        ("vendor", "Water vendor"),
    ],
    "aid_types": [
        ("food", "Food"),
        ("cash", "Cash"),
        ("shelter", "Shelter"),
        ("health", "Health care"),
    ],
    "shocks": [
        ("drought", "Drought"),
        ("flood", "Flood"),
        ("conflict", "Conflict"),
        ("price_rise", "Food prices rising"),
        ("illness", "Illness in the household"),
        ("none", "None"),
        ("dont_know", "Don't know"),
    ],
}

_CONSENTED = "${consent} = 'yes'"
# (type, name, label, list, relevant, constraint, required)
_QUESTIONS: list[tuple[str, str, str, str | None, str | None, str | None, bool]] = [
    ("start", "start", "", None, None, None, False),
    ("end", "end", "", None, None, None, False),
    ("today", "today", "", None, None, None, False),
    ("select_one", "enumerator_id", "Enumerator", "enumerators", None, None, False),
    (
        "select_one",
        "consent",
        "Does the respondent agree to take part?",
        "yes_no",
        None,
        None,
        True,
    ),
    ("select_one", "region", "Region", "regions", _CONSENTED, None, True),
    (
        "integer",
        "hh_size",
        "How many people live in this household?",
        None,
        _CONSENTED,
        ". > 0",
        True,
    ),
    (
        "integer",
        "children_under_5",
        "How many of them are under 5?",
        None,
        _CONSENTED,
        ". >= 0",
        True,
    ),
    ("integer", "hh_head_age", "Age of the head of household", None, _CONSENTED, None, True),
    (
        "select_one",
        "hh_head_gender",
        "Gender of the head of household",
        "gender",
        _CONSENTED,
        None,
        True,
    ),
    (
        "select_one",
        "main_income_source",
        "Main source of income",
        "income_sources",
        _CONSENTED,
        None,
        True,
    ),
    (
        "decimal",
        "income_last_month",
        "Household income last month, in US dollars (-99 if they don't know)",
        None,
        _CONSENTED,
        None,
        True,
    ),
    (
        "integer",
        "meals_yesterday",
        "How many meals did the household eat yesterday?",
        None,
        _CONSENTED,
        ". >= 0",
        True,
    ),
    (
        "select_one",
        "water_source",
        "Main source of drinking water",
        "water_sources",
        _CONSENTED,
        None,
        True,
    ),
    (
        "select_one",
        "received_aid",
        "Has the household received aid in the last three months?",
        "yes_no_dk",
        _CONSENTED,
        None,
        True,
    ),
    (
        "select_multiple",
        "aid_types",
        "What aid?",
        "aid_types",
        "${received_aid} = 'yes'",
        None,
        True,
    ),
    (
        "select_multiple",
        "shocks",
        "Which shocks has the household faced this year?",
        "shocks",
        _CONSENTED,
        None,
        True,
    ),
    (
        "text",
        "comments",
        "Anything else the respondent wanted to say?",
        None,
        _CONSENTED,
        None,
        False,
    ),
]

# Checks of its own, as someone setting the survey up might write them.
CUSTOM_CHECKS = [
    (
        "More young children than people",
        "${children_under_5} > ${hh_size}",
        "${children_under_5} children under 5 in a household of ${hh_size}: check both answers.",
    ),
    (
        "Head of household younger than 15",
        "${hh_head_age} < 15",
        "The head of household is ${hh_head_age}: check the age, or who heads the household.",
    ),
    (
        '"None" ticked with a shock',
        "selected(${shocks}, 'none') and count-selected(${shocks}) > 1",
        '"None" is ticked along with another shock: ask which is right.',
    ),
]

_COMMENTS = [
    "Asked when the next distribution is.",
    "The roof was damaged in the last floods.",
    "Two children are not in school this term.",
    "They walk an hour to fetch water.",
    "Prices at the market doubled since the summer.",
    "The respondent was in a hurry.",
]


def _asset() -> dict[str, Any]:
    """The form as Kobo's API gives a project's, so it is read the way a real one is."""
    survey = []
    for index, (kind, name, label, list_name, relevant, constraint, required) in enumerate(
        _QUESTIONS
    ):
        row: dict[str, Any] = {"type": kind, "name": name, "$kuid": f"k{index}"}
        if label:
            row["label"] = [label]
        if list_name:
            row["select_from_list_name"] = list_name
        if relevant:
            row["relevant"] = relevant
        if constraint:
            row["constraint"] = constraint
        if required:
            row["required"] = True
        survey.append(row)
    choices = [
        {"list_name": list_name, "name": name, "label": [label], "$kuid": f"c{list_name}{index}"}
        for list_name, options in _CHOICES.items()
        for index, (name, label) in enumerate(options)
    ]
    return {"name": NAME, "content": {"translations": [None], "survey": survey, "choices": choices}}


def form() -> SurveyFormResponse:
    """The sample's form, in the shape a survey stores it."""
    schema = load_form_schema(_asset())
    stored = stored_form(schema)
    return SurveyFormResponse(
        asset_uid="sample",
        asset_name=NAME,
        languages=schema.languages,
        has_audit=schema.has_audit,
        survey=stored["survey"],
        choices=stored["choices"],
    )


def _working_days(today: date) -> list[date]:
    """The weekdays before today, oldest first."""
    days: list[date] = []
    day = today - timedelta(days=1)
    while len(days) < WORKING_DAYS:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    return list(reversed(days))


class _Interview:
    def __init__(self, enumerator: str, day: date, start: time, minutes: float) -> None:
        self.enumerator = enumerator
        self.day = day
        self.start = datetime.combine(day, start)
        self.end = self.start + timedelta(minutes=minutes)
        self.answers: dict[str, Any] = {}


def _schedule(rng: random.Random, today: date) -> list[_Interview]:
    days = _working_days(today)
    interviews = []
    for day in days:
        for enumerator in ENUMERATORS:
            for _ in range(rng.choice((1, 1, 2))):
                start = time(rng.randint(8, 15), rng.choice((0, 10, 20, 30, 40, 50)))
                rushed = enumerator == "E04" and rng.random() < 0.35
                minutes = rng.uniform(6, 10) if rushed else rng.uniform(30, 55)
                interviews.append(_Interview(enumerator, day, start, minutes))
    # Leila works the Saturday of the second week.
    saturday = next(d for d in days[5:] if d.weekday() == 4) + timedelta(days=1)
    interviews.extend(
        _Interview("E05", saturday, time(hour, 5), rng.uniform(32, 48)) for hour in (9, 11, 14)
    )
    # A test interview, before collection started.
    interviews.append(_Interview("E02", days[0] - timedelta(days=12), time(10, 0), 18))
    interviews.sort(key=lambda interview: interview.end)
    return interviews


def _answer(rng: random.Random, interview: _Interview) -> dict[str, Any]:
    enumerator = interview.enumerator
    hh_size = rng.choices(range(2, 10), weights=(6, 10, 14, 14, 12, 9, 6, 4))[0]
    shocks = rng.sample(
        ["drought", "flood", "conflict", "price_rise", "illness"], rng.randint(1, 2)
    )
    received = rng.choices(("yes", "no", "dont_know"), weights=(40, 55, 5))[0]
    unsure = enumerator == "E06" and rng.random() < 0.5
    income = math.exp(rng.gauss(4.9, 0.55))
    answers: dict[str, Any] = {
        "consent": "yes",
        "region": REGIONS[enumerator],
        "hh_size": hh_size,
        "children_under_5": rng.randint(0, min(3, hh_size - 1)),
        "hh_head_age": rng.randint(22, 74),
        "hh_head_gender": rng.choice(("female", "male")),
        "main_income_source": "dont_know"
        if unsure
        else rng.choices(
            ("farming", "livestock", "trade", "wage_labour", "remittances", "aid"),
            weights=(30, 15, 20, 20, 8, 7),
        )[0],
        "income_last_month": -99 if unsure else int(round(income / 5) * 5),
        "meals_yesterday": rng.choices((1, 2, 3), weights=(15, 50, 35))[0],
        "water_source": rng.choice(("piped", "borehole", "protected_well", "river", "vendor")),
        "received_aid": received,
        "shocks": " ".join(shocks) if rng.random() > 0.2 else "none",
    }
    if received == "yes":
        answers["aid_types"] = " ".join(
            rng.sample(["food", "cash", "shelter", "health"], rng.randint(1, 2))
        )
    if rng.random() < 0.15:
        answers["comments"] = rng.choice(_COMMENTS)
    return answers


# The planted problems, by the interview's place in the order.
def _plant(interviews: list[_Interview]) -> None:
    surveyed = [i for i in interviews if i.answers.get("consent") == "yes" and i.day.weekday() < 5]
    picks = iter(surveyed[5::9])

    def next_one() -> dict[str, Any]:
        return next(picks).answers

    for value in (25000, 18500):  # extra zeros
        next_one()["income_last_month"] = value
    next_one()["hh_size"] = 24
    for children, size in ((5, 3), (4, 2), (6, 4)):
        answers = next_one()
        answers["children_under_5"], answers["hh_size"] = children, size
    for age in (13, 14):
        next_one()["hh_head_age"] = age
    for shocks in ("none drought", "flood none", "dont_know flood", "drought dont_know"):
        next_one()["shocks"] = shocks
    next_one()["enumerator_id"] = ""  # nobody picked


def submissions(today: date) -> list[dict[str, Any]]:
    """The sample's submissions as Kobo gives them: answers as text, times with their offset."""
    rng = random.Random(SEED)
    interviews = _schedule(rng, today)
    for index, interview in enumerate(interviews):
        # Four refusals: consent, and nothing else.
        interview.answers = {"consent": "no"} if index % 37 == 11 else _answer(rng, interview)
    _plant(interviews)
    rows = []
    for number, interview in enumerate(interviews, start=1):
        received = interview.end - LOCAL + timedelta(minutes=rng.randint(2, 90))
        data = {
            "_id": number,
            "_uuid": str(uuid.UUID(int=rng.getrandbits(128), version=4)),
            "_submission_time": received.strftime("%Y-%m-%dT%H:%M:%S"),
            "start": interview.start.strftime("%Y-%m-%dT%H:%M:%S.000") + _OFFSET,
            "end": interview.end.strftime("%Y-%m-%dT%H:%M:%S.000") + _OFFSET,
            "today": interview.day.isoformat(),
            "enumerator_id": interview.enumerator,
        }
        data.update({key: str(value) for key, value in interview.answers.items()})
        rows.append(data)
    return rows


def is_sample(survey: SurveyConfig) -> bool:
    """Marked a sample, and without a Kobo project: a survey reading Kobo is never one."""
    return not survey.kobo_asset_id and bool((survey.config_data or {}).get(CONFIG_KEY))


def sample_ids(db: Session) -> set[Any]:
    """The sample surveys' ids. Only a survey without a Kobo project can be one."""
    return {
        survey_id
        for survey_id, config in db.query(SurveyConfig.survey_id, SurveyConfig.config_data).filter(
            SurveyConfig.kobo_asset_id.is_(None)
        )
        if isinstance(config, dict) and config.get(CONFIG_KEY)
    }


def _name(db: Session, user: User) -> str:
    taken = {
        name
        for (name,) in db.query(SurveyConfig.survey_name).filter(
            SurveyConfig.user_id == user.user_id
        )
    }
    name, number = NAME, 2
    while name in taken:
        name, number = f"{NAME} ({number})", number + 1
    return name


def add(db: Session, user: User, today: date | None = None) -> tuple[SurveyConfig, bool]:
    """
    The user's sample survey, made now if they have none: with its
    submissions, its suggested checks on and checks of its own, and a
    re-check of the submissions to come seconds after the commit. Returns it,
    and whether it is new. Committed.
    """
    existing = next(
        (
            survey
            for survey in db.query(SurveyConfig).filter(
                SurveyConfig.user_id == user.user_id, SurveyConfig.kobo_asset_id.is_(None)
            )
            # A test copy of a survey (services/test_copies.py) is marked with what it copies.
            if is_sample(survey) and (survey.config_data or {}).get(CONFIG_KEY) is True
        ),
        None,
    )
    if existing is not None:
        return existing, False

    today = today or datetime.now(UTC).date()
    days = _working_days(today)
    config = new_surveys.default_config(form())
    config["global_parameters"].update(
        data_collection_start_date=days[0].isoformat(),
        data_collection_end_date=(today + PERIOD_AFTER_TODAY).isoformat(),
    )
    config = suggested_checks.mark_new(config)
    config[CONFIG_KEY] = True
    survey = SurveyConfig(
        survey_name=_name(db, user),
        kobo_asset_id=None,
        kobo_api_url=None,
        config_data=config,
        user_id=user.user_id,
    )
    db.add(survey)
    db.flush()

    for data in submissions(today):
        received = datetime.fromisoformat(data["_submission_time"]).replace(tzinfo=UTC)
        end = datetime.fromisoformat(data["end"]).astimezone(UTC)
        db.add(
            SubmissionCurrent(
                _id=data["_id"],
                survey_id=survey.survey_id,
                _uuid=data["_uuid"],
                _submission_time=received,
                end=end,
                submission_data=data,
                data_quality_issues=[],
                qa_status="PENDING_APPROVAL",
            )
        )
    db.flush()

    for name, formula, message in CUSTOM_CHECKS:
        create_rule(
            db,
            survey,
            user,
            rule_name=name,
            rule_data={"syntax": "xlsform", "check_expression": formula, "issue": message},
            source="manual",
        )
    db.flush()

    # As a new survey does once its data is in; this also asks for the re-check.
    found = suggested_checks.suggest(db, survey)
    ticked = [item.key for item in found.items if item.ticked]
    suggested_checks.turn_on(db, survey, found, ticked, user=None, automatic=True)
    app_events.record(db, app_events.SAMPLE_SURVEY_ADDED, user=user, survey_id=survey.survey_id)
    db.commit()
    db.refresh(survey)
    return survey, True
