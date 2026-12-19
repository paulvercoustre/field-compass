"""
Making a survey: from the New survey page (routers/surveys.py) or from an
assistant (mcp_server/setup_tools.py).

On the page, the person reads the form's suggestions and picks the
identifiers, don't-know options and targets. An assistant's survey takes the
same suggestions without a page: ``default_config`` fills in only what the page
would have filled in by itself, and leaves the rest for Settings.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from database.models import Run, SurveyConfig, User
from forms import DEFAULT_LANGUAGE
from linter.dk import dont_know_codes
from linter.form_source import schema_from_payload
from schemas import SurveyFormResponse
from services import app_events, kobo_updates, suggested_checks
from services.kobo_form import label_column
from services.kobo_servers import user_server

logger = logging.getLogger(__name__)

# The conventional names of each identifier, most conventional first, as the
# New survey page suggests them (frontend/utils/identifierSuggestions.ts: keep
# the two in step).
IDENTIFIER_CANDIDATES: dict[str, list[str]] = {
    "enumerator": [
        "enumerator_id",
        "enumerator",
        "enumerator_name",
        "enumerator_code",
        "enum_id",
        "enum_name",
        "interviewer_id",
        "interviewer",
        "interviewer_name",
    ],
    "consent": ["consent", "consent_given", "respondent_consent", "informed_consent"],
    "date_interview": ["today", "date", "interview_date", "date_interview"],
    "start_time": ["start", "start_time"],
    "end_time": ["end", "end_time"],
}

# The questions the page offers as identifiers (frontend/utils/koboDataUtils.ts).
_PICKER_TYPES = (
    "select_one",
    "select_multiple",
    "integer",
    "decimal",
    "calculate",
    "text",
    "date",
    "datetime",
)
_METADATA_TYPES = ("start", "end", "today")

# Nothing chosen: no targets until the person sets some.
NO_TARGETS: dict[str, Any] = {
    "mode": None,
    "sampling_cols": [],
    "admin_level_for_label": "",
    "admin_level_choice_name": "",
    "total_target": None,
    "variable": None,
    "targets_by_value": {},
    "frame_data": None,
}


class SurveyNameTaken(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(f"You already have a survey named '{name}'")
        self.message = str(self)


def _picker_names(survey_rows: list[dict[str, Any]]) -> list[str]:
    names = []
    for row in survey_rows:
        kind = str(row.get("type") or "")
        if row.get("name") and (
            kind in _METADATA_TYPES or any(kind.startswith(t) for t in _PICKER_TYPES)
        ):
            names.append(str(row["name"]))
    return names


def auto_fill_identifier(names: list[str], field: str) -> str | None:
    """
    The one conventional name for ``field`` the form contains, or None: when
    nothing matches, and also when several do, as there is then no basis for
    choosing, and a wrong identifier is read for the life of the survey.
    """
    present = set(names)
    matches = [name for name in IDENTIFIER_CANDIDATES.get(field, []) if name in present]
    return matches[0] if len(matches) == 1 else None


def default_config(form: SurveyFormResponse) -> dict[str, Any]:
    """
    A new survey's settings for this form, as the New survey page fills them
    in before anyone changes anything: the identifiers it recognises, -99 and
    the form's own don't-know options, its first language, no targets and no
    collection dates.
    """
    names = _picker_names(form.survey)
    identifiers: dict[str, str] = {"uuid": "_uuid"}
    for field in IDENTIFIER_CANDIDATES:
        identifiers[field] = auto_fill_identifier(names, field) or ""
    schema = schema_from_payload({"survey": form.survey, "choices": form.choices})
    language = form.languages[0] if form.languages else DEFAULT_LANGUAGE
    return {
        "core_identifiers": identifiers,
        "sampling_frame": dict(NO_TARGETS),
        "special_values": {
            "dk_value": [-99],
            "dk_string_value": [code.name for code in dont_know_codes(schema)],
        },
        "global_parameters": {
            "data_collection_start_date": "",
            "data_collection_end_date": "",
            "min_survey_duration_minutes": None,
            "max_survey_duration_minutes": None,
        },
        "pii_cols": None,
        "roster_processing": {"roster_uuid": "_submission__uuid", "roster_configs": {}},
        "kobo_tool": {
            "survey": form.survey,
            "choices": form.choices,
            "has_audit": form.has_audit,
            "label_column_survey": label_column(language),
            "label_column_choices": label_column(language),
        },
    }


def create_survey(
    db: Session,
    user: User,
    name: str,
    kobo_asset_id: str | None,
    config_data: dict[str, Any],
    *,
    via: str | None = None,
) -> tuple[SurveyConfig, Run | None]:
    """
    Make the survey, owned by ``user``, and start pulling its submissions.
    Returns it with its first pull (None when the schedule will do it).
    Committed. ``via``: "assistant" when an assistant made it.
    """
    # Names are unique among the owner's own surveys: another account's say
    # nothing to this one.
    taken = (
        db.query(SurveyConfig.survey_id)
        .filter(SurveyConfig.user_id == user.user_id, SurveyConfig.survey_name == name)
        .first()
    )
    if taken:
        raise SurveyNameTaken(name)

    survey = SurveyConfig(
        survey_name=name,
        kobo_asset_id=kobo_asset_id,
        # The project is on the server the owner's Kobo account is on; every
        # pull for the survey goes there (services/kobo_servers.py).
        kobo_api_url=user_server(user),
        # A new survey turns suggested checks on by itself once its data is
        # in (services/suggested_checks.py); surveys made before never do.
        config_data=suggested_checks.mark_new(config_data),
        user_id=user.user_id,
    )
    db.add(survey)
    db.flush()
    app_events.record(
        db,
        app_events.SURVEY_CREATED,
        user=user,
        survey_id=survey.survey_id,
        details={"via": via} if via else None,
    )
    app_events.record_checks_on(db, user, survey)
    db.commit()
    db.refresh(survey)
    logger.info("User %s created survey %s", user.user_id, survey.survey_id)

    # Its submissions start coming in now, as they will by themselves from
    # then on (services/kobo_updates.py): nobody has to know to pull.
    first_pull = kobo_updates.start_first_pull(db, survey, user)
    db.refresh(survey)
    return survey, first_pull
