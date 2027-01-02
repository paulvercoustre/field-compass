"""
Suggested checks: the checks a survey has off, with their limits read from its
own submissions, and how many submissions each would flag.

New surveys used to start with every check off, so every submission showed as
clean, which reads as "your data is fine". Here the app works out from the
submissions already in which checks make sense, with what limits, and what
each would flag. Settings › Quality checks lists them, ticked unless one would
flag more than a tenth of the submissions, and a survey made after this
shipped turns the ticked ones on by itself, once, after a pull brings in
enough submissions (``turn_on_automatically``).

Limits come from the data, never from a guess (the thresholds are explained
where they are defined):

- **Interview too short**: a third of the median length, rounded down to
  5 minutes, at least 5.
- **Weekend**: the weekdays with almost no interviews. Never assumed to be
  Saturday and Sunday: Afghanistan's weekend is Friday, much of the Middle
  East's is Friday and Saturday.
- **Office hours**: about the 1st to the 99th percentile of start times,
  widened to whole hours.
- **Outliers**: numeric questions answered at least 30 times, with each
  question's limits set from its answers (automatic_outlier_limits).

Every candidate is counted in one HFCEngine pass over the stored submissions,
with the candidates' settings laid over the survey's, capped like "Test on my
data" (rules/preview.py). Each issue goes to its check by
``built_in_check_of``; a form rule's, by its check id.

What happened is kept in the survey's config, under ``suggested_checks``:
whether the survey may turn checks on by itself (``auto``, set when it is
made), "Skip for now", and the last turn-on: when, whether automatic, what,
what each flagged, and what it changed, for Undo.
"""

from __future__ import annotations

import copy
import logging
import math
import statistics
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from datetime import time as clock
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from database.models import SubmissionCurrent, SurveyConfig, User, ValidationRule
from etl.dk_utils import (
    build_eligible_dk_question_index,
    dk_numeric_codes,
    dk_string_tokens,
    dk_text_answers,
)
from etl.duration import interview_minutes, interview_time_fields
from etl.hfc_engine import MIN_OUTLIER_ANSWERS, HFCEngine, _parse_date, _parse_time
from forms.answers import find_answer
from forms.schema import FormSchema, Question
from linter.adopt import adopt_findings
from linter.auto_rules import rule_name_for
from linter.engine import run_lint
from linter.form_source import SurveyForm, load_survey_form
from linter.models import LintContext, LintFinding, survey_label_language
from linter.questions import has_vocabulary, question_search_text
from rules.validate import repeat_of
from services import app_events, kobo_updates
from services.check_names import BUILT_IN_NAMES, FORM_CHECK_NAMES, OUTLIER_NAME
from services.survey_config import (
    built_in_check_of,
    built_in_checks,
    get_core_identifier,
    get_global_parameters,
    has_checks_on,
)

logger = logging.getLogger(__name__)

# Where the survey's config keeps what happened. Written only here, and kept
# when the settings page saves the rest of the config (routers/surveys.py).
CONFIG_KEY = "suggested_checks"

# --- How much is read ----------------------------------------------------------
#
# The newest 20,000 submissions and 8 seconds of checking, as "Test on my
# data": beyond that the counts say they are of the submissions checked.
MAX_ROWS = 20_000
DEADLINE_SECONDS = 8.0

# Ticked unless it would flag more than a tenth of the submissions: past that,
# a check mostly says its limit doesn't fit this survey, and someone should
# look before it marks a tenth of their data.
TICK_UP_TO = 0.10

# A new survey turns checks on by itself once it has this many submissions:
# the 30 answers outliers need (below), and enough interviews for a median
# length that a few odd ones don't move. Below it every suggestion would rest
# on a handful of interviews. Tried again when the survey has twice as many,
# if nothing could be turned on the first time.
AUTO_MIN_SUBMISSIONS = 30

# --- Interview too short -------------------------------------------------------
#
# A third of the median, rounded down to 5 minutes, at least 5: an interview
# that took a third of the usual time skipped most of it. From 20 measured
# interviews, so one odd interview doesn't move the median.
MIN_DURATIONS = 20
SHORT_STEP_MINUTES = 5
SHORT_MIN_MINUTES = 5

# --- Too many "don't know" ------------------------------------------------------
DK_THRESHOLD = 30

