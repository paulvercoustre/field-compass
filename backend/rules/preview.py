"""
"Test on my data": what a formula check would flag among a survey's stored
submissions, before it is saved.

Counts every submission, and keeps a few flagged ones as examples with the
values of the questions the check reads -- nothing else of the submission.
With ``redact_text`` (an assistant connected over MCP), answers that could
be free text or personal data -- text, locations, files, anything that isn't
a choice, a number or a date -- are replaced by their length.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from database.models import SubmissionCurrent, SurveyConfig
from forms.schema import FormSchema
from rules.check import compile_check, run_check
from rules.formula import SYNTAX, Answer, format_value
from rules.service import stored_schema
from rules.validate import NUMERIC_TYPES, SELECT_TYPES
from services.survey_rows import survey_rows

MAX_ROWS = 20_000
MAX_EXAMPLES = 10
_SAFE_TYPES = SELECT_TYPES | {"integer", "decimal", "range", "date", "datetime", "time", "today"}
_SAFE_TYPES |= {"start", "end", "acknowledge"}


def _is_safe(schema: FormSchema, name: str, raw: Any) -> bool:
    question = schema.get(name)
    if question is None:
        return False
    if question.type in _SAFE_TYPES:
        return True
    if question.type in NUMERIC_TYPES:  # a calculate: only when it holds a number
        try:
            float(str(raw))
        except (TypeError, ValueError):
            return False
        return True
    return False


def _redacted(raw: Any) -> str:
    return f"(text, {len(str(raw))} characters)"


def _redact_value(schema: FormSchema, name: str, raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, list):
        return [_redact_value(schema, name, item) for item in raw]
    if isinstance(raw, str) and raw.endswith(" entries"):
        return raw
    return raw if _is_safe(schema, name, raw) else _redacted(raw)


def _display(schema: FormSchema) -> Callable[[Answer], str]:
    def show(answer: Answer) -> str:
        if _is_safe(schema, answer.name, answer.raw):
            return format_value(answer)
        return _redacted(answer.raw)

    return show


def preview_check(
    db: Session,
    survey: SurveyConfig,
    rule_data: dict[str, Any],
    *,
    redact_text: bool = False,
    max_examples: int = MAX_EXAMPLES,
) -> dict[str, Any]:
    """Raises FormulaError when the check can't be read."""
    from etl.hfc_engine import HFCEngine  # the engine imports rules: import late

    check = compile_check({**rule_data, "syntax": SYNTAX}, str(rule_data.get("name") or ""))
    engine = HFCEngine(db, survey)
    schema = stored_schema(survey)

    rows = (
        survey_rows(db, survey.survey_id)
        .order_by(SubmissionCurrent._submission_time.desc())
        .limit(MAX_ROWS + 1)
        .all()
    )
    truncated = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]

    display = _display(schema)
    flagged = 0
    hits = 0
    unknown = 0
    errored = 0
    first_error: str | None = None
    examples: list[dict[str, Any]] = []
    for row in rows:
        data = row.submission_data or {}
        context = engine.formula_context(data)
        if redact_text:
            context.display = display
        run = run_check(check, data, context)
        if run.error:
            errored += 1
            first_error = first_error or run.error
            continue
        if run.hits:
            flagged += 1
            hits += len(run.hits)
            if len(examples) < max_examples:
                hit = run.hits[0]
                values = (
                    {n: _redact_value(schema, n, v) for n, v in hit.values.items()}
                    if redact_text
                    else hit.values
                )
                examples.append(
                    {
                        "submission_id": row._id,
                        "submitted_at": row._submission_time.isoformat()
                        if row._submission_time
                        else None,
                        "message": hit.message,
                        "values": values,
                        "flags_in_submission": len(run.hits),
                    }
                )
        elif run.unknown and run.unknown == run.evaluated:
            unknown += 1

    return {
        "submissions": len(rows),
        "truncated": truncated,
        "flagged": flagged,
        "flags": hits,
        "could_not_tell": unknown,
        "errors": errored,
        "error": first_error,
        "examples": examples,
    }
