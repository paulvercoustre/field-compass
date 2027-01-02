"""
Custom checks (validation rules) API.

Owners and editors write checks; viewers read them. A formula check
(``rule_data.syntax == "xlsform"``) is validated against the stored form on
every save: errors are refused with 422 and the report, warnings come back
with the saved check. ``/validate`` and ``/preview`` let the editor say what
is wrong, and what a check would flag, before anything is saved.
"""

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from database.models import ValidationRule
from rules.formula import FormulaError
from rules.preview import preview_check
from rules.service import (
    RuleInvalid,
    RuleNameTaken,
    check_formula,
    create_rule,
    update_rule,
)
from services import app_events, kobo_updates
from services.auth import CurrentUser
from services.check_names import CheckNames
from services.database import DbSession
from services.permissions import EditableSurvey, ViewableSurvey, parse_uuid
from services.rate_limit import limiter

router = APIRouter()


class ValidationRuleCreateModel(BaseModel):
    rule_name: str = Field(..., min_length=1, max_length=255)
    rule_data: dict[str, Any]
    is_active: bool = True


class ValidationRuleUpdateModel(BaseModel):
    rule_name: str | None = Field(default=None, min_length=1, max_length=255)
    rule_data: dict[str, Any] | None = None
    is_active: bool | None = None


class ProblemModel(BaseModel):
    message: str
    where: str = "formula"


class ValidationRuleResponse(BaseModel):
    rule_id: str
    survey_id: str
    rule_name: str
    # What people read: an adopted check's rule_name is technical.
    name: str
    rule_data: dict[str, Any]
    is_active: bool
    created_at: str | None = None
    updated_at: str | None = None
    # Things worth a second look in a check that was saved anyway.
    warnings: list[ProblemModel] = []


class FormulaRequest(BaseModel):
    formula: str = Field(..., max_length=4000)
    message: str | None = Field(default=None, max_length=1000)
    roster_name: str | None = Field(default=None, max_length=255)


class ValidationReportResponse(BaseModel):
    ok: bool
    errors: list[ProblemModel]
    warnings: list[ProblemModel]
    references: list[str]


class PreviewExample(BaseModel):
    submission_id: int
    submitted_at: str | None = None
    message: str
    values: dict[str, Any]
    flags_in_submission: int = 1


class PreviewResponse(BaseModel):
    report: ValidationReportResponse
    submissions: int = 0
    truncated: bool = False
    flagged: int = 0
    flags: int = 0
    could_not_tell: int = 0
    errors: int = 0
    error: str | None = None
    examples: list[PreviewExample] = []


def _serialize(
    rule: ValidationRule, names: CheckNames, warnings: list[Any] | None = None
) -> dict[str, Any]:
    return {
        "rule_id": str(rule.rule_id),
        "survey_id": str(rule.survey_id),
        "rule_name": rule.rule_name,
        "name": names.rule(rule),
        "rule_data": rule.rule_data,
        "is_active": bool(rule.is_active),
        "created_at": rule.created_at.isoformat() if rule.created_at else None,
        "updated_at": rule.updated_at.isoformat() if rule.updated_at else None,
        "warnings": [problem.as_dict() for problem in warnings or []],
    }


def _invalid(exc: RuleInvalid) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={
            "message": "The check can't be saved: " + str(exc),
            **exc.report.as_dict(),
        },
    )


@router.get("/surveys/{survey_id}/rules", response_model=list[ValidationRuleResponse])
def get_validation_rules(
    survey: ViewableSurvey,
    db: DbSession,
):
    """Every check of a survey. Viewer access."""
    rules = (
        db.query(ValidationRule)
        .filter(ValidationRule.survey_id == survey.survey_id)
        .order_by(ValidationRule.created_at, ValidationRule.rule_id)
        .all()
    )
    names = CheckNames(survey.config_data)
    return [_serialize(rule, names) for rule in rules]


@router.post("/surveys/{survey_id}/rules/validate", response_model=ValidationReportResponse)
@limiter.limit("120/minute")
def validate_formula(request: Request, payload: FormulaRequest, survey: ViewableSurvey):
    """What is wrong with a formula check, against the survey's stored form."""
    return check_formula(survey, payload.formula, payload.message, payload.roster_name).as_dict()


