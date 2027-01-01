"""
A survey's settings as an assistant reads and changes them
(mcp_server/setup_tools.py): the identifiers, the "don't know" codes and
options, the collection period, the collection targets, the interview length,
and the built-in checks.

Changes are checked the way the settings page checks them, and stored the way
it stores them: a check's values are saved with its switch, as the page saves
a section's keys together (frontend/utils/qualityCheckSettings.ts), and the
stored submissions are checked again soon after (``save``). Targets are stored
as frontend/hooks/useCollectionTargets.ts stores them: one way of setting them
replaces another. AI review and open answers stay on the settings page.

Only a survey's owner changes its settings, as on the page.
"""

from __future__ import annotations

import copy
import math
import re
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database.models import SurveyConfig, User
from etl.dk_utils import dk_numeric_codes, normalize_text_answer
from linter.form_source import schema_from_payload
from services import app_events, kobo_updates
from services.progress import targets_by_combination
from services.survey_config import (
    SAMPLING_MODE_BY_VARIABLE,
    SAMPLING_MODE_NONE,
    SAMPLING_MODE_TOTAL,
    SAMPLING_MODE_UPLOADED,
    QualityChecks,
    built_in_checks,
    get_global_parameters,
    get_quality_checks,
    get_sampling_mode,
    get_sampling_variable,
    get_targets_by_value,
    get_total_target,
    outlier_method_to_turn_on,
)

IDENTIFIERS = ("enumerator", "consent", "date_interview", "start_time", "end_time")
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
# The questions an outlier check can read, as the settings page offers them.
_NUMERIC_TYPES = ("integer", "decimal", "calculate")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_MAX_MINUTES = 24 * 60
_MAX_TARGET = 1_000_000
# Groups read back; one can set as many.
_MAX_GROUPS = 500
# The column of a targets file that holds the target (services/progress.py).
_TARGET_COLUMN = "target"

Number = int | float


# --- What can be changed -------------------------------------------------------------
# Each field left out is left as it is. Fields given as null or "" clear the value.


class Identifiers(BaseModel):
    enumerator: str | None = Field(None, max_length=255, description="The enumerator ID question")
    consent: str | None = Field(None, max_length=255, description="The consent question")
    date_interview: str | None = Field(None, max_length=255, description="The interview date")
    start_time: str | None = Field(None, max_length=255, description="The interview's start time")
    end_time: str | None = Field(None, max_length=255, description="The interview's end time")


class DontKnow(BaseModel):
    numeric_codes: list[Number] | None = Field(
        None,
        max_length=20,
        description="Numbers that mean don't know in number answers, e.g. [-99, -999]; [] for none",
    )
    answer_options: list[str] | None = Field(
        None,
        max_length=50,
        description="Answer options that mean don't know, by their name (code), not their label",
    )
    text_answers: list[Annotated[str, Field(max_length=100)]] | None = Field(
        None,
        max_length=50,
        description=(
            "Whole answers typed in text questions that mean don't know, e.g. "
            "['dk', 'ne sait pas']; capitals, accents and punctuation around them don't matter"
        ),
    )


class CollectionPeriod(BaseModel):
    start: str | None = Field(None, description="First day of collection, YYYY-MM-DD")
    end: str | None = Field(None, description="Last day of collection, YYYY-MM-DD")


TargetNumber = Annotated[
    int, Field(gt=0, le=_MAX_TARGET, description="How many interviews are planned")
]


class AnswerTarget(BaseModel):
    answer: str = Field(
        max_length=255, description="The answer option's name (code), not its label"
    )
    target: TargetNumber


class CombinationTarget(BaseModel):
    answers: dict[str, str] = Field(
        description="The group: an answer for each question, by name, e.g. "
        "{'region': 'north', 'gender': 'female'}. The same questions in every group"
    )
    target: TargetNumber


