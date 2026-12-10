"""
Saving checks: the one path the rule editor, the AI writer and MCP all take.

A formula check (``syntax: "xlsform"``) is validated against the survey's
stored form before it is saved; a check with errors is refused with the
report, and warnings travel back with the saved check. Older checks without
``syntax`` are saved as they come, as before.

Each check keeps its ``check_id`` for life: flags are matched to their check
by it, so a rename must not orphan them. New checks get ``rule_<8 hex>``.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from database.models import SurveyConfig, User, ValidationRule
from forms.schema import FormSchema
from linter.form_source import schema_from_payload
from rules.formula import SYNTAX, is_formula_rule
from rules.validate import Report, validate_check

SOURCES = frozenset({"manual", "ai", "assistant", "linter"})


class RuleInvalid(Exception):
    def __init__(self, report: Report):
        super().__init__("; ".join(problem.message for problem in report.errors))
        self.report = report


class RuleNameTaken(Exception):
    def __init__(self, name: str):
        super().__init__(f"A check named '{name}' already exists for this survey")
        self.name = name


def stored_schema(survey: SurveyConfig) -> FormSchema:
    """The survey's stored form; never a live Kobo fetch on a save."""
    return schema_from_payload((survey.config_data or {}).get("kobo_tool"))


def check_formula(
    survey: SurveyConfig,
    formula: str,
    message: str | None = None,
    roster_name: str | None = None,
    schema: FormSchema | None = None,
) -> Report:
    return validate_check(
        formula, message, roster_name, schema if schema is not None else stored_schema(survey)
    )


def _formula_of(rule_data: dict[str, Any]) -> Any:
    raw = rule_data.get("check_expression")
    if raw is None:
        raw = rule_data.get("formula")
    return raw.strip() if isinstance(raw, str) else raw


def _message_of(rule_data: dict[str, Any]) -> Any:
    raw = rule_data.get("issue")
    if raw is None:
        raw = rule_data.get("message")
    return raw.strip() if isinstance(raw, str) else raw


def normalize(
    rule_data: dict[str, Any],
    *,
    rule_id: uuid.UUID,
    report: Report,
    source: str | None,
    user: User | None,
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The stored shape of a formula check."""
    existing = existing or {}
    roster_raw = rule_data.get("roster_name")
    roster = roster_raw.strip() if isinstance(roster_raw, str) and roster_raw.strip() else None
    data = {
        "syntax": SYNTAX,
        "check_expression": str(_formula_of(rule_data) or ""),
        "issue": str(_message_of(rule_data) or ""),
        "roster_name": roster,
        "variables_involved": report.references,
        "check_id": existing.get("check_id") or f"rule_{rule_id.hex[:8]}",
        "source": existing.get("source") or (source if source in SOURCES else "manual"),
    }
    created_by = existing.get("created_by") or (str(user.user_id) if user is not None else None)
    if created_by:
        data["created_by"] = created_by
    return data


def _ensure_name_free(
    db: Session, survey: SurveyConfig, name: str, rule_id: uuid.UUID | None = None
) -> None:
    query = db.query(ValidationRule).filter(
        ValidationRule.survey_id == survey.survey_id, ValidationRule.rule_name == name
    )
    if rule_id is not None:
        query = query.filter(ValidationRule.rule_id != rule_id)
    if query.first() is not None:
        raise RuleNameTaken(name)


def _prepared(
    survey: SurveyConfig,
    rule_data: dict[str, Any],
    *,
    rule_id: uuid.UUID,
    source: str | None,
    user: User | None,
    existing: dict[str, Any] | None,
    schema: FormSchema | None,
) -> tuple[dict[str, Any], Report]:
    from rules.validate import Problem

    if not is_formula_rule(rule_data):
        if is_formula_rule(existing):
            raise RuleInvalid(
                Report(
                    errors=[
                        Problem(
                            'This check uses an XLSForm formula (`syntax: "xlsform"`) and '
                            'cannot be overwritten without `syntax: "xlsform"`.'
                        )
                    ]
                )
            )
        data = dict(rule_data)
        if existing and existing.get("check_id"):
            data["check_id"] = existing["check_id"]  # a rename keeps its flags
        if existing and existing.get("source") and not data.get("source"):
            data["source"] = existing["source"]
        return data, Report()

    raw_formula = _formula_of(rule_data)
    if raw_formula is None:
        raw_formula = ""
    if not isinstance(raw_formula, str):
        raise RuleInvalid(Report(errors=[Problem("The formula must be text.")]))
    raw_message = _message_of(rule_data)
    if raw_message is not None and not isinstance(raw_message, str):
        raise RuleInvalid(Report(errors=[Problem("The message must be text.", "message")]))
    raw_roster = rule_data.get("roster_name")
    if raw_roster is not None and not isinstance(raw_roster, str):
        raise RuleInvalid(Report(errors=[Problem("The repeat name must be text.", "roster_name")]))

    report = check_formula(
        survey,
        raw_formula,
        raw_message,
        raw_roster or None,
        schema,
    )
    if not report.ok:
        raise RuleInvalid(report)
    data = normalize(
        rule_data, rule_id=rule_id, report=report, source=source, user=user, existing=existing
    )
    return data, report


def create_rule(
    db: Session,
    survey: SurveyConfig,
    user: User | None,
    *,
    rule_name: str,
    rule_data: dict[str, Any],
    is_active: bool = True,
    source: str | None = None,
    schema: FormSchema | None = None,
) -> tuple[ValidationRule, Report]:
    """Validate and add a check (not committed). Raises RuleInvalid or RuleNameTaken."""
    _ensure_name_free(db, survey, rule_name)
    rule_id = uuid.uuid4()
    data, report = _prepared(
        survey, rule_data, rule_id=rule_id, source=source, user=user, existing=None, schema=schema
    )
    rule = ValidationRule(
        rule_id=rule_id,
        survey_id=survey.survey_id,
        rule_name=rule_name,
        rule_data=data,
        is_active=is_active,
    )
    db.add(rule)
    return rule, report


def update_rule(
    db: Session,
    survey: SurveyConfig,
    user: User | None,
    rule: ValidationRule,
    *,
    rule_name: str | None = None,
    rule_data: dict[str, Any] | None = None,
    is_active: bool | None = None,
    schema: FormSchema | None = None,
) -> Report:
    """Validate and apply changes (not committed). Raises RuleInvalid or RuleNameTaken."""
    report = Report()
    if rule_name is not None and rule_name != rule.rule_name:
        _ensure_name_free(db, survey, rule_name, rule.rule_id)
    new_data: dict[str, Any] | None = None
    if rule_data is not None:
        new_data, report = _prepared(
            survey,
            rule_data,
            rule_id=rule.rule_id,
            source=None,
            user=user,
            existing=rule.rule_data or {},
            schema=schema,
        )
    if rule_name is not None and rule_name != rule.rule_name:
        rule.rule_name = rule_name
    if new_data is not None:
        rule.rule_data = new_data
    if is_active is not None:
        rule.is_active = is_active
    return report
