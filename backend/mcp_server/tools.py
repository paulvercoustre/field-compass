"""
What an assistant connected over MCP can do, as the user whose token it has.

Reading needs viewer access to a survey; saving, changing and deleting checks
need editor access, as in the app. An assistant reads the form, answer
summaries and checks, and when it tests a check, the values of the questions
that check reads for a few flagged submissions -- free text replaced by its
length. Never whole submissions: what it reads goes to its AI provider.
The daily review's tools are in review_tools.py, progress and data quality by
question in results_tools.py, setting up in setup_tools.py.

Checks it saves are marked as the assistant's, are on, and run on the
survey's submissions seconds later (services/rechecks.py).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from limits import parse
from limits.storage import storage_from_string
from limits.strategies import MovingWindowRateLimiter
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.models import SubmissionCurrent, SurveyAccess, SurveyConfig, User, ValidationRule
from etl.dk_utils import dk_numeric_codes, dk_string_tokens, dk_text_answers
from linter.form_source import load_survey_form
from mcp_server.form_check import with_form_check
from pretest.played import MAX_PEOPLE, Person, play
from pretest.report import Pretest
from routers.surveys import mcp_access_enabled
from rules.formula import FormulaError
from rules.guide import syntax_guide
from rules.preview import preview_check
from rules.service import RuleInvalid, RuleNameTaken, check_formula, create_rule, update_rule
from services import app_events, kobo_updates, sample_survey
from services.check_names import CheckNames, rule_key
from services.database import SessionLocal
from services.form_context import describe_form, repeats_of, stored_form, summarize_answers
from services.permissions import get_own_permission
from settings import get_settings

INSTRUCTIONS = """Field Compass runs data quality checks on KoboToolbox surveys. With these tools you help the user set a survey up, review the submissions its checks flagged, and write consistency checks for it: formulas, in the XLSForm expression language, that are TRUE when an answer looks wrong.

Setting up, when the user is new or list_surveys has nothing:
1. get_setup says what is done and what is still to do, with the page for each step.
2. Connecting Kobo happens in Field Compass, on the page get_setup links to. Never ask the user for their Kobo API key or password in the chat: send them to that page.
3. Without a Kobo project at hand, add_sample_survey adds a survey of sample submissions to try everything on.
4. list_kobo_projects, then add_survey for the project the user picks. Its submissions start coming in from Kobo on their own, and its suggested checks turn on by themselves once enough are in; turn_on_suggested_checks does it now.
5. get_survey_settings shows a survey's identifiers, "don't know" codes, collection period, targets, interview length and built-in checks; its owner can change them with update_survey_settings. Ask how many interviews are planned, in all or per group, and set the targets: get_progress measures against them.

Reviewing submissions, day to day:
1. list_flagged_submissions gives those waiting for a decision, with what the checks found and a link to each.
2. get_enumerator_results gives each enumerator's figures beside the team's, to see whose interviews need attention.
3. get_question_quality gives the questions to look at first: many "don't know" answers, flags, corrections or rushed answers.
4. get_progress says how far collection is from its targets, and which groups are behind.
5. review_submission records a decision and sends it to Kobo. The user decides, not you: show what was found, and call it only for the submissions and decisions they name.
You don't see the whole submission. When a finding isn't enough to decide on, give the user its link.

Writing checks:
1. list_surveys, then get_form for the survey: question names, types and choice codes.
2. get_data_summary to see the answers' ranges and options, so checks fit the data.
3. get_check_syntax once, for the formula language (it differs from Kobo constraints: a check describes the problem).
4. test_check each check before saving: it says what is wrong with the formula and how many submissions it would flag, with examples.
5. create_checks to save them. They run on the survey's submissions seconds later.

Before the pilot, pretest_form tests the form and its checks. Run it without people first: it reads the form and runs simulated interviews through it. Give the user one list of what to fix, the errors first, whichever way each problem was found. Then read the form and play realistic people who differ from one another, open answers included, and give it their answers: it says what the form refused, skipped or flagged. Write what each person would really say, not what the skip logic and constraints want. To see the survey with data in it, make_test_copy makes a copy filled with simulated interviews: a survey of its own, apart from the real one.