class Targets(BaseModel):
    kind: Literal["none", "total", "by_answer", "by_combination"] = Field(
        description="total: one number for the whole survey. by_answer: a number for each answer "
        "to one question, such as each region. by_combination: a number for each group made by "
        "several questions, such as women in the north. none: no targets"
    )
    total: int | None = Field(
        None, gt=0, le=_MAX_TARGET, description="For total: how many interviews are planned"
    )
    question: str | None = Field(
        None, max_length=255, description="For by_answer: the single-choice question"
    )
    answers: list[AnswerTarget] | None = Field(
        None, max_length=_MAX_GROUPS, description="For by_answer: every group and its target"
    )
    combinations: list[CombinationTarget] | None = Field(
        None, max_length=_MAX_GROUPS, description="For by_combination: every group and its target"
    )


class InterviewLength(BaseModel):
    min_minutes: Number | None = Field(
        None, description="Interviews shorter than this are flagged; null to stop"
    )
    max_minutes: Number | None = Field(
        None, description="Interviews longer than this are flagged; null to stop"
    )


class Weekend(BaseModel):
    on: bool
    days: list[int] | None = Field(
        None, max_length=7, description="The weekend days: 0 is Monday, 6 is Sunday"
    )


class OfficeHours(BaseModel):
    on: bool
    start: str | None = Field(None, description="HH:MM, 24-hour")
    end: str | None = Field(None, description="HH:MM, 24-hour")


class Rate(BaseModel):
    on: bool
    threshold: Number | None = Field(
        None, description="Flag a submission when more than this percent of its answers are"
    )


class Outliers(BaseModel):
    on: bool
    questions: list[str] | None = Field(
        None, max_length=100, description="Number questions to look for outliers in"
    )
    method: Literal["auto", "iqr", "mad", "zscore"] | None = Field(
        None,
        description="auto suits most surveys: IQR x 3, on a log scale for questions with a "
        "long tail such as incomes. iqr: from the middle half of the answers, a good general "
        "choice. mad: from the median, reliable even when many answers are wrong, but strict on "
        "skewed numbers. zscore: from the mean, only for bell-shaped numbers, since extreme "
        "values stretch its limits",
    )
    threshold: Number | None = Field(
        None,
        description="Not used by auto. IQR or MAD multiplier, or z-score: 3 is usual for each; "
        "lower flags more",
    )
    log_scale_questions: list[str] | None = Field(
        None,
        max_length=100,
        description="Not used by auto. Those of the questions to measure on a log scale, for "
        "numbers with a long tail such as incomes",
    )


class Checks(BaseModel):
    out_of_period: bool | None = Field(
        None, description="Flag interviews dated outside the collection period"
    )
    weekend: Weekend | None = Field(None, description="Flag interviews on the weekend")
    office_hours: OfficeHours | None = Field(
        None, description="Flag interviews outside office hours"
    )
    dont_know_rate: Rate | None = Field(
        None, description="Flag submissions with many don't know answers"
    )
    empty_rate: Rate | None = Field(None, description="Flag submissions with many empty answers")
    outliers: Outliers | None = Field(None, description="Flag numbers far from the others")


class SettingsChange(BaseModel):
    identifiers: Identifiers | None = None
    dont_know: DontKnow | None = None
    collection_period: CollectionPeriod | None = None
    targets: Targets | None = Field(
        None,
        description="How many interviews are planned. These replace all the targets there are, "
        "an uploaded file's included, so give every group",
    )
    interview_length: InterviewLength | None = None
    checks: Checks | None = None


class SettingsInvalid(Exception):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


# --- Reading ---------------------------------------------------------------------------


def _dk_strings(special_values: dict[str, Any], key: str) -> list[str]:
    raw = special_values.get(key)
    values = raw if isinstance(raw, list) else [raw]
    return [v.strip() for v in values if isinstance(v, str) and v.strip()]


def read_targets(config: dict[str, Any] | None) -> dict[str, Any]:
    """The collection targets, in the words ``Targets`` takes them in."""
    mode = get_sampling_mode(config)
    if mode == SAMPLING_MODE_TOTAL:
        return {"kind": "total", "total": get_total_target(config)}
    if mode == SAMPLING_MODE_BY_VARIABLE:
        groups = [{"answer": a, "target": n} for a, n in get_targets_by_value(config).items()]
        return {
            "kind": "by_answer",
            "total": sum(group["target"] for group in groups) or None,
            "question": get_sampling_variable(config),
            "answers": groups,
        }
    if mode == SAMPLING_MODE_UPLOADED:
        planned = targets_by_combination(config)
        out: dict[str, Any] = {
            "kind": "by_combination",
            "total": sum(target for _, target in planned) or None,
            "combinations": [
                {"answers": answers, "target": target} for answers, target in planned[:_MAX_GROUPS]
            ],
        }
        if len(planned) > _MAX_GROUPS:
            out["more_combinations"] = len(planned) - _MAX_GROUPS
        return out
    return {"kind": "none"}