# --- Number far from the rest ------------------------------------------------------
#
# Automatic limits (etl/hfc_engine.py). The threshold is what someone who then
# picks IQR starts from: × 3, "far out", since 1.5 flags a few percent of any
# skewed answer.
OUTLIER_METHOD = "auto"
OUTLIER_THRESHOLD = 3
MAX_OUTLIER_QUESTIONS = 10
OUTLIER_TYPES = frozenset({"integer", "decimal", "range"})
# Numbers that name something rather than count it: a phone number or a code
# far from the others is not a mistake.
_IDENTIFIER_WORDS = ("id", "identifier", "phone", "telephone", "code", "latitude", "longitude")

# --- Interview on a weekend --------------------------------------------------------
#
# A weekday is a day off when it has under 3% of the interviews: a working day
# has around a sixth of them (a fifth with two days off), so 3% is a day
# teams almost never work, with room for the odd catch-up interview, which is
# what the check is there to flag. Read once there are 50 interviews over two
# weeks or more: every weekday has then come round at least twice, and a
# working day with 1 interview in 50 would be very unlikely. At most two days:
# more than that is fieldwork that happened in bursts, not a weekend.
WEEKEND_MIN_INTERVIEWS = 50
WEEKEND_MIN_SPAN_DAYS = 14
WEEKEND_QUIET_SHARE = 0.03
WEEKEND_MAX_DAYS = 2
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

# --- Outside office hours --------------------------------------------------------
#
# From the 1st to the 99th percentile of start times, widened to whole hours
# (07:42 to 17:55 becomes 07:00 to 18:00): the edges are where teams start and
# stop, so the check flags what is outside them, not a fixed 2% of
# interviews. From 50 interviews on 5 days or more. Not suggested when the
# hours cover most of the day (teams that work evenings and nights).
OFFICE_MIN_INTERVIEWS = 50
OFFICE_MIN_DAYS = 5
OFFICE_LOW, OFFICE_HIGH = 0.01, 0.99
OFFICE_MAX_HOURS = 18

# --- The form's own rules ---------------------------------------------------------
FORM_KEY_PREFIX = "form:"
_FORM_RULES: dict[str, tuple[str, str]] = {
    # The lint check: its why for one question and for several. Its title is its name.
    "missing_required": (
        "A question in your form that identifies the interview can be left blank.",
        "{n} questions in your form that identify the interview can be left blank.",
    ),
    "unbounded_numeric": (
        "A number question in your form accepts any number.",
        "{n} number questions in your form accept any number.",
    ),
    "unbounded_date": (
        "A date question in your form accepts any date.",
        "{n} date questions in your form accept any date.",
    ),
    "dk_not_exclusive": (
        "A question in your form lets “don't know” be ticked with a real answer.",
        "{n} questions in your form let “don't know” be ticked with a real answer.",
    ),
}


@dataclass
class Suggestion:
    key: str
    title: str
    why: str
    # The setting, said plainly: "Under 15 minutes".
    setting: str
    # What it writes in the survey's config, by section.
    settings: dict[str, dict[str, Any]] = field(default_factory=dict)
    # The form's rules it adopts.
    findings: list[LintFinding] = field(default_factory=list)
    flagged: int = 0
    ticked: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "why": self.why,
            "setting": self.setting,
            "settings": self.settings,
            "rules": [rule_name_for(f.check_id, f.question_path) for f in self.findings],
            "flagged": self.flagged,
            "ticked": self.ticked,
        }


@dataclass
class Suggestions:
    # How many submissions the counts are of.
    submissions: int
    truncated: bool
    items: list[Suggestion]

    def by_key(self) -> dict[str, Suggestion]:
        return {item.key: item for item in self.items}


@dataclass
class _Row:
    uuid: str
    data: dict[str, Any]
    # Not Approved: checked, but not used to read the limits.
    rejected: bool


# --- The survey's state ------------------------------------------------------------


def state_of(survey: SurveyConfig) -> dict[str, Any]:
    raw = (survey.config_data or {}).get(CONFIG_KEY)
    return dict(raw) if isinstance(raw, dict) else {}


def _save_state(survey: SurveyConfig, state: dict[str, Any]) -> None:
    config = dict(survey.config_data or {})
    config[CONFIG_KEY] = state
    survey.config_data = config