@router.post("/surveys/{survey_id}/rules/preview", response_model=PreviewResponse)
@limiter.limit("30/minute")
def preview_formula(
    request: Request,
    payload: FormulaRequest,
    survey: EditableSurvey,
    db: DbSession,
):
    """
    What a formula check would flag among the stored submissions, with a few
    flagged ones as examples. Nothing is saved.
    """
    report = check_formula(survey, payload.formula, payload.message, payload.roster_name)
    if not report.ok:
        return {"report": report.as_dict()}
    rule_data = {
        "check_expression": payload.formula,
        "issue": payload.message or "",
        "roster_name": payload.roster_name,
        "check_id": "preview",
    }
    try:
        result = preview_check(db, survey, rule_data)
    except FormulaError as exc:  # validated above; kept for safety
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"report": report.as_dict(), **result}


@router.get("/surveys/{survey_id}/rules/{rule_id}", response_model=ValidationRuleResponse)
def get_validation_rule(
    rule_id: str,
    survey: ViewableSurvey,
    db: DbSession,
):
    """One check. Viewer access."""
    return _serialize(_find(db, survey.survey_id, rule_id), CheckNames(survey.config_data))


def _find(db: Any, survey_id: Any, rule_id: str) -> ValidationRule:
    rule_uuid = parse_uuid(rule_id, "rule_id")
    rule = (
        db.query(ValidationRule)
        .filter(ValidationRule.rule_id == rule_uuid, ValidationRule.survey_id == survey_id)
        .first()
    )
    if not rule:
        raise HTTPException(status_code=404, detail="Validation rule not found")
    return rule


@router.post("/surveys/{survey_id}/rules", status_code=201, response_model=ValidationRuleResponse)
def create_validation_rule(
    rule_data: ValidationRuleCreateModel,
    survey: EditableSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """Add a check. Owners and editors."""
    requested_source = rule_data.rule_data.get("source")
    source = "ai" if requested_source == "ai" else "manual"
    try:
        rule, report = create_rule(
            db,
            survey,
            current_user,
            rule_name=rule_data.rule_name,
            rule_data=rule_data.rule_data,
            is_active=rule_data.is_active,
            source=source,
        )
    except RuleNameTaken as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Rule with name '{exc.name}' already exists for this survey",
        ) from exc
    except RuleInvalid as exc:
        raise _invalid(exc) from exc

    app_events.record_checks_on(db, current_user, survey)
    kobo_updates.update_soon(db, survey)
    db.commit()
    db.refresh(rule)
    return _serialize(rule, CheckNames(survey.config_data), report.warnings)


@router.put("/surveys/{survey_id}/rules/{rule_id}", response_model=ValidationRuleResponse)
def update_validation_rule(
    rule_id: str,
    rule_update: ValidationRuleUpdateModel,
    survey: EditableSurvey,
    db: DbSession,
    current_user: CurrentUser,
):
    """Change a check. Owners and editors. Its check_id, and so its flags, stay."""
    rule = _find(db, survey.survey_id, rule_id)
    try:
        report = update_rule(
            db,
            survey,
            current_user,
            rule,
            rule_name=rule_update.rule_name,
            rule_data=rule_update.rule_data,
            is_active=rule_update.is_active,
        )
    except RuleNameTaken as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Rule with name '{exc.name}' already exists for this survey",
        ) from exc
    except RuleInvalid as exc:
        raise _invalid(exc) from exc

    if rule_update.is_active is not None:
        app_events.record_checks_on(db, current_user, survey)
    kobo_updates.update_soon(db, survey)
    db.commit()
    db.refresh(rule)
    return _serialize(rule, CheckNames(survey.config_data), report.warnings)


@router.delete("/surveys/{survey_id}/rules/{rule_id}")
def delete_validation_rule(
    rule_id: str,
    survey: EditableSurvey,
    db: DbSession,
):
    """Delete a check. Owners and editors."""
    rule = _find(db, survey.survey_id, rule_id)
    rule_name = rule.rule_name
    db.delete(rule)
    kobo_updates.update_soon(db, survey)
    db.commit()
    return {"message": f"Validation rule '{rule_name}' has been deleted successfully"}
