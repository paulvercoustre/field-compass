"""
How the collection is going, for an assistant: progress toward the targets, and
data quality by question.

The figures are the app's own endpoints' (Progress; Data quality, By question),
called once the assistant is known to have access to the survey. What it reads
goes to its AI provider, so these are counts only: no answer as it was given,
and a sampling group named by a free-text answer only when the survey's own
targets name it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Annotated, Any, TypeVar

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from database.models import SurveyConfig
from linter.models import choice_label_language
from mcp_server.review_tools import EndDate, StartDate, _app_errors, _day, _findings
from mcp_server.setup_tools import _survey_page
from mcp_server.tools import _TESTS, SurveyId, _caller, _session, _survey
from routers.progress import get_progress_data
from routers.quality import get_quality_by_question
from rules.preview import _is_safe
from rules.service import stored_schema
from rules.validate import repeat_names
from schemas import DetailedProgress, ProgressByColumn, QuestionRow
from services.survey_config import get_frame_data, get_sampling_variable, get_targets_by_value

# Groups listed per sampling question, and combinations of them.
_MAX_GROUPS = 100
_MAX_QUESTIONS = 50

G = TypeVar("G", ProgressByColumn, DetailedProgress)


def _furthest_behind(groups: Iterable[G]) -> list[G]:
    """The most interviews still to do first, then the groups with no target."""
    return sorted(
        groups,
        key=lambda g: (g.target is None, -((g.target or 0) - g.conducted)),
    )


def _counts(group: ProgressByColumn | DetailedProgress) -> dict[str, Any]:
    return {
        "submissions": group.conducted,
        "target": group.target,
        "percent": group.progress,
        "last_7_days": group.last_7_days,
        "approved": group.approved,
        "clean": group.clean,
        "on_hold": group.on_hold,
        "needs_review": group.needs_review,
        "not_approved_left_out": group.not_approved,
    }


class _Groups:
    """The survey's sampling groups, named as an assistant may read them."""

    def __init__(self, survey: SurveyConfig) -> None:
        config = survey.config_data or {}
        self.schema = stored_schema(survey)
        self.repeats = repeat_names(self.schema)
        self.language = choice_label_language(config, self.schema.languages)
        self._planned: dict[str, set[str]] = defaultdict(set)
        for row in get_frame_data(config):
            for column, value in row.items():
                self._planned[column].add(str(value))
        if variable := get_sampling_variable(config):
            self._planned[variable].update(get_targets_by_value(config))

    def may_name(self, column: str, value: str) -> bool:
        """A choice or number, a group of the survey's own targets, or no answer."""
        if value == "Unknown" or value in self._planned[column]:
            return True
        return _is_safe(self.schema, self.repeats, column.rsplit("/", 1)[-1], value)

    def label(self, column: str, value: str) -> str | None:
        question = self.schema.get(column.rsplit("/", 1)[-1])
        for choice in self.schema.choices_for(question) if question else ():
            if choice.name == value:
                return choice.label_for(self.language)
        return None


def _listed(groups: list[G], named: list[tuple[G, dict[str, Any]]]) -> dict[str, Any]:
    """The groups that may be named, and how many are left out and why."""
    out: dict[str, Any] = {
        "groups": [{**name, **_counts(group)} for group, name in named[:_MAX_GROUPS]]
    }
    if len(named) > _MAX_GROUPS:
        out["more_groups"] = len(named) - _MAX_GROUPS
    hidden = len(groups) - len(named)
    if hidden:
        shown = sum(group.conducted for group, _ in named)
        out["not_named"] = {
            "groups": hidden,
            "submissions": sum(group.conducted for group in groups) - shown,
            "why": "Named by a typed answer, not shown here: open the page to see them.",
        }
    return out