def mark_new(config_data: dict[str, Any] | None) -> dict[str, Any]:
    """
    A new survey's config: it may turn checks on by itself, and starts from
    the new defaults (survey_config.NEW_SURVEY_DEFAULTS). Existing surveys never do.
    """
    config = dict(config_data or {})
    config[CONFIG_KEY] = {"auto": True}
    return config


# What a turn-on record keeps only for Undo.
_FOR_UNDO = ("previous", "applied", "rules")


def public_state(survey: SurveyConfig) -> dict[str, Any]:
    """What the screens show: Skip for now, and the last turn-on without what Undo needs."""
    state = state_of(survey)
    turned_on = state.get("turned_on")
    return {
        "skipped": bool(state.get("skipped_at")),
        "turned_on": (
            {key: value for key, value in turned_on.items() if key not in _FOR_UNDO}
            if isinstance(turned_on, dict) and not state.get("undone_at")
            else None
        ),
    }


# --- Reading the limits from the data -------------------------------------------------


def _number(value: Any) -> float | None:
    """A numeric answer as HFCEngine reads it; None for anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str) and value.strip():
        try:
            number = float(value)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _minutes(value: float) -> str:
    return f"{round(value)} minute" + ("" if round(value) == 1 else "s")


def too_short_limit(minutes: Iterable[float]) -> int | None:
    """A third of the median length, rounded down to 5 minutes, at least 5; None with too few."""
    lengths = [m for m in minutes if m > 0]
    if len(lengths) < MIN_DURATIONS:
        return None
    third = statistics.median(lengths) / 3
    return max(SHORT_MIN_MINUTES, int(third // SHORT_STEP_MINUTES) * SHORT_STEP_MINUTES)


def _too_short(rows: list[_Row], config_data: dict[str, Any]) -> Suggestion | None:
    start_field, end_field = interview_time_fields(config_data)
    lengths = []
    for row in rows:
        minutes, _ = interview_minutes(row.data, start_field, end_field)
        if minutes is not None and minutes > 0:
            lengths.append(minutes)
    limit = too_short_limit(lengths)
    if limit is None:
        return None
    q1, _, q3 = statistics.quantiles(lengths, n=4)
    usual = (
        f"Most take about {_minutes(q1)}"
        if round(q1) == round(q3)
        else f"Most take {round(q1)} to {_minutes(q3)}"
    )
    return Suggestion(
        key="duration_too_short",
        title=BUILT_IN_NAMES["duration_too_short"],
        why=f"{usual}. One under {limit} minutes was probably rushed.",
        setting=f"Under {limit} minutes",
        settings={"global_parameters": {"min_survey_duration_minutes": limit}},
    )


def _has_dk_codes(config_data: dict[str, Any]) -> bool:
    special_values = config_data.get("special_values") or {}
    eligible = build_eligible_dk_question_index(config_data)
    if dk_string_tokens(special_values) or dk_numeric_codes(special_values):
        return bool(eligible.eligible_question_names)
    return bool(dk_text_answers(special_values) and eligible.text_names)


def _dk() -> Suggestion:
    return Suggestion(
        key="dk_percentage_high",
        title=BUILT_IN_NAMES["dk_percentage_high"],
        why=f"An interview where over {DK_THRESHOLD}% of the answers are “don't know” "
        "may not have been asked properly.",
        setting=f"Over {DK_THRESHOLD}% of answers",
        settings={
            "quality_checks": {
                "flag_dk_percentage": True,
                "dk_percentage_threshold": DK_THRESHOLD,
            }
        },
    )


def _looks_like_identifier(question: Question) -> bool:
    return has_vocabulary(question_search_text(question), _IDENTIFIER_WORDS)


def outlier_questions(
    schema: FormSchema, data: Iterable[dict[str, Any]], dk_codes: list[int | float]
) -> list[str]:
    """
    Numeric questions answered at least 30 times, most answered first, up to
    10. Questions in repeats are left out: the check reads one answer per
    submission. So are numbers that name something (phone numbers, codes).
    """
    questions = [
        q
        for q in schema.questions
        if q.type in OUTLIER_TYPES and q.name and not repeat_of(q) and not _looks_like_identifier(q)
    ]
    if not questions:
        return []
    answered: Counter[str] = Counter()
    for submission in data:
        for question in questions:
            number = _number(find_answer(submission, question.name)[0])
            if number is not None and number not in dk_codes:
                answered[question.name] += 1
    order = {q.name: index for index, q in enumerate(questions)}
    enough = [name for name, count in answered.items() if count >= MIN_OUTLIER_ANSWERS]
    enough.sort(key=lambda name: (-answered[name], order[name]))
    return enough[:MAX_OUTLIER_QUESTIONS]


def _outliers(names: list[str], schema: FormSchema, language: str | None) -> Suggestion | None:
    if not names:
        return None
    labels = []
    for name in names:
        question = schema.get(name)
        labels.append(question.label_for(language) if question else name)
    shown = ", ".join(labels[:3]) + (f" and {len(labels) - 3} more" if len(labels) > 3 else "")
    count = f"{len(names)} question" + ("" if len(names) == 1 else "s")
    return Suggestion(
        key="outliers",
        title=OUTLIER_NAME,
        why=f"A number far outside what others answered is often a typo. On {count}: {shown}.",
        setting=f"{count}, limits set from the answers",
        settings={
            "quality_checks": {
                "flag_outliers": True,
                "outlier_variables": names,
                "outlier_log_transform_variables": [],
                "outlier_method": OUTLIER_METHOD,
                "outlier_threshold": OUTLIER_THRESHOLD,
            }
        },
    )


def _day_text(day: date) -> str:
    return f"{day.day} {day.strftime('%b %Y')}"


def _out_of_period(config_data: dict[str, Any]) -> Suggestion | None:
    params = get_global_parameters(config_data)
    start = _parse_date(params.data_collection_start_date)
    end = _parse_date(params.data_collection_end_date)
    if start and end:
        period = f"from {_day_text(start)} to {_day_text(end)}"
    elif start:
        period = f"from {_day_text(start)}"
    elif end:
        period = f"until {_day_text(end)}"
    else:
        return None
    return Suggestion(
        key="date_out_of_range",
        title=BUILT_IN_NAMES["date_out_of_range"],
        why=f"Your survey runs {period}: an interview dated outside it is worth a look.",
        setting=period[0].upper() + period[1:],
        settings={"quality_checks": {"flag_out_of_period": True}},
    )


def weekend_days(dates: Iterable[date]) -> list[int] | None:
    """
    The weekdays with almost no interviews (Monday is 0), or None when there
    is too little to tell or no such day. See WEEKEND_QUIET_SHARE.
    """
    days = list(dates)
    if len(days) < WEEKEND_MIN_INTERVIEWS:
        return None
    if (max(days) - min(days)).days + 1 < WEEKEND_MIN_SPAN_DAYS:
        return None
    per_day = Counter(day.weekday() for day in days)
    quiet = [d for d in range(7) if per_day[d] < WEEKEND_QUIET_SHARE * len(days)]
    if not quiet or len(quiet) > WEEKEND_MAX_DAYS:
        return None
    return quiet


def _plural_days(days: list[int]) -> str:
    names = [f"{DAY_NAMES[d]}s" for d in days]
    return " and ".join(names)


def _weekend(rows: list[_Row], config_data: dict[str, Any]) -> Suggestion | None:
    date_field = get_core_identifier(config_data, "date_interview")
    if not date_field:
        return None
    dates = [
        day
        for row in rows
        if not row.rejected and (day := _parse_date(find_answer(row.data, date_field)[0]))
    ]
    days = weekend_days(dates)
    if days is None:
        return None
    quiet = sum(1 for day in dates if day.weekday() in days)
    return Suggestion(
        key="interview_on_weekend",
        title=BUILT_IN_NAMES["interview_on_weekend"],
        why=f"Few interviews on {_plural_days(days)}: {quiet} of {len(dates)}.",
        setting=" and ".join(DAY_NAMES[d] for d in days),
        settings={"quality_checks": {"flag_weekend": True, "weekend_days": days}},
    )


def _seconds(moment: clock) -> int:
    return moment.hour * 3600 + moment.minute * 60 + moment.second


def office_hours(starts: Iterable[clock], days: int) -> tuple[str, str] | None:
    """
    From about the 1st to the 99th percentile of start times, widened to whole
    hours; None with too little data, or hours covering most of the day.
    """
    seconds = sorted(_seconds(moment) for moment in starts)
    if len(seconds) < OFFICE_MIN_INTERVIEWS or days < OFFICE_MIN_DAYS:
        return None
    last = len(seconds) - 1
    low = seconds[math.floor(OFFICE_LOW * last)]
    high = seconds[math.ceil(OFFICE_HIGH * last)]
    first_hour = low // 3600
    end_hour = math.ceil(high / 3600)
    if end_hour - first_hour > OFFICE_MAX_HOURS:
        return None
    end = "23:59" if end_hour >= 24 else f"{end_hour:02d}:00"
    return f"{first_hour:02d}:00", end


def _office_hours(rows: list[_Row], config_data: dict[str, Any]) -> Suggestion | None:
    start_field, _ = interview_time_fields(config_data)
    starts: list[clock] = []
    days: set[date] = set()
    for row in rows:
        if row.rejected:
            continue
        value = find_answer(row.data, start_field)[0]
        started = _parse_time(value)
        if started is None:
            continue
        starts.append(started)
        if day := _parse_date(value):
            days.add(day)
    hours = office_hours(starts, len(days))
    if hours is None:
        return None
    start, end = hours
    return Suggestion(
        key="interview_out_of_office_hours",
        title=BUILT_IN_NAMES["interview_out_of_office_hours"],
        why=f"Almost every interview starts between {start} and {end}.",
        setting=f"Starts before {start} or after {end}",
        settings={
            "quality_checks": {
                "flag_office_hours": True,
                "office_hours_start": start,
                "office_hours_end": end,
            }
        },
    )


def _form_rules(
    db: Session, survey: SurveyConfig, survey_form: SurveyForm, language: str | None
) -> list[Suggestion]:
    """The form's own rules, one suggestion for each kind, leaving out those adopted already."""
    if survey_form.schema.is_empty:
        return []
    report = run_lint(
        survey_form.schema,
        ctx=LintContext(config_data=survey.config_data, language=language),
        form_logic_missing=survey_form.logic_missing,
    )
    existing = {
        name
        for (name,) in db.query(ValidationRule.rule_name).filter(
            ValidationRule.survey_id == survey.survey_id
        )
    }
    enumerator = (get_core_identifier(survey.config_data, "enumerator") or "").rsplit("/", 1)[-1]
    by_kind: dict[str, list[LintFinding]] = {}
    for finding in report.findings:
        if not finding.auto_rule or finding.check_id not in _FORM_RULES:
            continue
        if rule_name_for(finding.check_id, finding.question_path) in existing:
            continue
        if (
            finding.check_id == "missing_required"
            and (finding.question_path or "").rsplit("/", 1)[-1] == enumerator
        ):
            continue  # "Missing enumerator" always runs
        by_kind.setdefault(finding.check_id, []).append(finding)
    suggestions = []
    for kind, findings in by_kind.items():
        one, several = _FORM_RULES[kind]
        n = len(findings)
        suggestions.append(
            Suggestion(
                key=FORM_KEY_PREFIX + kind,
                title=FORM_CHECK_NAMES[kind],
                why=one if n == 1 else several.format(n=n),
                setting=f"{n} question" + ("" if n == 1 else "s"),
                findings=findings,
            )
        )
    return suggestions