def read(config: dict[str, Any] | None) -> dict[str, Any]:
    """The settings as the checks read them, defaults included."""
    config = config or {}
    identifiers = config.get("core_identifiers") or {}
    special_values = config.get("special_values") or {}
    params = get_global_parameters(config)
    checks = get_quality_checks(config)
    on = dict(built_in_checks(config))
    days = [d for d in checks.weekend_days or [] if isinstance(d, int) and 0 <= d <= 6]
    return {
        "identifiers": {field: identifiers.get(field) or None for field in IDENTIFIERS},
        "dont_know": {
            "numeric_codes": dk_numeric_codes(special_values),
            "answer_options": _dk_strings(special_values, "dk_string_value"),
            "text_answers": _dk_strings(special_values, "dk_text_values"),
        },
        "collection_period": {
            "start": params.data_collection_start_date or None,
            "end": params.data_collection_end_date or None,
        },
        "targets": read_targets(config),
        "interview_length": {
            "min_minutes": params.min_survey_duration_minutes,
            "max_minutes": params.max_survey_duration_minutes,
        },
        "checks": {
            "out_of_period": {"on": on["date_out_of_range"]},
            "weekend": {
                "on": on["interview_on_weekend"],
                "days": days,
                "day_names": [DAY_NAMES[d] for d in days],
            },
            "office_hours": {
                "on": on["interview_out_of_office_hours"],
                "start": checks.office_hours_start,
                "end": checks.office_hours_end,
            },
            "dont_know_rate": {
                "on": on["dk_percentage_high"],
                "threshold": checks.dk_percentage_threshold,
            },
            "empty_rate": {
                "on": on["empty_percentage_high"],
                "threshold": checks.empty_percentage_threshold,
            },
            "outliers": {
                "on": on["outliers"],
                "questions": checks.outlier_variables or [],
                "method": checks.outlier_method,
                "threshold": checks.outlier_threshold,
                "log_scale_questions": checks.outlier_log_transform_variables or [],
            },
        },
        # On the settings page only.
        "also_on": [name for name in ("sampling", "ai_review") if on[name]],
    }


# --- Changing --------------------------------------------------------------------------


class _Form:
    """What the stored form lets a setting name. Nothing is checked against a form not stored yet."""

    def __init__(self, tool: Any) -> None:
        tool = tool if isinstance(tool, dict) else {}
        rows = [
            row for row in tool.get("survey") or [] if isinstance(row, dict) and row.get("name")
        ]
        self.known = bool(rows)
        self.questions = {str(row["name"]) for row in rows}
        self.numeric = {
            str(row["name"])
            for row in rows
            if str(row.get("type") or "").split(" ")[0] in _NUMERIC_TYPES
        }
        self.options = {
            str(choice["name"])
            for choice in tool.get("choices") or []
            if isinstance(choice, dict) and choice.get("name") is not None
        }


def _given(model: BaseModel, field: str) -> bool:
    return field in model.model_fields_set


def _day(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text) if len(text) == 10 else None
    except ValueError:
        return None


def _number(value: Any, low: float, high: float) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and low < value <= high
    )


def changed(config: dict[str, Any] | None, change: SettingsChange) -> dict[str, Any]:
    """The survey's config with the change made, or SettingsInvalid with every problem in it."""
    new = copy.deepcopy(config or {})
    form = _Form(new.get("kobo_tool"))
    problems: list[str] = []
    if change.identifiers is not None:
        _change_identifiers(new, form, change.identifiers, problems)
    if change.dont_know is not None:
        _change_dont_know(new, form, change.dont_know, problems)
    if change.collection_period is not None or change.interview_length is not None:
        _change_parameters(new, change, problems)
    if change.targets is not None:
        _change_targets(new, change.targets, problems)
    if change.checks is not None:
        _change_checks(new, form, change.checks, get_quality_checks(config or {}), problems)
    if problems:
        raise SettingsInvalid(problems)
    return new