def get_progress(survey_id: SurveyId) -> dict[str, Any]:
    """Progress towards the survey's targets: overall, and for each group of its sampling plan, those with the most interviews still to do first. Every submission counts except the not approved ones, and extra interviews in one group don't make up for another's. The same figures as Field Compass's Progress page. percent is null where there is no target."""
    with _session() as db:
        user = _caller(db, _TESTS)
        survey = _survey(db, user, survey_id)
        with _app_errors():
            progress = get_progress_data(survey, db)
        overall = progress.overall
        groups = _Groups(survey)
        result: dict[str, Any] = {
            "today": progress.today,
            "planned_end": progress.planned_end,
            "overall": {
                "submissions": overall.conducted,
                "target": overall.target,
                "toward_target": overall.toward_target,
                "percent": overall.progress,
                "beyond_their_groups_target": overall.over_target,
                "in_a_group_with_no_target": overall.no_target,
                "days_of_collection": overall.days_active,
                "submissions_per_day": overall.submissions_per_day,
                "last_7_days": overall.last_7_days,
                "approved": overall.approved,
                "clean": overall.clean,
                "on_hold": overall.on_hold,
                "needs_review": overall.needs_review,
                "not_approved_left_out": progress.not_approved,
            },
            "by_question": {
                column: _listed(
                    rows,
                    [
                        (row, {"value": row.value, "label": groups.label(column, row.value)})
                        for row in _furthest_behind(rows)
                        if groups.may_name(column, row.value)
                    ],
                )
                for column, rows in progress.byColumn.items()
            },
            "link": _survey_page(survey.survey_id, "progress"),
        }
        if len(progress.samplingColumns) > 1:
            result["by_combination"] = _listed(
                progress.detailed,
                [
                    (row, {"values": row.values})
                    for row in _furthest_behind(progress.detailed)
                    if all(groups.may_name(column, value) for column, value in row.values.items())
                ],
            )
        if overall.target is None:
            result["note"] = (
                "This survey has no targets, so there is no percentage: its owner can set them "
                "in the survey's settings in Field Compass."
            )
        return result


def _question(row: QuestionRow, names: dict[str, str]) -> dict[str, Any]:
    time = row.time
    return {
        "question": row.name,
        "label": row.label,
        "group": row.group or None,
        "type": row.type,
        "asked_when": row.condition,
        "look_at_it_for": row.attention,
        "asked": row.asked,
        "answered": row.answered,
        "dont_know": row.dk if row.dk_allowed else None,
        "dont_know_enumerators": f"{row.dk_enumerators} of {row.answer_enumerators}"
        if row.dk
        else None,
        "other": row.other,
        "submissions_flagged": row.flagged,
        "flagged_by": {names[check]: count for check, count in row.flagged_by.items()},
        "submissions_corrected_in_kobo": row.corrected,
        "time": {
            "median_seconds": time.median_seconds,
            "answers_timed": time.timed,
            "rushed": time.rushed,
            "rushed_under_seconds": time.rushed_under,
            "times_the_usual_pace": time.pace,
            "other_questions_on_its_screen": time.screen_with,
        }
        if time
        else None,
        "problems_in_the_form": [finding.message for finding in row.form_findings],
    }


def get_question_quality(
    survey_id: SurveyId,
    questions: Annotated[
        list[str] | None, Field(description="Only these question names; omit for all")
    ] = None,
    start_date: StartDate = None,
    end_date: EndDate = None,
    limit: Annotated[int, Field(ge=1, le=_MAX_QUESTIONS, description="How many to return")] = 15,
    offset: Annotated[
        int, Field(ge=0, description="How many to skip, to read on from an earlier answer")
    ] = 0,
) -> dict[str, Any]:
    """Data quality by question, the questions to look at first on top: how often each was asked, answered "don't know" or "Other", flagged by the checks, corrected in Kobo or rushed, and what is wrong with it in the form. look_at_it_for says why one stands out: never_shown, rarely_asked, many_dk, often_other, often_flagged, often_corrected, rushed or slow. Counts only, never an answer. Questions in a repeat are left out. The same figures as Field Compass's Data quality page."""
    with _session() as db:
        user = _caller(db, _TESTS)
        survey = _survey(db, user, survey_id)
        with _app_errors():
            quality = get_quality_by_question(survey, db, _day(start_date), _day(end_date))
        if quality.form_missing:
            raise ToolError(
                "This survey has no stored form yet: refresh it from Kobo in Field Compass."
            )
        rows = quality.questions
        if questions:
            known = {row.name for row in rows}
            if missing := [name for name in questions if name not in known]:
                raise ToolError(
                    f"Not a question of this form, or one in a repeat: {', '.join(missing)}. "
                    "Use the names from get_form."
                )
            rows = [row for row in rows if row.name in questions]
        findings = _findings(db, survey)
        names = {check: findings.name(check) for row in rows for check in row.flagged_by}
        page = rows[offset : offset + limit]
        result: dict[str, Any] = {
            "submissions": quality.submissions,
            "total": len(rows),
            "to_look_at": sum(1 for row in rows if row.attention),
            "questions": [_question(row, names) for row in page],
            "link": _survey_page(survey.survey_id, "quality"),
        }
        if offset + len(page) < len(rows):
            result["next_offset"] = offset + len(page)
        if quality.logic_missing:
            result["note"] = (
                "The stored form has no skip logic, so asked is how many answered: "
                "refresh the form from Kobo in Field Compass."
            )
        return result