# --- Counting ------------------------------------------------------------------------


def _overlay(config_data: dict[str, Any], items: Iterable[Suggestion]) -> dict[str, Any]:
    """The survey's config with every suggestion's settings laid over it."""
    config = copy.deepcopy(config_data)
    for item in items:
        for section, values in item.settings.items():
            current = config.get(section)
            config[section] = {**(current if isinstance(current, dict) else {}), **values}
    return config


def _transient_rules(survey: SurveyConfig, items: Iterable[Suggestion]) -> dict[str, Any]:
    """The form's rules as unsaved rules, by the check id their issues carry."""
    rules: dict[str, Any] = {}
    for item in items:
        for finding in item.findings:
            rule_data = dict(finding.auto_rule or {})
            rule = ValidationRule(
                rule_id=uuid4(),
                survey_id=survey.survey_id,
                rule_name=rule_name_for(finding.check_id, finding.question_path),
                rule_data=rule_data,
                is_active=True,
            )
            rules[str(rule_data.get("check_id") or rule.rule_name)] = (rule, item.key)
    return rules


def _count(
    db: Session, survey: SurveyConfig, rows: list[_Row], items: list[Suggestion]
) -> tuple[int, bool]:
    """
    Run every suggestion at once over the rows, and set each one's ``flagged``.
    Returns how many rows were checked and whether time ran out first.
    """
    shadow = SurveyConfig(
        survey_id=survey.survey_id,
        survey_name=survey.survey_name,
        kobo_asset_id=survey.kobo_asset_id,
        config_data=_overlay(survey.config_data or {}, items),
    )
    engine = HFCEngine(db, shadow)
    # The baseline a pull uses (all but Not Approved), from the rows read already.
    engine.precompute_outlier_statistics(row.data for row in reversed(rows) if not row.rejected)
    rules = _transient_rules(survey, items)
    engine.use_rules([rule for rule, _ in rules.values()])
    keys = {item.key for item in items}
    flagged: dict[str, int] = dict.fromkeys(keys, 0)

    deadline = time.monotonic() + DEADLINE_SECONDS
    checked = 0
    for row in rows:
        if checked and time.monotonic() > deadline:
            break
        checked += 1
        hit: set[str] = set()
        for issue in engine.run_checks(row.data, row.uuid):
            key = built_in_check_of(issue.check)
            if key is None and issue.check in rules:
                key = rules[issue.check][1]
            if key in keys:
                hit.add(key)
        for key in hit:
            flagged[key] += 1

    for item in items:
        item.flagged = flagged[item.key]
        item.ticked = checked > 0 and item.flagged <= TICK_UP_TO * checked
    return checked, checked < len(rows)


