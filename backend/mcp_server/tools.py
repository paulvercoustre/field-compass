"""
What an assistant connected over MCP can do, as the user whose token it has.

Reading needs viewer access to a survey; saving, changing and deleting checks
need editor access, as in the app. An assistant reads the form, answer
summaries and checks, and when it tests a check, the values of the questions
that check reads for a few flagged submissions -- free text replaced by its
length. Never whole submissions: what it reads goes to its AI provider.

Checks it saves are marked as the assistant's, are on, and run at the next
pull from Kobo.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import HTTPException
from limits import parse
from limits.storage import storage_from_string
from limits.strategies import MovingWindowRateLimiter
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from database.models import SubmissionCurrent, SurveyConfig, User, ValidationRule
from etl.dk_utils import dk_numeric_codes, dk_string_tokens
from rules.formula import FormulaError
from rules.guide import syntax_guide
from rules.preview import preview_check
from rules.service import RuleInvalid, RuleNameTaken, check_formula, create_rule, update_rule
from services import app_events
from services.database import SessionLocal
from services.form_context import describe_form, repeats_of, stored_form, summarize_answers
from services.permissions import get_accessible_surveys, get_user_permission, require_survey_access
from settings import get_settings

INSTRUCTIONS = """Field Compass runs data quality checks on KoboToolbox surveys. With these tools you help the user write consistency checks for a survey: formulas, in the XLSForm expression language, that are TRUE when an answer looks wrong.

Work like this:
1. list_surveys, then get_form for the survey: question names, types and choice codes.
2. get_data_summary to see the answers' ranges and options, so checks fit the data.
3. get_check_syntax once, for the formula language (it differs from Kobo constraints: a check describes the problem).
4. test_check each check before saving: it says what is wrong with the formula and how many submissions it would flag, with examples.
5. create_checks to save them. They run at the next pull from Kobo.

Prefer checks of consistency between answers. Single-answer ranges belong in the form's own constraints. Use list_checks to see what exists before adding."""

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITES = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
DELETES = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

_limiter = MovingWindowRateLimiter(storage_from_string(get_settings().ratelimit_storage_uri))
_CALLS = parse("120/minute")
_TESTS = parse("30/minute")


# --------------------------------------------------------------------------
# Who is calling, and on which survey
# --------------------------------------------------------------------------


@contextmanager
def _session() -> Iterator[Session]:
    with SessionLocal() as db:
        yield db


def _caller(db: Session, limit: Any = _CALLS) -> User:
    token = get_access_token()
    if token is None or not token.subject:
        raise ToolError("Not signed in: connect with a Field Compass token.")
    key = (token.claims or {}).get("token_id") or token.subject
    if not _limiter.hit(limit, "mcp", key):
        raise ToolError("Too many requests: wait a minute and try again.")
    user = db.query(User).filter(User.user_id == UUID(token.subject)).first()
    if user is None or not user.is_active:
        raise ToolError("This account can't be used.")
    return user


def _survey(db: Session, user: User, survey_id: str, level: str = "viewer") -> SurveyConfig:
    try:
        survey_uuid = UUID(str(survey_id))
    except ValueError:
        raise ToolError(f"'{survey_id}' isn't a survey id: use one from list_surveys.") from None
    try:
        return require_survey_access(db, user, survey_uuid, min_level=level)  # type: ignore[arg-type]
    except HTTPException as exc:
        if exc.status_code == 404:
            raise ToolError("No such survey: use one from list_surveys.") from None
        raise ToolError(
            "You can read this survey but not change its checks: that needs editor access."
            if level == "editor"
            else "You don't have access to this survey."
        ) from None


def _rule(db: Session, survey: SurveyConfig, check_id: str) -> ValidationRule:
    try:
        rule_uuid = UUID(str(check_id))
    except ValueError:
        raise ToolError(f"'{check_id}' isn't a check id: use one from list_checks.") from None
    rule = (
        db.query(ValidationRule)
        .filter(ValidationRule.rule_id == rule_uuid, ValidationRule.survey_id == survey.survey_id)
        .first()
    )
    if rule is None:
        raise ToolError("No such check in this survey: use one from list_checks.")
    return rule


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------

SurveyId = Annotated[str, Field(description="The survey's id, from list_surveys")]


class CheckInput(BaseModel):
    name: str = Field(
        description="Short name for the problem, e.g. 'Processor that doesn't distil'"
    )
    formula: str = Field(description="XLSForm formula that is TRUE when there is a problem")
    message: str = Field(
        default="",
        description="What the reviewer reads: the problem and what to verify. ${q} shows an answer, {formula} a computed value",
    )
    roster_name: str | None = Field(
        default=None, description="A repeat's name, to check each of its entries; omit otherwise"
    )


