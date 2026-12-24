"""
AI router for validation rule generation and suggestions.
"""

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database.models import SurveyConfig, User, ValidationRule
from linter.models import choice_label_language, survey_label_language
from rules.service import check_formula, stored_schema
from rules.validate import repeat_of
from services import ai_budget
from services.ai_allowance import (
    next_month_start,
    rule_requests_per_user_month,
    rule_requests_remaining,
)
from services.ai_client import ResolvedProvider
from services.ai_errors import AIError
from services.ai_providers import RULES, resolve_provider
from services.ai_service import ai_service, rule_error_message
from services.ai_usage import RULE_GENERATION, RULE_SUGGESTION, usage_recorder
from services.auth import CurrentUser
from services.database import DbSession
from services.email_confirmation import require_confirmed_for_ai
from services.permissions import parse_uuid, require_survey_access
from services.rate_limit import limiter

logger = logging.getLogger(__name__)

router = APIRouter()


class GenerateRuleRequest(BaseModel):
    survey_id: str = Field(..., description="UUID of the survey")
    prompt: str = Field(
        ..., min_length=1, max_length=1000, description="Natural language rule description"
    )


class SuggestRulesRequest(BaseModel):
    survey_id: str = Field(..., description="UUID of the survey")


class GeneratedRule(BaseModel):
    """A formula check the AI wrote, already checked against the form. Not saved."""

    name: str
    message: str
    formula: str
    roster_name: str | None = None
    warnings: list[str] = []


def _validator(survey_config: SurveyConfig):
    """Checks an AI-written check against the survey's stored form."""
    schema = stored_schema(survey_config)

    def validate(check: dict[str, Any]):
        return check_formula(
            survey_config, check["formula"], check["message"], check["roster_name"], schema
        )

    return validate


def require_included_ai(db: Session, user: User, *, otherwise: str = "") -> None:
    """
    An HTTP error unless this user may make an AI rule request on Field
    Compass's own key now. ``otherwise``: what they can do instead of waiting.
    """
    if not ai_service.is_available():
        raise HTTPException(
            status_code=503,
            detail="AI service is not available. Please configure OPENAI_API_KEY in the environment.",
        )
    if ai_budget.paused(db):
        raise HTTPException(status_code=429, detail=ai_budget.paused_detail())
    if rule_requests_remaining(db, user.user_id) <= 0:
        resets = next_month_start()
        raise HTTPException(
            status_code=429,
            detail=(
                f"You've used this month's {rule_requests_per_user_month()} included AI rule requests. "
                f"They reset on {resets.day} {resets:%B}{otherwise}."
            ),
        )


def provider_for(
    db: Session, survey_config: SurveyConfig, user: User, purpose: str = RULES
) -> ResolvedProvider | None:
    """
    The survey's own AI provider, None for the operator key, or an HTTP error.

    On the operator key, rule writing and AI pre-tests share a limit per user per month; with the
    survey's own provider there is no Field Compass limit.
    """
    require_confirmed_for_ai(user)
    try:
        provider = resolve_provider(db, survey_config, purpose)
    except AIError as error:
        raise HTTPException(status_code=503, detail=rule_error_message(error)) from error
    if provider is None:
        require_included_ai(db, user, otherwise=", or add your own AI provider in Account Settings")
    return provider


