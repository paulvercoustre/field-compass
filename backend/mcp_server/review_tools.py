"""
The daily review from an assistant: the submissions the checks flagged, each
enumerator's results, and a decision on one submission.

They answer as the app does: the queue is services/review_queue.py, the
enumerators' figures and the decision are the app's own endpoints, called once
the assistant is known to have access to the survey (tools._survey). A
decision needs editor access and goes to Kobo.

What an assistant reads goes to its AI provider, so a finding comes with the
question it is about and never the rest of the submission, and an answer that
could be free text only as its length. A finding's stored message quotes the
answers it read, so it is passed on only when each of them can be.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import HTTPException
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from database.models import SubmissionCurrent, SurveyConfig, ValidationRule
from forms.schema import FormSchema
from mcp_server.setup_tools import _survey_page
from mcp_server.tools import _TESTS, SurveyId, _caller, _session, _survey
from routers.progress import get_performance_data
from routers.submissions import update_submission_validation_status
from rules.preview import _is_safe, _redact_value
from rules.service import stored_schema
from rules.validate import repeat_names
from schemas import SubmissionSummary, ValidationStatusUpdate
from services import sample_survey
from services.check_names import CheckNames, rule_key
from services.permissions import require_submission_access
from services.review_queue import QueueFilters, ReviewQueue
from services.submission_filters import answer_text, within_dates
from services.survey_config import built_in_check_of, get_enumerator_field, has_checks_on
from services.survey_rows import survey_rows

# Replaces the decision there was, in Kobo too.
DECIDES = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True)

_MAX_LISTED = 50

# Kobo's validation status for each decision; None clears it.
_STATUSES: dict[str, str | None] = {
    "approved": "Approved",
    "not_approved": "Not Approved",
    "on_hold": "On Hold",
    "undecided": None,
}

# Checks whose messages hold only what the engine worked out: dates, times,
# lengths and percentages. Outliers, sampling and AI review quote answers.
_QUOTES_ANSWERS = frozenset({"outliers", "sampling", "ai_review"})
# Their value is a length or a percentage, not an answer.
_MEASURED = frozenset(
    {"duration_too_short", "duration_too_long", "dk_percentage_high", "empty_percentage_high"}
)
_ALWAYS_ON = frozenset({"missing_uuid", "missing_enumerator"})

StartDate = Annotated[
    date | None, Field(description="Only submissions sent on or after this day (YYYY-MM-DD, UTC)")
]
EndDate = Annotated[
    date | None, Field(description="Only submissions sent on or before this day (YYYY-MM-DD, UTC)")
]


@contextmanager
def _app_errors() -> Iterator[None]:
    """What the app's own endpoints refuse, said as a tool says it."""
    try:
        yield
    except HTTPException as exc:
        raise ToolError(str(exc.detail)) from None


def _day(value: date | None) -> str | None:
    return value.isoformat() if value else None