Prefer checks of consistency between answers. Single-answer ranges belong in the form's own constraints. Use list_checks to see what exists before adding."""

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
# Adds something new and leaves what is there as it was.
WRITES = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
# Changes or deletes what is there: clients may ask the user first.
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

_limiter_storage = storage_from_string(get_settings().ratelimit_storage_uri)
_limiter = MovingWindowRateLimiter(_limiter_storage)
_CALLS = parse("120/minute")
_TESTS = parse("30/minute")
_LEVEL_RANK = {"viewer": 0, "editor": 1, "owner": 2}


def reset_rate_limits() -> None:
    """Clear in-memory rate-limit counters (used by test fixtures)."""
    reset = getattr(_limiter_storage, "reset", None)
    if callable(reset):
        reset()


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
    if not _limiter.hit(limit, "mcp_user", token.subject):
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
    survey = db.query(SurveyConfig).filter(SurveyConfig.survey_id == survey_uuid).first()
    if survey is None:
        raise ToolError("No such survey: use one from list_surveys.")
    own_level = get_own_permission(db, user, survey)
    if own_level is None:
        raise ToolError("You don't have access to this survey.")
    if not mcp_access_enabled(survey):
        raise ToolError("AI assistant access is turned off for this survey.")
    if _LEVEL_RANK.get(own_level, -1) < _LEVEL_RANK[level]:
        raise ToolError(
            {
                "editor": "You can read this survey but not change its checks or review its submissions: that needs editor access.",
                "owner": "Only the survey's owner can change its settings.",
            }.get(level, "You don't have access to this survey.")
        )
    return survey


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
        min_length=1,
        max_length=255,
        description="Short name for the problem, e.g. 'Processor that doesn't distil'",
    )
    formula: str = Field(
        min_length=1,
        max_length=4000,
        description="XLSForm formula that is TRUE when there is a problem",
    )
    message: str = Field(
        default="",
        max_length=1000,
        description="What the reviewer reads: the problem and what to verify. ${q} shows an answer, {formula} a computed value",
    )
    roster_name: str | None = Field(
        default=None,
        max_length=255,
        description="A repeat's name, to check each of its entries; omit otherwise",
    )

    @field_validator("name")
    @classmethod
    def _name_non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Give the check a name.")
        return stripped


def _visible_surveys(db: Session, user: User) -> list[tuple[SurveyConfig, str]]:
    """The surveys the user can open whose owner lets assistants read them, with the user's access."""
    shared_levels: dict[UUID, str] = dict(
        db.query(SurveyAccess.survey_id, SurveyAccess.permission_level)
        .filter(SurveyAccess.user_id == user.user_id)
        .all()  # type: ignore[arg-type]
    )
    ownership = SurveyConfig.user_id == user.user_id
    access_filter = (
        or_(ownership, SurveyConfig.survey_id.in_(shared_levels)) if shared_levels else ownership
    )
    return [
        (s, "owner" if s.user_id == user.user_id else shared_levels[s.survey_id])
        for s in db.query(SurveyConfig)
        .filter(access_filter)
        .order_by(SurveyConfig.survey_name)
        .all()
        if mcp_access_enabled(s)
    ]


def _submission_counts(
    db: Session, ids: list[UUID]
) -> tuple[dict[UUID, int], dict[UUID, datetime]]:
    """How many submissions each survey has, and when the last came in."""
    counts: dict[UUID, int] = {}
    latest: dict[UUID, datetime] = {}
    if ids:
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
    return counts, latest