def _change_identifiers(
    new: dict[str, Any], form: _Form, change: Identifiers, problems: list[str]
) -> None:
    identifiers = dict(new.get("core_identifiers") or {})
    identifiers.setdefault("uuid", "_uuid")
    for field in IDENTIFIERS:
        if not _given(change, field):
            continue
        name = (getattr(change, field) or "").strip()
        if name and form.known and name not in form.questions:
            problems.append(f"The form has no question named '{name}' ({field}).")
        identifiers[field] = name
    new["core_identifiers"] = identifiers


def _change_dont_know(
    new: dict[str, Any], form: _Form, change: DontKnow, problems: list[str]
) -> None:
    special_values = dict(new.get("special_values") or {})
    if _given(change, "numeric_codes"):
        codes: list[Number] = []
        for code in change.numeric_codes or []:
            if isinstance(code, bool) or not math.isfinite(code):
                problems.append(f"'{code}' isn't a number.")
            elif code not in codes:
                codes.append(code)
        special_values["dk_value"] = codes
    if _given(change, "answer_options"):
        options: list[str] = []
        for option in change.answer_options or []:
            name = option.strip()
            if not name or name.lower() in (o.lower() for o in options):
                continue
            if form.known and name not in form.options:
                problems.append(
                    f"The form has no answer option named '{name}': use its name, not its label."
                )
            options.append(name)
        special_values["dk_string_value"] = options
    if _given(change, "text_answers"):
        answers: dict[str, str] = {}
        for answer in change.text_answers or []:
            if answer.strip():
                answers.setdefault(normalize_text_answer(answer), answer.strip())
        special_values["dk_text_values"] = list(answers.values())
    new["special_values"] = special_values


def _change_parameters(new: dict[str, Any], change: SettingsChange, problems: list[str]) -> None:
    """The collection period and the interview length, both in global_parameters."""
    params = dict(new.get("global_parameters") or {})
    if change.collection_period is not None:
        for field, key in (
            ("start", "data_collection_start_date"),
            ("end", "data_collection_end_date"),
        ):
            if not _given(change.collection_period, field):
                continue
            text = (getattr(change.collection_period, field) or "").strip()
            if text and _day(text) is None:
                problems.append(f"'{text}' isn't a date: write it YYYY-MM-DD.")
            # Cleared dates are stored empty, as the settings page stores them.
            params[key] = text
        start = _day(params.get("data_collection_start_date"))
        end = _day(params.get("data_collection_end_date"))
        if start and end and start > end:
            problems.append("The collection period ends before it starts.")
    if change.interview_length is not None:
        for field, key in (
            ("min_minutes", "min_survey_duration_minutes"),
            ("max_minutes", "max_survey_duration_minutes"),
        ):
            if not _given(change.interview_length, field):
                continue
            value = getattr(change.interview_length, field)
            if value is not None and not _number(value, 0, _MAX_MINUTES):
                problems.append(f"{field} must be more than 0 and at most {_MAX_MINUTES}.")
            params[key] = value
        shortest = params.get("min_survey_duration_minutes")
        longest = params.get("max_survey_duration_minutes")
        if (
            isinstance(shortest, int | float)
            and isinstance(longest, int | float)
            and shortest >= longest
        ):
            problems.append("The shortest interview length must be below the longest.")
    new["global_parameters"] = params