class _Findings:
    """A survey's findings as an assistant may read them (see the module docstring)."""

    def __init__(self, survey: SurveyConfig, rules: list[ValidationRule]) -> None:
        self.schema: FormSchema = stored_schema(survey)
        self.repeats = repeat_names(self.schema)
        self._rules = {str(rule.rule_id): rule for rule in rules}
        self._by_check = {rule_key(rule): rule for rule in rules}
        self._names = CheckNames(survey.config_data).by_key(rules)

    def name(self, check: str) -> str:
        """A custom check by its name; a built-in one by its key."""
        return self._names.get(check, check)

    def key(self, check: str) -> str:
        """The key findings carry, from a check's name or its key."""
        for key, rule in self._by_check.items():
            if check in (self._names[key], rule.rule_name):
                return key
        return check

    def _safe(self, name: str, value: Any) -> bool:
        values = value if isinstance(value, list) else [value]
        return all(v is None or _is_safe(self.schema, self.repeats, name, v) for v in values)

    def _shown(self, name: str, value: Any) -> Any:
        return _redact_value(self.schema, self.repeats, name, value)

    def read(self, issue: dict[str, Any]) -> dict[str, Any]:
        check = str(issue.get("check") or "unknown")
        # Answers are keyed by their path in the form, group/question.
        question = str(issue.get("field") or "").rsplit("/", 1)[-1]
        value = issue.get("value")
        # A custom check can have a built-in one's key: its value is an answer.
        measured = check in _MEASURED and check not in self._by_check
        if not (measured and isinstance(value, int | float)):
            value = self._shown(question, value)
        values = (issue.get("metadata") or {}).get("values")
        finding = {
            "check": self.name(check),
            "question": question,
            "value": value,
            "message": self._message(check, question, issue),
        }
        if isinstance(values, dict):
            finding["values"] = {name: self._shown(name, v) for name, v in values.items()}
        return finding

    def _message(self, check: str, question: str, issue: dict[str, Any]) -> str:
        message = str(issue.get("message") or "")
        metadata = issue.get("metadata") or {}
        values = metadata.get("values")
        if isinstance(values, dict):  # a formula check: every answer it read
            if all(self._safe(name, value) for name, value in values.items()):
                return message
            rule = self._rules.get(str(metadata.get("rule_id")))
            # As it was written, ${question} where the answer goes.
            template = ((rule.rule_data or {}).get("issue") if rule else None) or ""
            return template or f"{self.name(check)}: it reads a text answer, not shown here."
        built_in = built_in_check_of(check)
        if check in _ALWAYS_ON or (built_in and built_in not in _QUOTES_ANSWERS):
            return message
        if built_in is None:
            # An older rule's message is fixed text; one no longer saved can't be told.
            rule = self._by_check.get(check)
            template = (rule.rule_data or {}).get("issue") if rule else None
            return template or f"{self.name(check)}: open the submission to read it."
        if built_in != "ai_review":
            # The sampling frame's is about several questions, "region, district".
            names = [name.strip() for name in str(issue.get("field") or "").split(",")]
            if all(self._safe(n.rsplit("/", 1)[-1], issue.get("value")) for n in names):
                return message
        return "It quotes an answer, not shown here: open the submission to read it."


def _summary(summary: SubmissionSummary, findings: _Findings) -> dict[str, Any]:
    out = summary.model_dump(exclude={"daily", "durations", "duration_from_start_end", "checks"})
    return {**out, "flagged_by": {findings.name(c): n for c, n in summary.checks.items()}}


def _findings(db: Any, survey: SurveyConfig) -> _Findings:
    rules = db.query(ValidationRule).filter(ValidationRule.survey_id == survey.survey_id)
    return _Findings(survey, rules.order_by(ValidationRule.created_at).all())


def list_flagged_submissions(
    survey_id: SurveyId,
    status: Annotated[
        Literal["needs_review", "on_hold"],
        Field(
            description="needs_review: flagged, with no decision yet. on_hold: put on hold, waiting for an answer from the field"
        ),
    ] = "needs_review",
    check: Annotated[
        str | None, Field(description="Only those this check flagged, as flagged_by names it")
    ] = None,
    enumerator: Annotated[
        str | None,
        Field(description="Only this enumerator's, as get_enumerator_results names them"),
    ] = None,
    start_date: StartDate = None,
    end_date: EndDate = None,
    limit: Annotated[int, Field(ge=1, le=_MAX_LISTED, description="How many to return")] = 20,
    offset: Annotated[
        int, Field(ge=0, description="How many to skip, to read on from an earlier answer")
    ] = 0,
) -> dict[str, Any]:
    """The submissions waiting for a reviewer, most findings first: for each, who collected it, when it was sent, what the checks found and the page to open it on. Never the whole submission: only the answers the checks read, with text shown as its length."""
    with _session() as db:
        user = _caller(db, _TESTS)
        survey = _survey(db, user, survey_id)
        enumerator_field = get_enumerator_field(survey.config_data)
        if enumerator and not enumerator_field:
            raise ToolError("This survey's settings don't say which question names the enumerator.")
        findings = _findings(db, survey)
        with _app_errors():
            rows = within_dates(
                survey_rows(db, survey.survey_id), _day(start_date), _day(end_date)
            ).all()
        queue = ReviewQueue(
            rows,
            QueueFilters(
                tab=status,
                issues=[findings.key(check)] if check else [],
                enumerators=[enumerator] if enumerator else [],
            ),
            enumerator_field=enumerator_field,
            sampling_cols=[],
        )
        submissions, _ = queue.submissions("issues")
        page = submissions[offset : offset + limit]
        result: dict[str, Any] = {
            "total": len(submissions),
            "needs_review": queue.tab_counts["needs_review"],
            "on_hold": queue.tab_counts["on_hold"],
            # Leaves the check filter out: what else could be asked for.
            "flagged_by": {findings.name(c): n for c, n in queue.issue_counts()},
            "submissions": [_listed(survey, sub, enumerator_field, findings) for sub in page],
        }
        if offset + len(page) < len(submissions):
            result["next_offset"] = offset + len(page)
        if not has_checks_on(survey):
            result["note"] = "No checks are on, so nothing new is flagged: turn checks on first."
        return result


