"""
AI router for validation rule generation and suggestions.
"""

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database.models import SurveyConfig, User
from linter.models import survey_label_column
from rules.service import check_formula, stored_schema
from services import ai_budget
from services.ai_allowance import rule_requests_per_user_month, rule_requests_remaining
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


def _provider_for(db: Session, survey_config: SurveyConfig, user: User) -> ResolvedProvider | None:
    """
    The survey's own AI provider, None for the operator key, or an HTTP error.

    On the operator key, rule writing is limited per user per month; with the
    survey's own provider there is no Field Compass limit.
    """
    require_confirmed_for_ai(user)
    try:
        provider = resolve_provider(db, survey_config, RULES)
    except AIError as error:
        raise HTTPException(status_code=503, detail=rule_error_message(error)) from error
    if provider is None and not ai_service.is_available():
        raise HTTPException(
            status_code=503,
            detail="AI service is not available. Please configure OPENAI_API_KEY in the environment.",
        )
    if provider is None and ai_budget.paused(db):
        raise HTTPException(status_code=429, detail=ai_budget.paused_detail())
    if provider is None and rule_requests_remaining(db, user.user_id) <= 0:
        raise HTTPException(
            status_code=429,
            detail=(
                f"You've used this month's {rule_requests_per_user_month()} included AI rule requests. "
                "They reset tomorrow, or add your own AI provider in Account Settings."
            ),
        )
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

    provider = _provider_for(db, survey_config, current_user)

    # Extract variables from config
    kobo_variables = _extract_variables_from_config(survey_config)

    if not kobo_variables:
        raise HTTPException(
            status_code=400,
            detail="No variables found in survey configuration. Please ensure the survey is properly configured.",
        )

    # Get existing rules to provide as context
    from database.models import ValidationRule

    existing_rules = (
        db.query(ValidationRule)
        .filter(
            ValidationRule.survey_id == survey_uuid,
            ValidationRule.is_active == True,  # noqa: E712 - SQLAlchemy needs `== True`; `is True` on a Column is a plain False
        )
        .all()
    )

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

    provider = _provider_for(db, survey_config, current_user)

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

    # Get existing rules to avoid suggesting duplicates
    from database.models import ValidationRule

    existing_rules = (
        db.query(ValidationRule)
        .filter(
            ValidationRule.survey_id == survey_uuid,
            ValidationRule.is_active == True,  # noqa: E712 - SQLAlchemy needs `== True`; `is True` on a Column is a plain False
        )
        .all()
    )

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
    choices (if applicable - list of {name, label} for select questions)
    """
    variables = []
    config_data = survey_config.config_data

    # Try to get variables from kobo_tool if available
    kobo_tool = config_data.get("kobo_tool", {})

    # Extract from survey sheet
    survey_sheet = kobo_tool.get("survey", [])
    choices_sheet = kobo_tool.get("choices", [])

    # Use configured label column for choices
    label_col_choices = kobo_tool.get("label_column_choices") or survey_label_column(config_data)

    # Build choices lookup: list_name -> [{"name": "yes", "label": "Yes"}, ...]
    choices_by_list: dict[str, list[dict[str, str]]] = {}
    for choice in choices_sheet:
        list_name = choice.get("list_name")
        choice_name = choice.get("name")
        if list_name and choice_name:
            choice_label = choice.get(label_col_choices, choice.get("label", choice_name))
            if list_name not in choices_by_list:
                choices_by_list[list_name] = []
            choices_by_list[list_name].append({"name": choice_name, "label": choice_label})

    # Use configured label column for survey questions
    label_col_survey = survey_label_column(config_data)

    # Extract variables from survey
    for question in survey_sheet:
        q_type = question.get("type", "")
        q_name = question.get("name", "")
        q_label = question.get(label_col_survey, question.get("label", ""))

        # Skip metadata fields and groups (but keep 'calculate' as it can contain numeric calculations)
        if not q_name or q_type in [
            "begin_group",
            "end_group",
            "begin_repeat",
            "end_repeat",
            "note",
        ]:
            continue

        var_info = {"name": q_name, "type": q_type, "label": q_label}

        # Add roster_name if question belongs to a repeat group
        roster_name = question.get("roster_name")
        if roster_name:
            var_info["roster_name"] = roster_name

        # Add relevant (skip logic) if present
        relevant = question.get("relevant", "")
        if relevant:
            var_info["relevant"] = relevant

        # Add constraint if present
        constraint = question.get("constraint", "")
        if constraint:
            var_info["constraint"] = constraint

        # Add required field if present
        required = question.get("required", "")
        if required:
            var_info["required"] = required

        # Add choices if select question (with name and label)
        list_name = question.get("list_name")
        if not list_name and ("select_one" in q_type or "select_multiple" in q_type):
            type_parts = q_type.split()
            if len(type_parts) > 1:
                list_name = type_parts[1]
        if list_name and list_name in choices_by_list:
            var_info["choices"] = choices_by_list[list_name]

        variables.append(var_info)

    # If no kobo_tool data, try to extract from other config sections
    if not variables:
        # Try to get from variable_map if available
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
