"""
A survey's form, and a summary of its answers, as an AI writing checks reads
them: the in-app AI writer (routers/ai.py) and a user's own assistant over
MCP (mcp_server/) alike.

The summary is aggregates only -- counts, ranges, quantiles, how often each
option was ticked. No submission is in it, and text answers are counted, never
quoted: what an assistant reads goes to its own AI provider.
"""

from __future__ import annotations

import statistics
from collections import Counter
from typing import Any

from sqlalchemy.orm import Session

from database.models import SubmissionCurrent, SurveyConfig
from etl.dk_utils import dk_numeric_codes, dk_string_tokens, dk_text_answers, is_dk_value
from forms.answers import find_answer
from forms.schema import FormSchema, Question
from linter.form_source import schema_from_payload
from linter.models import survey_label_language
from linter.questions import enclosing_relevants, iter_answerable
from rules.validate import NUMERIC_TYPES, SELECT_TYPES, repeat_of

DATE_TYPES = frozenset({"date", "datetime", "time", "start", "end", "today"})
_TOP_CHOICES = 50
MAX_SUMMARY_ROWS = 20_000


def stored_form(survey: SurveyConfig) -> FormSchema:
    return schema_from_payload((survey.config_data or {}).get("kobo_tool"))


def _language(survey: SurveyConfig, schema: FormSchema, language: str | None) -> str | None:
    if language and language in schema.languages:
        return language
    return survey_label_language(survey.config_data, schema.languages)


def _questions(schema: FormSchema, names: list[str] | None) -> list[Question]:
    questions = list(iter_answerable(schema))
    if names:
        wanted = set(names)
        questions = [q for q in questions if q.name in wanted]
    return questions


def describe_form(
    survey: SurveyConfig, language: str | None = None, questions: list[str] | None = None
) -> list[dict[str, Any]]:
    """
    Every answerable question: name, type, label, group, repeat, skip logic,
    constraint, whether required, and its options.
    """
    schema = stored_form(survey)
    lang = _language(survey, schema, language)
    described = []
    for question in _questions(schema, questions):
        row: dict[str, Any] = {
            "name": question.name,
            "type": question.type,
            "label": question.label_for(lang),
        }
        if question.group_path:
            row["group"] = question.group_path
        roster = repeat_of(question)
        if roster:
            row["roster_name"] = roster
        for key in ("relevant", "constraint", "calculation"):
            value = getattr(question, key)
            if value:
                row[key] = value
        enclosing = enclosing_relevants(schema, question)
        if enclosing:
            row["group_relevant"] = enclosing
        if question.required:
            row["required"] = True
        choices = schema.choices_for(question)
        if choices:
            row["choices"] = [{"name": c.name, "label": c.label_for(lang)} for c in choices]
        described.append(row)
    return described


def repeats_of(survey: SurveyConfig) -> list[str]:
    schema = stored_form(survey)
    names = {q.name for q in schema.questions if q.type == "begin_repeat" and q.name}
    names.update(r for q in schema.questions if (r := repeat_of(q)))
    return sorted(names)


def _number(value: Any) -> float | None:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # NaN


def _quantiles(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    if len(ordered) == 1:
        only = ordered[0]
        return {
            "min": only,
            "p5": only,
            "p25": only,
            "median": only,
            "p75": only,
            "p95": only,
            "max": only,
        }
    cuts = statistics.quantiles(ordered, n=20, method="inclusive")  # 5% steps
    return {
        "min": ordered[0],
        "p5": cuts[0],
        "p25": cuts[4],
        "median": cuts[9],
        "p75": cuts[14],
        "p95": cuts[18],
        "max": ordered[-1],
    }


def _find_roster_entries(data: dict[str, Any], roster_name: str) -> list[dict[str, Any]]:
    entries, _ = find_answer(data, roster_name)
    if isinstance(entries, list):
        return [item for item in entries if isinstance(item, dict)]
    nested: list[dict[str, Any]] = []
    for list_key, value in data.items():
        if list_key.startswith("_") or not isinstance(value, list):
            continue
        for item in value:
            if isinstance(item, dict):
                nested.extend(_find_roster_entries(item, roster_name))
    return nested


def _values_in(data: dict[str, Any], question: Question) -> list[Any]:
    """A question's answers in one submission: one, or one per repeat entry."""
    roster = repeat_of(question)
    if roster:
        values = []
        for entry in _find_roster_entries(data, roster):
            value, key = find_answer(entry, question.name)
            if key is not None:
                values.append(value)
        return values
    value, key = find_answer(data, question.name)
    return [] if key is None else [value]


def summarize_answers(
    db: Session, survey: SurveyConfig, questions: list[str] | None = None
) -> dict[str, Any]:
    """
    Per question: how many submissions answered it, left it out (skipped or
    blank) or said don't know; for numbers, the range and quantiles; for
    choices, how often each was picked; for text, only how many answered and
    how long the answers are on average.
    """
    schema = stored_form(survey)
    selected = _questions(schema, questions)
    special = (survey.config_data or {}).get("special_values") or {}
    dk_codes = dk_numeric_codes(special)
    dk_tokens = dk_string_tokens(special)
    dk_text = dk_text_answers(special)

    raw_rows = (
        db.query(SubmissionCurrent.submission_data)
        .filter(SubmissionCurrent.survey_id == survey.survey_id)
        .order_by(SubmissionCurrent._submission_time.desc())
        .limit(MAX_SUMMARY_ROWS + 1)
        .all()
    )
    truncated = len(raw_rows) > MAX_SUMMARY_ROWS
    rows = [row[0] or {} for row in raw_rows[:MAX_SUMMARY_ROWS]]
    summary: dict[str, Any] = {}
    for question in selected:
        answered = dk = 0
        numbers: list[float] = []
        picks: Counter[str] = Counter()
        lengths: list[int] = []
        not_numeric = 0
        text_answers = dk_text if question.type == "text" else ()
        for data in rows:
            for value in _values_in(data, question) or [None]:
                if value is None or (isinstance(value, str) and not value.strip()):
                    continue
                if is_dk_value(
                    value, dk_codes, dk_tokens, split_multiple=False, text_answers=text_answers
                ):
                    dk += 1
                    continue
                answered += 1
                if question.type in NUMERIC_TYPES:
                    number = _number(value)
                    if number is None:
                        not_numeric += 1
                    else:
                        numbers.append(number)
                elif question.type in SELECT_TYPES:
                    picks.update(
                        str(value).split() if question.type != "select_one" else [str(value)]
                    )
                elif question.type not in DATE_TYPES:
                    lengths.append(len(str(value)))
        entry: dict[str, Any] = {
            "type": question.type,
            "answered": answered,
            "dont_know": dk,
        }
        if repeat_of(question):
            entry["counted_per"] = "repeat entry"
        else:
            entry["not_answered"] = len(rows) - answered - dk
        if numbers:
            entry["numbers"] = {k: round(v, 4) for k, v in _quantiles(numbers).items()}
        if not_numeric:
            entry["not_numeric"] = not_numeric
        if picks:
            entry["choices"] = dict(picks.most_common(_TOP_CHOICES))
        if lengths:
            entry["average_length"] = round(sum(lengths) / len(lengths), 1)
        summary[question.name] = entry
    return {"submissions": len(rows), "truncated": truncated, "questions": summary}