def _read_rows(db: Session, survey: SurveyConfig) -> tuple[list[_Row], bool]:
    rows = (
        db.query(
            SubmissionCurrent._uuid,
            SubmissionCurrent.submission_data,
            SubmissionCurrent.kobo_validation_status,
        )
        .filter(SubmissionCurrent.survey_id == survey.survey_id)
        .order_by(SubmissionCurrent._submission_time.desc(), SubmissionCurrent._id.desc())
        .limit(MAX_ROWS + 1)
        .all()
    )
    truncated = len(rows) > MAX_ROWS
    return [
        _Row(uuid=uuid or "", data=data or {}, rejected=status == "Not Approved")
        for uuid, data, status in rows[:MAX_ROWS]
    ], truncated


def _off(survey: SurveyConfig) -> set[str]:
    return {key for key, on in built_in_checks(survey.config_data) if not on}


def suggest(
    db: Session, survey: SurveyConfig, fetch_live: Any = None, *, count: bool = True
) -> Suggestions:
    """
    The checks this survey has off that its data supports, each with its
    settings and how many of the stored submissions it would flag.
    ``fetch_live`` reads the form from Kobo when the stored one has no logic.
    Without ``count``, only the settings: quick, for a page that fills in a
    check someone turns on by hand.
    """
    config_data = survey.config_data or {}
    rows, truncated = _read_rows(db, survey)
    usable = [row for row in rows if not row.rejected]
    off = _off(survey)
    survey_form = load_survey_form(survey, fetch_live)
    schema = survey_form.schema
    language = survey_label_language(config_data, schema.languages)

    candidates: list[Suggestion | None] = []
    if "duration_too_short" in off:
        candidates.append(_too_short(usable, config_data))
    if "dk_percentage_high" in off and _has_dk_codes(config_data):
        candidates.append(_dk())
    if "outliers" in off:
        names = outlier_questions(
            schema,
            (row.data for row in usable),
            dk_numeric_codes(config_data.get("special_values")),
        )
        candidates.append(_outliers(names, schema, language))
    if "date_out_of_range" in off and get_core_identifier(config_data, "date_interview"):
        candidates.append(_out_of_period(config_data))
    if "interview_on_weekend" in off:
        candidates.append(_weekend(rows, config_data))
    if "interview_out_of_office_hours" in off:
        candidates.append(_office_hours(rows, config_data))
    items = [item for item in candidates if item is not None]
    items.extend(_form_rules(db, survey, survey_form, language))

    if not count or not rows or not items:
        for item in items:
            item.flagged, item.ticked = 0, not rows
        return Suggestions(submissions=0, truncated=truncated, items=items)
    checked, stopped = _count(db, survey, rows, items)
    return Suggestions(submissions=checked, truncated=truncated or stopped, items=items)