def _change_targets(new: dict[str, Any], change: Targets, problems: list[str]) -> None:
    """One way of setting targets, without what belonged to another, as the page stores it."""
    schema = schema_from_payload(new.get("kobo_tool"))
    frame: dict[str, Any] = {
        **(new.get("sampling_frame") or {}),
        "mode": SAMPLING_MODE_NONE,
        "total_target": None,
        "variable": None,
        "targets_by_value": {},
        "sampling_cols": [],
        "frame_data": None,
    }

    def options(name: str) -> set[str] | None:
        """A single-choice question's answers; None when any answer is possible."""
        question = schema.get(name)
        if question is None or question.type != "select_one":
            return None
        return {choice.name for choice in schema.choices_for(question)} or None

    def usable(name: str) -> bool:
        """Whether each submission has one answer to the question, or a problem is noted."""
        question = schema.get(name)
        if schema.is_empty:
            return True
        if question is None or question.is_structural:
            problems.append(f"The form has no question named '{name}' to set targets by.")
        elif question.repeat_name or (question.raw or {}).get("roster_name"):
            problems.append(f"'{name}' is in a repeat: targets need one answer per submission.")
        elif question.type == "select_multiple":
            problems.append(
                f"'{name}' takes several answers: targets need one answer per submission."
            )
        else:
            return True
        return False

    def unknown(name: str, answers: set[str]) -> None:
        allowed = options(name)
        if allowed is not None and (wrong := sorted(answers - allowed)):
            problems.append(
                f"'{name}' has no answer option named {', '.join(wrong)}: use names, not labels."
            )

    if change.kind == "total":
        if change.total is None:
            problems.append("Say how many interviews are planned in total.")
        frame.update(mode=SAMPLING_MODE_TOTAL, total_target=change.total)
    elif change.kind == "by_answer":
        name = (change.question or "").strip()
        targets = {group.answer.strip(): group.target for group in change.answers or []}
        if not name or not targets:
            problems.append("Say which question the targets are for, and each answer's target.")
        elif usable(name):
            if not schema.is_empty and options(name) is None:
                problems.append(
                    f"'{name}' has no list of answers: set its targets by_combination instead."
                )
            unknown(name, set(targets))
        if len(targets) < len(change.answers or []):
            problems.append("An answer is there twice: give each one target.")
        frame.update(
            mode=SAMPLING_MODE_BY_VARIABLE,
            variable=name,
            targets_by_value=targets,
            sampling_cols=[name],
        )
    elif change.kind == "by_combination":
        rows = change.combinations or []
        columns = list(rows[0].answers) if rows else []
        if not columns:
            problems.append("Give each group's answers and its target.")
        elif any(set(row.answers) != set(columns) for row in rows):
            problems.append("Every group needs an answer to the same questions.")
        elif _TARGET_COLUMN in columns:
            problems.append(f"A question named '{_TARGET_COLUMN}' can't be used to group targets.")
        else:
            for name in columns:
                if usable(name):
                    unknown(name, {row.answers[name] for row in rows})
            if len({tuple(row.answers[name] for name in columns) for row in rows}) < len(rows):
                problems.append("A group is there twice: give each one target.")
        frame.update(
            mode=SAMPLING_MODE_UPLOADED,
            sampling_cols=columns,
            admin_level_for_label=columns[0] if columns else "",
            # The target first: it is found by its name, and a question's can look like one.
            frame_data=[{_TARGET_COLUMN: row.target, **row.answers} for row in rows],
        )
    new["sampling_frame"] = frame


def _change_outliers(
    outliers: Outliers,
    effective: QualityChecks,
    stored: dict[str, Any],
    form: _Form,
    problems: list[str],
) -> None:
    questions = (
        [q.strip() for q in outliers.questions if q.strip()]
        if outliers.questions is not None
        else list(effective.outlier_variables or [])
    )
    questions = list(dict.fromkeys(questions))
    not_numbers = [q for q in questions if form.known and q not in form.numeric]
    if not_numbers:
        problems.append(
            f"Outliers are looked for in number questions only: not {', '.join(not_numbers)}."
        )
    if outliers.on and not questions:
        problems.append("Say which number questions to look for outliers in.")
    threshold = (
        outliers.threshold if outliers.threshold is not None else effective.outlier_threshold
    )
    method = outliers.method or outlier_method_to_turn_on(effective)
    by_hand = outliers.threshold is not None or bool(outliers.log_scale_questions)
    if outliers.method is None and method == "auto" and by_hand:
        method = "iqr"  # asked for what auto sets by itself
    if outliers.log_scale_questions is not None:
        log_scale = list(
            dict.fromkeys(q.strip() for q in outliers.log_scale_questions if q.strip())
        )
        if unchecked := [q for q in log_scale if q not in questions]:
            problems.append(
                "A log scale is for the questions outliers are looked for in: "
                f"not {', '.join(unchecked)}."
            )
    else:
        log_scale = [q for q in effective.outlier_log_transform_variables or [] if q in questions]
    if not _number(threshold, 0, 100):
        problems.append("The outlier threshold must be more than 0, at most 100.")
    stored["flag_outliers"] = outliers.on
    # Turned on, it is stored with all its values; off, what was given is kept for later.
    if outliers.on or outliers.questions is not None:
        stored["outlier_variables"] = questions
    if outliers.on or outliers.questions is not None or outliers.log_scale_questions is not None:
        stored["outlier_log_transform_variables"] = log_scale
    if outliers.on or outliers.method is not None or by_hand:
        stored["outlier_method"] = method
    if outliers.on or outliers.threshold is not None:
        stored["outlier_threshold"] = threshold