def list_surveys() -> dict[str, Any]:
    """The surveys you can open, with your access, how many submissions each has and when the last came in."""
    with _session() as db:
        user = _caller(db)
        surveys = get_accessible_surveys(db, user)
        ids = [s.survey_id for s in surveys]
        counts: dict[UUID, int] = {}
        latest: dict[UUID, datetime] = {}
        for survey_id, count, last in (
            db.query(
                SubmissionCurrent.survey_id,
                func.count(),
                func.max(SubmissionCurrent._submission_time),
            )
            .filter(SubmissionCurrent.survey_id.in_(ids))
            .group_by(SubmissionCurrent.survey_id)
            .all()
        ):
            counts[survey_id] = count
            if last is not None:
                latest[survey_id] = last
        return {
            "surveys": [
                {
                    "survey_id": str(s.survey_id),
                    "name": s.survey_name,
                    "your_access": get_user_permission(db, user, s.survey_id),
                    "submissions": counts.get(s.survey_id, 0),
                    "last_submission": latest[s.survey_id].isoformat()
                    if s.survey_id in latest
                    else None,
                }
                for s in surveys
            ]
        }


def get_form(
    survey_id: SurveyId,
    language: Annotated[
        str | None, Field(description="A label language of the form; omit for the survey's own")
    ] = None,
    questions: Annotated[
        list[str] | None, Field(description="Only these question names; omit for all")
    ] = None,
) -> dict[str, Any]:
    """The survey's questions: names, types, labels, skip logic, constraints, repeats and choice codes. Formulas use these names and codes."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id)
        schema = stored_form(survey)
        if schema.is_empty:
            raise ToolError(
                "This survey has no stored form yet: refresh it from Kobo in Field Compass."
            )
        special = (survey.config_data or {}).get("special_values") or {}
        return {
            "survey": survey.survey_name,
            "languages": schema.languages,
            "dont_know_codes": {
                "numeric": dk_numeric_codes(special),
                "text": sorted(dk_string_tokens(special)),
                "note": "Answers with these codes never make a check fire; test them with dont-know(${q}).",
            },
            "repeats": repeats_of(survey),
            "questions": describe_form(survey, language, questions),
        }


def get_data_summary(
    survey_id: SurveyId,
    questions: Annotated[
        list[str] | None, Field(description="Only these question names; omit for all")
    ] = None,
) -> dict[str, Any]:
    """Per question: how many answered, skipped or said don't know; number ranges and quantiles; how often each option was picked. Aggregates only, never a submission."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id)
        return summarize_answers(db, survey, questions)


def list_checks(survey_id: SurveyId) -> dict[str, Any]:
    """The survey's custom checks: formula, message, who wrote it, whether it's on, and how many submissions it flagged at the last pull."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id)
        flagged: Counter[str] = Counter()
        for (issues,) in db.query(SubmissionCurrent.data_quality_issues).filter(
            SubmissionCurrent.survey_id == survey.survey_id
        ):
            checks = {
                str(issue["check"])
                for issue in issues or []
                if isinstance(issue, dict) and issue.get("check")
            }
            flagged.update(checks)
        rules = (
            db.query(ValidationRule)
            .filter(ValidationRule.survey_id == survey.survey_id)
            .order_by(ValidationRule.created_at)
            .all()
        )
        checks = []
        for rule in rules:
            data = rule.rule_data or {}
            checks.append(
                {
                    "check_id": str(rule.rule_id),
                    "name": rule.rule_name,
                    "formula": data.get("check_expression", ""),
                    "syntax": data.get("syntax") or "legacy (Python-style, not XLSForm)",
                    "message": data.get("issue", ""),
                    "roster_name": data.get("roster_name"),
                    "written_by": data.get("source") or "user",
                    "active": bool(rule.is_active),
                    "submissions_flagged": flagged.get(
                        str(data.get("check_id") or rule.rule_name), 0
                    ),
                }
            )
        return {"checks": checks}


def get_check_syntax() -> str:
    """How to write a check's formula and message: operators, functions, missing answers, repeats, and what makes a good check. Read it before writing checks."""
    return syntax_guide()


def test_check(
    survey_id: SurveyId,
    formula: Annotated[
        str, Field(description="XLSForm formula that is TRUE when there is a problem")
    ],
    message: Annotated[
        str, Field(description="The reviewer's message, with ${q} and {formula}")
    ] = "",
    roster_name: Annotated[
        str | None, Field(description="A repeat's name, to check each entry")
    ] = None,
) -> dict[str, Any]:
    """Check a formula against the form and run it on the stored submissions, without saving: what is wrong with it, how many submissions it flags, and a few examples with the values it read (text answers shown as their length)."""
    with _session() as db:
        user = _caller(db, _TESTS)
        survey = _survey(db, user, survey_id)
        report = check_formula(survey, formula, message, roster_name)
        if not report.ok:
            return {"ok": False, **report.as_dict()}
        try:
            result = preview_check(
                db,
                survey,
                {"check_expression": formula, "issue": message, "roster_name": roster_name},
                redact_text=True,
            )
        except FormulaError as exc:
            raise ToolError(str(exc)) from None
        # The submission number lets the user open the example; when it came in
        # says nothing about the check, so it stays here.
        for example in result["examples"]:
            example.pop("submitted_at", None)
        return {**report.as_dict(), **result}