# --- Turning them on ---------------------------------------------------------------------


def _missing() -> dict[str, bool]:
    """How ``previous`` says a setting wasn't in the config."""
    return {"missing": True}


def turn_on(
    db: Session,
    survey: SurveyConfig,
    suggestions: Suggestions,
    keys: Iterable[str],
    *,
    user: User | None,
    automatic: bool = False,
) -> dict[str, Any]:
    """
    Turn these suggestions on: their settings into the survey's config, the
    form's rules adopted, and a record of it for the screens and Undo. Then
    the stored submissions are checked again (``kobo_updates.update_soon``).
    The caller commits; adopting the form's rules commits on its way
    (linter/adopt.py). Returns the record.
    """
    wanted = set(keys)
    chosen = [item for item in suggestions.items if item.key in wanted]
    config = dict(survey.config_data or {})
    previous: dict[str, dict[str, Any]] = {}
    applied: dict[str, dict[str, Any]] = {}
    for item in chosen:
        for section, values in item.settings.items():
            current = config.get(section)
            current = dict(current) if isinstance(current, dict) else {}
            kept = previous.setdefault(section, {})
            for name, value in values.items():
                kept.setdefault(name, current[name] if name in current else _missing())
                current[name] = value
            applied.setdefault(section, {}).update(values)
            config[section] = current
    survey.config_data = config

    existing = {
        name
        for (name,) in db.query(ValidationRule.rule_name).filter(
            ValidationRule.survey_id == survey.survey_id
        )
    }
    findings = [finding for item in chosen for finding in item.findings]
    adopted = adopt_findings(db, survey.survey_id, findings) if findings else []
    created = [str(rule.rule_id) for rule in adopted if rule.rule_name not in existing]

    record = {
        # To the microsecond, as last_validated_at: a check made earlier in the
        # same second must still count as made before (not_checked_since_turned_on).
        "at": datetime.utcnow().isoformat(timespec="microseconds") + "Z",
        "automatic": automatic,
        "by": str(user.user_id) if user is not None else None,
        "submissions": suggestions.submissions,
        "checks": [
            {"key": item.key, "title": item.title, "setting": item.setting, "flagged": item.flagged}
            for item in chosen
        ],
        "previous": previous,
        "applied": applied,
        "rules": created,
    }
    state = state_of(survey)
    state["turned_on"] = record
    state.pop("undone_at", None)
    _save_state(survey, state)
    survey.updated_at = datetime.utcnow()

    if chosen:
        app_events.record_checks_on(db, user, survey, automatic=automatic)
        _check_again(db, survey)
    return record