@router.post("/ai/generate-rule", response_model=GeneratedRule)
@limiter.limit("20/hour")
def generate_rule_from_natural_language(
    request: Request,
    payload: GenerateRuleRequest,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Generate a validation rule from natural language description.

    The AI will analyze the survey's variables and convert the natural language
    prompt into a structured validation rule.

    Example:
        POST /api/ai/generate-rule
        {
            "survey_id": "123e4567-e89b-12d3-a456-426614174000",
            "prompt": "Flag if respondent age is greater than 100"
        }
    """
    # The survey is named in the body, so it cannot come from survey_access().
    # Editors can write rules too.
    survey_uuid = parse_uuid(payload.survey_id)
    require_survey_access(db, current_user, survey_uuid, min_level="editor")

    # Fetch survey config
    survey_config = db.query(SurveyConfig).filter(SurveyConfig.survey_id == survey_uuid).first()

    if not survey_config:
        raise HTTPException(
            status_code=404,
            detail=f"Survey configuration not found for survey_id: {payload.survey_id}",
        )

    provider = provider_for(db, survey_config, current_user)

    # Extract variables from config
    kobo_variables = _extract_variables_from_config(survey_config)

    if not kobo_variables:
        raise HTTPException(
            status_code=400,
            detail="No variables found in survey configuration. Please ensure the survey is properly configured.",
        )

    # Get existing rules (including inactive ones, since rule names are unique per survey)
    existing_rules = db.query(ValidationRule).filter(ValidationRule.survey_id == survey_uuid).all()

    existing_rules_context = [
        {
            "name": rule.rule_name,
            "issue": rule.rule_data.get("issue", ""),
            "expression": rule.rule_data.get("check_expression", ""),
        }
        for rule in existing_rules
    ]

    # Extract survey context
    config_data = survey_config.config_data
    survey_context = {
        "global_parameters": config_data.get("global_parameters", {}),
        "core_identifiers": config_data.get("core_identifiers", {}),
        "special_values": config_data.get("special_values", {}),
    }

    # Generate rule using AI service
    try:
        rule_data = ai_service.generate_rule_from_text(
            prompt=payload.prompt,
            kobo_variables=kobo_variables,
            existing_rules=existing_rules_context,
            survey_context=survey_context,
            record=usage_recorder(
                db,
                survey_uuid,
                RULE_GENERATION,
                provider=provider,
                user_id=current_user.user_id,
                billed_user_id=survey_config.user_id,
                merge_retries=True,
            ),
            provider=provider,
            end_user=str(current_user.user_id),
            validate=_validator(survey_config),
        )

        logger.info(
            f"Successfully generated rule for survey {payload.survey_id}: {rule_data.get('name')}"
        )
        return GeneratedRule(**rule_data)

    except ValueError as e:
        logger.error(f"Failed to generate rule: {e}")
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"Unexpected error generating rule: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while generating the rule. Please try again.",
        ) from e


@router.post("/ai/suggest-rules", response_model=list[GeneratedRule])
@limiter.limit("20/hour")
def suggest_validation_rules(
    request: Request,
    payload: SuggestRulesRequest,
    db: DbSession,
    current_user: CurrentUser,
):
    """
    Suggest validation rules based on the survey form structure.

    The AI will analyze the survey's variables and suggest 5-10 relevant
    validation rules based on best practices.

    Example:
        POST /api/ai/suggest-rules
        {
            "survey_id": "123e4567-e89b-12d3-a456-426614174000"
        }
    """
    # The survey is named in the body, so it cannot come from survey_access().
    # Editors can write rules too.
    survey_uuid = parse_uuid(payload.survey_id)
    require_survey_access(db, current_user, survey_uuid, min_level="editor")

    # Fetch survey config
    survey_config = db.query(SurveyConfig).filter(SurveyConfig.survey_id == survey_uuid).first()

    if not survey_config:
        raise HTTPException(
            status_code=404,
            detail=f"Survey configuration not found for survey_id: {payload.survey_id}",
        )

    provider = provider_for(db, survey_config, current_user)

    # Extract variables, global parameters, and special values from config
    config_data = survey_config.config_data
    kobo_variables = _extract_variables_from_config(survey_config)
    global_parameters = config_data.get("global_parameters", {})
    special_values = config_data.get("special_values", {})

    if not kobo_variables:
        raise HTTPException(
            status_code=400,
            detail="No variables found in survey configuration. Please ensure the survey is properly configured.",
        )

    # Get existing rules (including inactive ones, since rule names are unique per survey)
    existing_rules = db.query(ValidationRule).filter(ValidationRule.survey_id == survey_uuid).all()

    existing_rules_context = [
        {
            "name": rule.rule_name,
            "issue": rule.rule_data.get("issue", ""),
            "expression": rule.rule_data.get("check_expression", ""),
        }
        for rule in existing_rules
    ]

    # Generate suggestions using AI service
    try:
        suggestions = ai_service.suggest_rules(
            kobo_variables=kobo_variables,
            global_parameters=global_parameters,
            special_values=special_values,
            existing_rules=existing_rules_context,
            record=usage_recorder(
                db,
                survey_uuid,
                RULE_SUGGESTION,
                provider=provider,
                user_id=current_user.user_id,
                billed_user_id=survey_config.user_id,
                merge_retries=True,
            ),
            provider=provider,
            end_user=str(current_user.user_id),
            validate=_validator(survey_config),
        )

        logger.info(
            f"Successfully generated {len(suggestions)} rule suggestions for survey {payload.survey_id}"
        )
        return [GeneratedRule(**rule) for rule in suggestions]

    except ValueError as e:
        logger.error(f"Failed to generate suggestions: {e}")
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"Unexpected error generating suggestions: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while generating suggestions. Please try again.",
        ) from e


def _extract_variables_from_config(survey_config: SurveyConfig) -> list[dict[str, Any]]:
    """
    Extract variable information from survey config for AI context.

    Returns list of dicts with: name, type, label, roster_name, relevant, constraint,
    list_name, choices (if applicable - list of {name, label} for select questions)
    """
    config_data = survey_config.config_data or {}
    schema = stored_schema(survey_config)
    if not schema.is_empty:
        survey_lang = survey_label_language(config_data, schema.languages)
        choice_lang = choice_label_language(config_data, schema.languages)

        variables = []
        for question in schema.questions:
            if not question.name or question.is_structural or question.type == "note":
                continue
            label = question.label_for(survey_lang) if question.label else ""
            var_info: dict[str, Any] = {
                "name": question.name,
                "type": question.raw_type or question.type,
                "label": label,
            }
            roster = repeat_of(question)
            if roster:
                var_info["roster_name"] = roster
            if question.relevant:
                var_info["relevant"] = question.relevant
            if question.constraint:
                var_info["constraint"] = question.constraint
            if question.required:
                var_info["required"] = question.required
            if question.list_name:
                var_info["list_name"] = question.list_name
            choices = schema.choices_for(question)
            if choices:
                var_info["choices"] = [
                    {"name": c.name, "label": c.label_for(choice_lang)} for c in choices
                ]
            variables.append(var_info)
        if variables:
            return variables

    # If no kobo_tool data, try to extract from variable_map
    variables = []
    variable_map = config_data.get("variable_map", {})
    for var_name, var_data in variable_map.items():
        variables.append(
            {
                "name": var_name,
                "type": var_data.get("type", "unknown"),
                "label": var_data.get("label", ""),
            }
        )
    return variables