def list_surveys() -> dict[str, Any]:
    """The surveys you can open, with your access, how many submissions each has and when the last came in."""
    with _session() as db:
        user = _caller(db)
        surveys = _visible_surveys(db, user)
        counts, latest = _submission_counts(db, [s.survey_id for s, _ in surveys])
        return {
            "surveys": [
                {
                    "survey_id": str(s.survey_id),
                    "name": s.survey_name,
                    "your_access": level,
                    # Made-up submissions, to try the app.
                    "sample": sample_survey.is_sample(s),
                    "submissions": counts.get(s.survey_id, 0),
                    "last_submission": latest[s.survey_id].isoformat()
                    if s.survey_id in latest
                    else None,
                }
                for s, level in surveys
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
                "typed_in_text_questions": sorted(dk_text_answers(special)),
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
        user = _caller(db, _TESTS)
        survey = _survey(db, user, survey_id)
        return summarize_answers(db, survey, questions)


class PersonInput(BaseModel):
    who: str = Field(min_length=1, max_length=200, description="Who they are, in a few words")
    answers: dict[str, Any] = Field(
        description=(
            "Their answers by question name: choice codes (several separated by spaces), numbers, "
            "dates as YYYY-MM-DD, or text. For a repeat, its name with a list of entries, each an "
            "object of answers. Leave out questions that don't apply to them"
        )
    )


def pretest_form(
    survey_id: SurveyId,
    people: Annotated[
        list[PersonInput] | None,
        Field(
            max_length=MAX_PEOPLE,
            description="People you play, with their answers; omit to try every question and check with simulated answers",
        ),
    ] = None,
) -> dict[str, Any]:
    """Test the form and its checks before fieldwork. Without people: every problem found by reading the form (form_problems: questions that can be left blank, numbers with no limits, skip logic or codes that don't match, and more), and by simulated interviews (findings and checks: questions no one reaches, constraints that refuse everything, checks that never fire). With people you play: what the form refused, skipped or flagged. That is not a fault by itself: your answer may be the slip, and a limit may come from the survey's design, such as which groups are interviewed in which district. Ask the user before calling it one. Nothing is saved or sent to Kobo, and no submission is read."""
    with _session() as db:
        user = _caller(db, _TESTS)
        survey = _survey(db, user, survey_id)
        stored = load_survey_form(survey)
        if stored.schema.is_empty:
            raise ToolError(
                "This survey has no stored form yet: refresh it from Kobo in Field Compass."
            )
        pretest = Pretest(db, survey, stored.schema, logic_missing=stored.logic_missing)
        if people:
            result = play(pretest, [Person(p.who, p.answers) for p in people])
            # The assistant wrote the answers: it needs what became of them.
            result.pop("interviews")
            return result
        report = pretest.run().as_dict()
        with_form_check(report, survey, stored)
        return report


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
        names = CheckNames(survey.config_data)
        checks = []
        for rule in rules:
            data = rule.rule_data or {}
            checks.append(
                {
                    "check_id": str(rule.rule_id),
                    "name": names.rule(rule),
                    "formula": data.get("check_expression", ""),
                    "syntax": data.get("syntax") or "legacy (Python-style, not XLSForm)",
                    "message": data.get("issue", ""),
                    "roster_name": data.get("roster_name"),
                    "written_by": data.get("source") or "user",
                    "active": bool(rule.is_active),
                    "submissions_flagged": flagged.get(rule_key(rule), 0),
                }
            )
        return {"checks": checks}


def get_check_syntax() -> str:
    """How to write a check's formula and message: operators, functions, missing answers, repeats, and what makes a good check. Read it before writing checks."""
    with _session() as db:
        _caller(db)
    return syntax_guide()


def test_check(
    survey_id: SurveyId,
    formula: Annotated[
        str,
        Field(
            min_length=1,
            max_length=4000,
            description="XLSForm formula that is TRUE when there is a problem",
        ),
    ],
    message: Annotated[
        str,
        Field(max_length=1000, description="The reviewer's message, with ${q} and {formula}"),
    ] = "",
    roster_name: Annotated[
        str | None,
        Field(max_length=255, description="A repeat's name, to check each entry"),
    ] = None,
) -> dict[str, Any]:
    """Check a formula against the form and run it on the stored submissions, without saving: what is wrong with it, how many submissions it flags, and a few examples with the values it read (text answers shown as their length)."""
    with _session() as db:
        user = _caller(db, _TESTS)
        survey = _survey(db, user, survey_id, "editor")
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
    """Save checks to the survey. Each is checked against the form first: those with errors are not saved and come back with what is wrong. Saved checks are on, and run on the survey's submissions seconds later."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id, "editor")
        saved, refused = [], []
        for check in checks:
            try:
                with db.begin_nested():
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
            except (RuleNameTaken, IntegrityError):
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
            kobo_updates.update_soon(db, survey)
        db.commit()
        return {
            "saved": saved,
            "refused": refused,
            "note": "Saved checks run on the survey's submissions in a few seconds.",
        }


def update_check(
    survey_id: SurveyId,
    check_id: Annotated[
        str, Field(description="The check's id, from list_checks or create_checks")
    ],
    name: Annotated[str | None, Field(min_length=1, max_length=255)] = None,
    formula: Annotated[str | None, Field(min_length=1, max_length=4000)] = None,
    message: Annotated[str | None, Field(max_length=1000)] = None,
    roster_name: Annotated[
        str | None,
        Field(max_length=255, description="A repeat's name; '' to check once per submission"),
    ] = None,
) -> dict[str, Any]:
    """Change a check's name, formula, message or repeat. A new formula is checked against the form first. The check keeps its id, so its flags stay matched."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id, "editor")
        rule = _rule(db, survey, check_id)
        clean_name: str | None = None
        if name is not None:
            clean_name = name.strip()
            if not clean_name:
                raise ToolError("Give the check a name.")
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
                rule_name=clean_name,
                rule_data=data if changed else None,
            )
            db.flush()
        except RuleInvalid as exc:
            return {"ok": False, **exc.report.as_dict()}
        except (RuleNameTaken, IntegrityError):
            raise ToolError("A check with this name exists already.") from None
        kobo_updates.update_soon(db, survey)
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
    """Turn a check on or off. An off check stays saved and stops flagging seconds later."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id, "editor")
        rule = _rule(db, survey, check_id)
        rule.is_active = active
        if active:
            app_events.record_checks_on(db, user, survey)
        kobo_updates.update_soon(db, survey)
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
        name = CheckNames(survey.config_data).rule(rule)
        db.delete(rule)
        kobo_updates.update_soon(db, survey)
        db.commit()
        return {"deleted": name}


def register(server: MCPServer) -> None:
    """Every tool has a title and says whether it only reads, only adds, or changes or
    deletes what is there: Claude's connectors directory requires both."""
    # They build on the helpers here.
    from mcp_server.copy_tools import make_test_copy
    from mcp_server.results_tools import get_progress, get_question_quality
    from mcp_server.review_tools import (
        DECIDES,
        get_enumerator_results,
        list_flagged_submissions,
        review_submission,
    )
    from mcp_server.setup_tools import (
        KOBO_READ,
        KOBO_WRITES,
        add_sample_survey,
        add_survey,
        get_setup,
        get_survey_settings,
        list_kobo_projects,
        turn_on_suggested_checks,
        update_survey_settings,
    )

    tools = (
        (get_setup, "Check what's set up", READ_ONLY),
        (list_kobo_projects, "List your Kobo projects", KOBO_READ),
        (add_survey, "Add a Kobo project as a survey", KOBO_WRITES),
        (add_sample_survey, "Add a sample survey", WRITES),
        (turn_on_suggested_checks, "Turn on suggested checks", DESTRUCTIVE),
        (get_survey_settings, "Read a survey's settings", READ_ONLY),
        (update_survey_settings, "Change a survey's settings", DESTRUCTIVE),
        (list_surveys, "List surveys", READ_ONLY),
        (get_form, "Read a survey's form", READ_ONLY),
        (get_data_summary, "Summarize a survey's answers", READ_ONLY),
        (list_flagged_submissions, "List flagged submissions", READ_ONLY),
        (get_enumerator_results, "Read each enumerator's results", READ_ONLY),
        (get_question_quality, "Read data quality by question", READ_ONLY),
        (get_progress, "Read progress towards targets", READ_ONLY),
        (review_submission, "Approve or flag a submission", DECIDES),
        (pretest_form, "Pre-test a form", READ_ONLY),
        (make_test_copy, "Make a test copy of a survey", KOBO_WRITES),
        (list_checks, "List a survey's checks", READ_ONLY),
        (test_check, "Test a check", READ_ONLY),
        (get_check_syntax, "Read the check formula guide", READ_ONLY),
        (create_checks, "Add checks", WRITES),
        (update_check, "Change a check", DESTRUCTIVE),
        (set_check_active, "Turn a check on or off", DESTRUCTIVE),
        (delete_check, "Delete a check", DESTRUCTIVE),
    )
    for fn, title, hints in tools:
        server.tool(
            title=title,
            # Clients that predate a tool's own title read it from its annotations.
            annotations=hints.model_copy(update={"title": title}),
            structured_output=False if fn is get_check_syntax else None,
        )(fn)