def _check_again(db: Session, survey: SurveyConfig) -> None:
    """
    Every stored submission is checked again at the next update, soon: its
    record of what it was checked under is cleared, so it is re-checked even
    where a setting is not part of that record (the collection-dates switch).
    """
    db.query(SubmissionCurrent).filter(SubmissionCurrent.survey_id == survey.survey_id).update(
        {SubmissionCurrent.validation_rule_hash: None}, synchronize_session=False
    )
    kobo_updates.update_soon(db, survey)


def undo(db: Session, survey: SurveyConfig) -> bool:
    """
    Turn off what the last turn-on turned on: each setting back to what it was,
    unless someone changed it since, and the rules it made deleted. False when
    there is nothing to undo. Not committed.
    """
    state = state_of(survey)
    record = state.get("turned_on")
    if not isinstance(record, dict) or state.get("undone_at"):
        return False
    config = dict(survey.config_data or {})
    for section, values in (record.get("previous") or {}).items():
        current = config.get(section)
        current = dict(current) if isinstance(current, dict) else {}
        applied = (record.get("applied") or {}).get(section) or {}
        for name, before in values.items():
            if name in applied and current.get(name) != applied[name]:
                continue  # changed since: theirs now
            if before == _missing():
                current.pop(name, None)
            else:
                current[name] = before
        config[section] = current
    survey.config_data = config

    rule_ids = [UUID(rule_id) for rule_id in record.get("rules") or []]
    if rule_ids:
        at = (
            datetime.fromisoformat(str(record["at"]).removesuffix("Z"))
            if record.get("at")
            else None
        )
        rules = (
            db.query(ValidationRule)
            .filter(
                ValidationRule.survey_id == survey.survey_id,
                ValidationRule.rule_id.in_(rule_ids),
            )
            .all()
        )
        for rule in rules:
            updated = (
                rule.updated_at.astimezone(UTC).replace(tzinfo=None)
                if rule.updated_at is not None and rule.updated_at.tzinfo is not None
                else rule.updated_at
            )
            if at is not None and updated is not None and updated > at:
                continue  # edited since: theirs now
            db.delete(rule)
    state = state_of(survey)
    state["undone_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    _save_state(survey, state)
    survey.updated_at = datetime.utcnow()
    _check_again(db, survey)
    return True


def not_checked_since_turned_on(db: Session, survey: SurveyConfig) -> set[int]:
    """
    Submissions not checked since suggested checks were turned on: they look
    clean only because the checks haven't run on them yet, so "Approve N
    clean" leaves them until they have (routers/submissions.py).
    """
    record = public_state(survey)["turned_on"]
    if not record or not record.get("checks"):
        return set()
    # Naive UTC, as the pipeline writes last_validated_at.
    at = datetime.fromisoformat(str(record["at"]).removesuffix("Z"))
    rows = db.query(SubmissionCurrent._id).filter(
        SubmissionCurrent.survey_id == survey.survey_id,
        or_(
            SubmissionCurrent.last_validated_at.is_(None),
            SubmissionCurrent.last_validated_at < at,
        ),
    )
    return {submission_id for (submission_id,) in rows}


def skip(survey: SurveyConfig, user: User) -> None:
    """Skip for now: remembered, and the survey no longer turns checks on by itself. Not committed."""
    state = state_of(survey)
    state["skipped_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    state["skipped_by"] = str(user.user_id)
    _save_state(survey, state)


# --- By itself, after a pull ------------------------------------------------------------


def _waiting(survey: SurveyConfig) -> bool:
    """The cheap part: a new survey that hasn't turned checks on, been skipped, or tried lately."""
    state = state_of(survey)
    return bool(state.get("auto")) and not state.get("turned_on") and not state.get("skipped_at")


def turns_on_by_itself(survey: SurveyConfig) -> bool:
    """Whether the survey will turn its ticked suggestions on by itself, once it has enough submissions."""
    return _waiting(survey) and not has_checks_on(survey)


def live_form(survey: SurveyConfig, user: User) -> Any:
    """The live form reader, for a survey stored before forms kept their logic (as the linter reads it)."""
    from etl.kobo_fetcher import KoboFetcher
    from services.auth import get_user_kobo_token
    from services.kobo_servers import on_survey_server, survey_server

    token = get_user_kobo_token(user)
    if token and on_survey_server(survey, user):
        return KoboFetcher(api_token=token, api_url=survey_server(survey)).get_asset_info
    return None


def turn_on_automatically(db: Session, survey_id: UUID) -> dict[str, Any] | None:
    """
    After a pull stored submissions: a survey made since this shipped, with no
    check on and nobody having chosen "Skip for now", turns on the ticked
    suggestions once it has enough submissions. Once: then never again, even
    after Undo. Returns the record, or None. Committed.
    """
    survey = db.get(SurveyConfig, survey_id)
    if survey is None or not _waiting(survey):
        return None
    if has_checks_on(survey):
        return None
    count = (
        db.query(func.count(SubmissionCurrent._id))
        .filter(SubmissionCurrent.survey_id == survey.survey_id)
        .scalar()
    ) or 0
    tried = state_of(survey).get("tried_at_count") or 0
    if count < AUTO_MIN_SUBMISSIONS or (tried and count < 2 * tried):
        return None

    suggestions = suggest(db, survey)
    ticked = [item.key for item in suggestions.items if item.ticked]
    if not ticked:
        state = state_of(survey)
        state["tried_at_count"] = count
        _save_state(survey, state)
        db.commit()
        return None
    record = turn_on(db, survey, suggestions, ticked, user=None, automatic=True)
    db.commit()
    logger.info(
        "Turned on %s suggested checks for survey %s from %s submissions",
        len(ticked),
        survey.survey_id,
        suggestions.submissions,
    )
    return record