def _listed(
    survey: SurveyConfig,
    sub: SubmissionCurrent,
    enumerator_field: str | None,
    findings: _Findings,
) -> dict[str, Any]:
    return {
        "submission_id": sub._id,
        "sent_at": sub._submission_time.isoformat(),
        "enumerator": answer_text(sub.submission_data, enumerator_field)
        if enumerator_field
        else None,
        "findings": [findings.read(issue) for issue in sub.data_quality_issues or []],
        "link": _survey_page(survey.survey_id, f"submissions/{sub._id}"),
    }


def get_enumerator_results(
    survey_id: SurveyId, start_date: StartDate = None, end_date: EndDate = None
) -> dict[str, Any]:
    """Each enumerator's results, and the whole team's to compare with: submissions, how many were flagged and by which checks, how many need review, are on hold, approved or not approved, the median interview length in minutes and the percentage of "don't know" answers. The same figures as Field Compass's Field team page."""
    with _session() as db:
        user = _caller(db, _TESTS)
        survey = _survey(db, user, survey_id)
        if not get_enumerator_field(survey.config_data):
            raise ToolError(
                "This survey's settings don't say which question names the enumerator: "
                "its owner can set it with update_survey_settings."
            )
        findings = _findings(db, survey)
        with _app_errors():
            results = get_performance_data(survey, db, _day(start_date), _day(end_date))
        return {
            "team": _summary(results.team, findings) if results.team else None,
            "enumerators": [_summary(one, findings) for one in results.enumerators],
            "no_enumerator_recorded": _summary(results.no_enumerator, findings)
            if results.no_enumerator
            else None,
            "link": _survey_page(survey.survey_id, "team"),
        }


def review_submission(
    survey_id: SurveyId,
    submission_id: Annotated[
        int, Field(description="The submission's id, from list_flagged_submissions")
    ],
    decision: Annotated[
        Literal["approved", "not_approved", "on_hold", "undecided"],
        Field(
            description="approved: the data is good. not_approved: something is wrong with the data. on_hold: waiting for an answer from the field. undecided: takes the decision back"
        ),
    ],
) -> dict[str, Any]:
    """Record the user's decision on one submission: approve it, flag it as not approved or on hold, or take a decision back. It replaces the decision there was and is sent to Kobo. Only for a submission the user has decided on: never decide for them. If they say "flag" without saying which, ask whether they mean not approved or on hold."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id, "editor")
        with _app_errors():
            before, _ = require_submission_access(
                db, user, survey.survey_id, submission_id, "editor"
            )
            was = before.kobo_validation_status
            after = update_submission_validation_status(
                submission_id,
                ValidationStatusUpdate(validation_status=_STATUSES[decision]),
                UUID(str(survey.survey_id)),
                db,
                user,
            )
        return {
            "submission_id": submission_id,
            "decision": after.kobo_validation_status or "Undecided",
            "was": was or "Undecided",
            "sent_to_kobo": not sample_survey.is_sample(survey),
            "link": _survey_page(survey.survey_id, f"submissions/{submission_id}"),
        }