def create_checks(
    survey_id: SurveyId,
    checks: Annotated[
        list[CheckInput], Field(description="The checks to save", min_length=1, max_length=50)
    ],
) -> dict[str, Any]:
    """Save checks to the survey. Each is checked against the form first: those with errors are not saved and come back with what is wrong. Saved checks are on, and run at the next pull from Kobo."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id, "editor")
        saved, refused = [], []
        for check in checks:
            try:
                rule, report = create_rule(
                    db,
                    survey,
                    user,
                    rule_name=check.name.strip()[:255],
                    rule_data={
                        "syntax": "xlsform",
                        "check_expression": check.formula,
                        "issue": check.message,
                        "roster_name": check.roster_name,
                    },
                    source="assistant",
                )
                db.flush()
            except RuleInvalid as exc:
                refused.append({"name": check.name, **exc.report.as_dict()})
                continue
            except RuleNameTaken:
                refused.append(
                    {
                        "name": check.name,
                        "errors": [{"message": "A check with this name exists already."}],
                    }
                )
                continue
            saved.append(
                {
                    "check_id": str(rule.rule_id),
                    "name": rule.rule_name,
                    "warnings": [problem.as_dict() for problem in report.warnings],
                }
            )
        if saved:
            app_events.record(
                db,
                app_events.MCP_CHECKS_CREATED,
                user=user,
                survey_id=survey.survey_id,
                details={"count": len(saved)},
            )
            app_events.record_checks_on(db, user, survey)
        db.commit()
        return {
            "saved": saved,
            "refused": refused,
            "note": "Saved checks run at the next pull from Kobo.",
        }


def update_check(
    survey_id: SurveyId,
    check_id: Annotated[
        str, Field(description="The check's id, from list_checks or create_checks")
    ],
    name: str | None = None,
    formula: str | None = None,
    message: str | None = None,
    roster_name: Annotated[
        str | None, Field(description="A repeat's name; '' to check once per submission")
    ] = None,
) -> dict[str, Any]:
    """Change a check's name, formula, message or repeat. A new formula is checked against the form first. The check keeps its id, so its flags stay matched."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id, "editor")
        rule = _rule(db, survey, check_id)
        data = dict(rule.rule_data or {})
        changed = data.get("syntax") == "xlsform" or formula is not None
        if formula is not None:
            data.update(syntax="xlsform", check_expression=formula)
        if message is not None:
            data["issue"] = message
        if roster_name is not None:
            data["roster_name"] = roster_name or None
        if data.get("syntax") != "xlsform" and (message is not None or roster_name is not None):
            raise ToolError("This is an older Python-style rule: give a formula to change it.")
        try:
            report = update_rule(
                db,
                survey,
                user,
                rule,
                rule_name=name.strip()[:255] if name else None,
                rule_data=data if changed else None,
            )
        except RuleInvalid as exc:
            return {"ok": False, **exc.report.as_dict()}
        except RuleNameTaken:
            raise ToolError("A check with this name exists already.") from None
        db.commit()
        return {
            "ok": True,
            "check_id": str(rule.rule_id),
            "warnings": [p.as_dict() for p in report.warnings],
        }


def set_check_active(
    survey_id: SurveyId,
    check_id: Annotated[str, Field(description="The check's id, from list_checks")],
    active: Annotated[bool, Field(description="True to turn it on, False to turn it off")],
) -> dict[str, Any]:
    """Turn a check on or off. An off check stays saved and stops flagging at the next pull."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id, "editor")
        rule = _rule(db, survey, check_id)
        rule.is_active = active
        if active:
            app_events.record_checks_on(db, user, survey)
        db.commit()
        return {"check_id": str(rule.rule_id), "active": active}


def delete_check(
    survey_id: SurveyId,
    check_id: Annotated[str, Field(description="The check's id, from list_checks")],
) -> dict[str, Any]:
    """Delete a check for good. To stop it for a while, turn it off with set_check_active instead."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id, "editor")
        rule = _rule(db, survey, check_id)
        name = rule.rule_name
        db.delete(rule)
        db.commit()
        return {"deleted": name}


def register(server: MCPServer) -> None:
    for fn in (list_surveys, get_form, get_data_summary, list_checks, test_check):
        server.tool(annotations=READ_ONLY)(fn)
    server.tool(annotations=READ_ONLY, structured_output=False)(get_check_syntax)
    for fn in (create_checks, update_check, set_check_active):
        server.tool(annotations=WRITES)(fn)
    server.tool(annotations=DELETES)(delete_check)