def _change_checks(
    new: dict[str, Any], form: _Form, change: Checks, effective: Any, problems: list[str]
) -> None:
    """Each check turned on is stored with its values, as the settings page stores it."""
    stored = dict(new.get("quality_checks") or {})

    if change.out_of_period is not None:
        params = new.get("global_parameters") or {}
        dated = _day(params.get("data_collection_start_date")) and _day(
            params.get("data_collection_end_date")
        )
        if change.out_of_period and not dated:
            problems.append(
                "Set the collection period's start and end to flag interviews outside it."
            )
        stored["flag_out_of_period"] = change.out_of_period

    if change.weekend is not None:
        days = change.weekend.days if change.weekend.days is not None else effective.weekend_days
        days = sorted({d for d in days or [] if isinstance(d, int)})
        if any(not 0 <= d <= 6 for d in days):
            problems.append("Weekend days go from 0 (Monday) to 6 (Sunday).")
        if change.weekend.on and not days:
            problems.append("Say which days are the weekend (0 is Monday, 6 is Sunday).")
        stored["flag_weekend"] = change.weekend.on
        if change.weekend.on or change.weekend.days is not None:
            stored["weekend_days"] = days

    if change.office_hours is not None:
        start = change.office_hours.start or effective.office_hours_start
        end = change.office_hours.end or effective.office_hours_end
        if not (_TIME.match(start or "") and _TIME.match(end or "")):
            problems.append("Office hours are HH:MM, 24-hour, e.g. 08:00 and 17:00.")
        elif start >= end:
            problems.append("Office hours end before they start.")
        stored["flag_office_hours"] = change.office_hours.on
        if change.office_hours.on or change.office_hours.start or change.office_hours.end:
            stored["office_hours_start"], stored["office_hours_end"] = start, end

    for name, rate, flag, key, default in (
        (
            "dont_know_rate",
            change.dont_know_rate,
            "flag_dk_percentage",
            "dk_percentage_threshold",
            effective.dk_percentage_threshold,
        ),
        (
            "empty_rate",
            change.empty_rate,
            "flag_empty_percentage",
            "empty_percentage_threshold",
            effective.empty_percentage_threshold,
        ),
    ):
        if rate is None:
            continue
        threshold = rate.threshold if rate.threshold is not None else default
        if not _number(threshold, 0, 100):
            problems.append(f"The {name} threshold is a percent: more than 0, at most 100.")
        stored[flag] = rate.on
        if rate.on or rate.threshold is not None:
            stored[key] = threshold

    if change.outliers is not None:
        _change_outliers(change.outliers, effective, stored, form, problems)

    new["quality_checks"] = stored


# --- Saving ----------------------------------------------------------------------------


def save(db: Session, survey: SurveyConfig, user: User, config: dict[str, Any]) -> bool:
    """
    Store the survey's settings, as the settings page's save does. When they
    changed, the stored submissions are checked again soon: the checks apply
    to what is in already. Returns whether they changed. Joins the caller's
    commit.
    """
    changed_now = config != (survey.config_data or {})
    if changed_now:
        kobo_updates.update_soon(db, survey)
    survey.config_data = config
    app_events.record_checks_on(db, user, survey)
    return changed_now
